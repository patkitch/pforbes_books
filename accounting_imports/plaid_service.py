"""Sandbox-only connection, account mapping and atomic cursor synchronization."""
from datetime import date
from decimal import Decimal, InvalidOperation
from django.db import transaction
from django.utils import timezone
from accounting.import_preview import eligible_import_accounts
from .models import PlaidSandboxItem,PlaidSandboxAccount,PlaidSandboxTransaction
from .plaid_client import call,encrypt,decrypt,PlaidError

@transaction.atomic
def connect(public_token,actor):
    if PlaidSandboxItem.objects.exists():raise PlaidError("A Sandbox connection already exists. Reuse it.")
    if not isinstance(public_token,str) or not public_token.startswith("public-sandbox-") or len(public_token)>512:
        raise PlaidError("Expected a Sandbox public token.")
    result=call("/item/public_token/exchange",public_token=public_token)
    token=result["access_token"]
    encrypted=encrypt(token)
    accounts=call("/accounts/get",access_token=token)["accounts"]
    item=PlaidSandboxItem.objects.create(item_id=result["item_id"],encrypted_token=encrypted,created_by=actor)
    save_accounts(item,accounts)
    return item

def save_accounts(item,accounts):
    for a in accounts:
        PlaidSandboxAccount.objects.update_or_create(item=item,external_id=a["account_id"],defaults={
            "name":str(a["name"])[:255],"mask":str(a.get("mask") or "")[-4:],
            "kind":str(a["type"])[:40],"subtype":str(a.get("subtype") or "")[:40],
            "currency":str((a.get("balances") or {}).get("iso_currency_code") or "")[:10],
        })

@transaction.atomic
def map_account(pk,ledger_id):
    item=PlaidSandboxItem.objects.select_for_update().get(pk=1)
    account=item.accounts.get(pk=pk)
    from .models import PlaidSandboxDecision,PlaidSandboxTransition
    if account.ledger_account_id!=ledger_id:
        if PlaidSandboxDecision.objects.filter(source__account=account).exists():raise PlaidError("Mapping locked after rehearsal decisions.")
        PlaidSandboxTransition.objects.filter(account=account).delete()
    if not ledger_id:
        account.ledger_account_id=None
    else:
        target=eligible_import_accounts().filter(pk=ledger_id,children__isnull=True).first()
        if not target:raise PlaidError("Select an active bank or credit card account.")
        if account.kind not in ("depository","credit") or (account.kind=="credit")!=(target.account_type=="liability"):
            raise PlaidError("Bank accounts must map to bank accounts and credit cards to credit cards.")
        if account.kind=="depository":
            expected=(target.detail_type or target.name).casefold()
            if ("checking" in expected and account.subtype!="checking") or ("savings" in expected and account.subtype!="savings"):
                raise PlaidError("Match checking to checking and savings to savings.")
        if account.currency!="USD":raise PlaidError("Only USD accounts may be mapped.")
        if PlaidSandboxAccount.objects.filter(ledger_account_id=target.pk).exclude(pk=pk).exists():
            raise PlaidError("This ledger account is already mapped.")
        account.ledger_account_id=target.pk
    account.save(update_fields=["ledger_account_id"])

def collect_pages(token,original):
    for attempt in range(2):
        cursor=original
        updates=[]
        try:
            for _ in range(100):
                page=call("/transactions/sync",access_token=token,cursor=cursor,count=100)
                updates.append(page)
                next_cursor=page["next_cursor"]
                if not isinstance(next_cursor,str):raise PlaidError("Invalid cursor.")
                if not page["has_more"]:return updates,next_cursor
                if cursor==next_cursor:raise PlaidError("Pagination did not advance.")
                cursor=next_cursor
            raise PlaidError("Too many pages. Cursor was not advanced.")
        except PlaidError as exc:
            if str(exc)!="TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION" or attempt:raise
    raise PlaidError("Sync failed.")

@transaction.atomic
def sync():
    item=PlaidSandboxItem.objects.select_for_update().get(pk=1)
    token=decrypt(item.encrypted_token)
    pages,cursor=collect_pages(token,item.cursor)
    counts=dict(added=0,modified=0,removed=0)
    # Refresh account metadata before applying changes, including accounts newly
    # returned during a later page. No cursor advances if any change fails.
    for page in pages:
        save_accounts(item,page.get("accounts",[]))
    for page in pages:
        for category in ("added","modified"):
            for row in page[category]:
                account=item.accounts.get(external_id=row["account_id"])
                if not isinstance(row.get("pending"),bool):raise PlaidError("Invalid pending status.")
                try:
                    amount=-Decimal(str(row["amount"]))
                    if not amount.is_finite() or abs(amount)>=Decimal("1000000000000") or amount!=amount.quantize(Decimal(".01")):raise ValueError()
                    day=date.fromisoformat(row["date"])
                except (InvalidOperation,ValueError,TypeError):raise PlaidError("Invalid transaction amount or date.") from None
                if not isinstance(row.get("transaction_id"),str) or not row["transaction_id"] or len(row["transaction_id"])>255:raise PlaidError("Invalid transaction ID.")
                if PlaidSandboxTransaction.objects.filter(external_id=row["transaction_id"]).exclude(account=account).exists():raise PlaidError("Transaction account changed unexpectedly.")
                PlaidSandboxTransaction.objects.update_or_create(external_id=row["transaction_id"],defaults={
                    "account":account,"date":day,"description":str(row["name"])[:255],
                    "amount":amount,"currency":str(row.get("iso_currency_code") or "")[:10],
                    "pending":bool(row["pending"]),"removed":False,
                    "pending_transaction_id":str(row.get("pending_transaction_id") or "")[:255],
                })
                counts[category]+=1
        for row in page["removed"]:
            # Preserve an audit snapshot rather than delete the record.
            counts["removed"]+=PlaidSandboxTransaction.objects.filter(account__item=item,external_id=row["transaction_id"]).update(removed=True,updated_at=timezone.now())
    # Posted replacement may have a different ID from its pending predecessor.
    # Retain the predecessor as removed even if the provider does not repeat it.
    replacements=PlaidSandboxTransaction.objects.filter(account__item=item,pending=False,removed=False).exclude(pending_transaction_id="")
    for replacement in replacements:
        PlaidSandboxTransaction.objects.filter(account=replacement.account,external_id=replacement.pending_transaction_id,pending=True,removed=False).update(removed=True,updated_at=timezone.now())
    item.cursor=cursor
    item.last_sync=timezone.now()
    item.save(update_fields=["cursor","last_sync"])
    return counts
