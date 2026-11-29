"""Read-only Production source retrieval. No journal or ImportRow writes."""
from datetime import date
from decimal import Decimal,InvalidOperation
from django.db import transaction
from django.utils import timezone
from accounting.import_preview import eligible_import_accounts
from .models import PlaidProductionItem,PlaidProductionAccount,PlaidProductionTransaction
from . import plaid_production_client as api
from .plaid_client import PlaidError

@transaction.atomic
def connect(public_token,actor):
    if PlaidProductionItem.objects.exists():raise PlaidError("Reuse the existing Production Item.")
    api.credentials()
    if not isinstance(public_token,str) or not public_token.startswith("public-production-") or len(public_token)>512:
        raise PlaidError("Expected a Production public token.")
    data=api.call("/item/public_token/exchange",public_token=public_token)
    # Persist the encrypted token before requesting account metadata, so a failed
    # account retrieval need not consume another Item.
    return PlaidProductionItem.objects.create(item_id=data["item_id"],encrypted_token=api.encrypt(data["access_token"]),created_by=actor)

def save_accounts(item,accounts):
    seen=set()
    for a in accounts:
        external=a["account_id"]
        if not isinstance(external,str) or not external or len(external)>255:raise PlaidError("Invalid account identity.")
        seen.add(external)
        PlaidProductionAccount.objects.update_or_create(item=item,external_id=external,defaults={
            "name":str(a["name"])[:255],"mask":str(a.get("mask") or "")[-4:],
            "kind":str(a["type"])[:40],"subtype":str(a.get("subtype") or "")[:40],
            "currency":str((a.get("balances") or {}).get("iso_currency_code") or "")[:10],"available":True,
        })
    return seen

@transaction.atomic
def refresh_accounts():
    item=PlaidProductionItem.objects.select_for_update().get(pk=1)
    token=api.decrypt(item.encrypted_token)
    data=api.call("/accounts/get",access_token=token)
    meta=data["item"]
    if meta["item_id"]!=item.item_id:raise PlaidError("Unexpected Item identity.")
    institution=meta.get("institution_id") or ""
    if item.institution_id and item.institution_id!=institution:raise PlaidError("Institution changed.")
    seen=save_accounts(item,data["accounts"])
    item.accounts.exclude(external_id__in=seen).update(available=False)
    item.institution_id=institution
    item.save(update_fields=["institution_id"])
    return len(seen)

@transaction.atomic
def map_account(pk,ledger_id,start,verified_mask):
    api.credentials()
    item=PlaidProductionItem.objects.select_for_update().get(pk=1)
    a=item.accounts.get(pk=pk)
    if not a.available or a.currency!="USD":raise PlaidError("Account unavailable or unsupported currency.")
    target=eligible_import_accounts().filter(pk=ledger_id,children__isnull=True).first()
    if not target:raise PlaidError("Choose an eligible financial account.")
    if a.kind not in ("credit","depository") or (a.kind=="credit")!=(target.account_type=="liability"):
        raise PlaidError("Account types do not match.")
    if a.kind=="depository":
        expected=(target.detail_type or target.name).casefold()
        if ("checking" in expected and a.subtype!="checking") or ("savings" in expected and a.subtype!="savings"):
            raise PlaidError("Checking and savings must match.")
    import re
    suffix=re.search(r"\((\d{4})\)\s*$",target.name)
    if not a.mask or verified_mask!=a.mask or (suffix and suffix.group(1)!=a.mask):
        raise PlaidError("Verify the actual account's last four digits.")
    if not isinstance(start,date):raise PlaidError("Choose an explicit import start date.")
    if item.accounts.filter(ledger_account_id=ledger_id).exclude(pk=pk).exists():raise PlaidError("Ledger account already mapped.")
    from .models import PlaidProductionDecision
    if PlaidProductionDecision.objects.filter(source__account=a).exists() and (a.ledger_account_id!=ledger_id or a.start_date!=start):raise PlaidError("Mapping and start date locked after review.")
    a.ledger_account_id=ledger_id
    a.start_date=start
    a.save(update_fields=["ledger_account_id","start_date"])

def collect_pages(token,original):
    for attempt in range(2):
        cursor=original
        pages=[]
        try:
            for _ in range(100):
                page=api.call("/transactions/sync",access_token=token,cursor=cursor,count=100)
                pages.append(page)
                nxt=page["next_cursor"]
                if not isinstance(nxt,str) or (page["has_more"] and nxt==cursor):raise PlaidError("Invalid sync cursor.")
                if not page["has_more"]:return pages,nxt
                cursor=nxt
            raise PlaidError("Too many pages; cursor unchanged.")
        except PlaidError as exc:
            if str(exc)!="TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION" or attempt:raise
    raise PlaidError("Sync failed.")

@transaction.atomic
def sync():
    item=PlaidProductionItem.objects.select_for_update().get(pk=1)
    token=api.decrypt(item.encrypted_token)
    pages,cursor=collect_pages(token,item.cursor)
    counts={"added":0,"modified":0,"removed":0}
    # Account availability is set only by the full /accounts/get response.
    for page in pages:
        for category in ("added","modified"):
            for row in page[category]:
                a=item.accounts.get(external_id=row["account_id"])
                external=row["transaction_id"]
                if not isinstance(external,str) or not external or len(external)>255 or not isinstance(row["pending"],bool):raise PlaidError("Invalid transaction identity or status.")
                if PlaidProductionTransaction.objects.filter(external_id=external).exclude(account=a).exists():raise PlaidError("Transaction account changed.")
                try:
                    amount=-Decimal(str(row["amount"]))
                    if not amount.is_finite() or abs(amount)>=Decimal("1000000000000") or amount!=amount.quantize(Decimal(".01")):raise ValueError()
                    day=date.fromisoformat(row["date"])
                except (ValueError,TypeError,InvalidOperation):raise PlaidError("Invalid transaction amount or date.") from None
                PlaidProductionTransaction.objects.update_or_create(external_id=external,defaults=dict(account=a,date=day,description=str(row["name"])[:255],amount=amount,currency=str(row.get("iso_currency_code") or "")[:10],pending=row["pending"],removed=False,pending_transaction_id=str(row.get("pending_transaction_id") or "")[:255]))
                counts[category]+=1
        for row in page["removed"]:
            counts["removed"]+=PlaidProductionTransaction.objects.filter(account__item=item,external_id=row["transaction_id"]).update(removed=True,updated_at=timezone.now())
    for replacement in PlaidProductionTransaction.objects.filter(account__item=item,pending=False,removed=False).exclude(pending_transaction_id=""):
        PlaidProductionTransaction.objects.filter(account=replacement.account,external_id=replacement.pending_transaction_id,pending=True,removed=False).update(removed=True,updated_at=timezone.now())
    item.cursor=cursor
    item.last_sync=timezone.now()
    item.save(update_fields=["cursor","last_sync"])
    return counts
