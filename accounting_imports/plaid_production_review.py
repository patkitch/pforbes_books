"""Explicit real-source review. Not exposed by any HTTP route in this checkpoint."""
from datetime import timedelta
from hashlib import sha256
from django.core import signing
from django.db import transaction
from accounting.models import Account
from accounting.import_preview import eligible_import_accounts
from .models import PlaidProductionItem,PlaidProductionTransaction,PlaidProductionDecision,ImportBatch,ImportRow
from .plaid_client import PlaidError
from . import plaid_production_client as api

SALT="plaid-production-review-v1"

def facts(t):
    a=t.account
    history=ImportRow.objects.filter(account_id=a.ledger_account_id,batch__undone_at__isnull=True).exclude(source_details__source_format="plaid_production") if a.ledger_account_id else ImportRow.objects.none()
    last=history.order_by("-transaction_date").values_list("transaction_date",flat=True).first()
    matches=list(ImportRow.objects.filter(account_id=a.ledger_account_id,amount=t.amount,transaction_date__range=(t.date-timedelta(days=3),t.date+timedelta(days=3)),batch__undone_at__isnull=True).order_by("pk")) if a.ledger_account_id else []
    snapshot=dict(account=a.pk,ledger=a.ledger_account_id,start=a.start_date.isoformat() if a.start_date else None,available=a.available,date=t.date.isoformat(),description=t.description,amount=format(t.amount,".2f"),currency=t.currency,pending=t.pending,removed=t.removed,latest_csv=last.isoformat() if last else None,matches=[dict(pk=m.pk,date=m.transaction_date.isoformat(),description=m.description,amount=format(m.amount,".2f"),status=m.status) for m in matches])
    if not a.available or not eligible_import_accounts().filter(pk=a.ledger_account_id,children__isnull=True).exists():state="Unmapped or unavailable"
    elif t.pending or t.removed or t.currency!="USD" or a.currency!="USD":state="Not eligible"
    elif not a.start_date or t.date<a.start_date:state="Before import start or unset"
    elif matches:state="Possible duplicate"
    elif last and t.date<=last:state="Historical overlap — investigate"
    else:state="Ready for review"
    return snapshot,state

def source_snapshot(t):
    return dict(account=t.account_id,date=t.date.isoformat(),description=t.description,amount=format(t.amount,".2f"),currency=t.currency,pending=t.pending,removed=t.removed)

def preview(t,actor):
    snapshot,state=facts(t)
    decision=PlaidProductionDecision.objects.filter(source=t).first()
    if decision:
        state="Decision recorded" if decision.snapshot.get("source")==source_snapshot(t) else "Source changed — investigate"
    token=signing.dumps(dict(pk=t.pk,user=actor.pk,snapshot=snapshot),salt=SALT) if not decision and state in ("Ready for review","Possible duplicate") else ""
    return dict(state=state,token=token,matches=snapshot["matches"],decision=decision)

@transaction.atomic
def decide(token,action,reason,actor,match_id=None):
    api.credentials()
    if not actor.is_active or not actor.is_staff:raise PlaidError("Staff approval required.")
    data=signing.loads(token,salt=SALT,max_age=900)
    if data["user"]!=actor.pk:raise PlaidError("Preview belongs to another user.")
    PlaidProductionItem.objects.select_for_update().get(pk=1)
    t=PlaidProductionTransaction.objects.select_related("account").get(pk=data["pk"])
    Account.objects.select_for_update().get(pk=t.account.ledger_account_id)
    if PlaidProductionDecision.objects.filter(source=t).exists():raise PlaidError("Already reviewed.")
    snapshot,state=facts(t)
    if snapshot!=data["snapshot"]:raise PlaidError("Source or CSV history changed; refresh preview.")
    reason=reason.strip()
    if not reason or len(reason)>500:raise PlaidError("Provide a review reason.")
    row=None
    if action=="accept" and state=="Ready for review":
        batch=ImportBatch.objects.create(account_id=t.account.ledger_account_id,filename="Plaid Production",created_by=actor)
        row=ImportRow.objects.create(batch=batch,account_id=t.account.ledger_account_id,transaction_date=t.date,description=t.description,amount=t.amount,fingerprint=sha256(("plaid-production:"+t.external_id).encode()).hexdigest(),source_details={"source_format":"plaid_production","external_id":t.external_id})
    elif action=="duplicate" and state=="Possible duplicate":
        if match_id not in [m["pk"] for m in snapshot["matches"]]:raise PlaidError("Select the actual existing transaction.")
        row=ImportRow.objects.get(pk=match_id)
        if PlaidProductionDecision.objects.filter(import_row=row).exists():raise PlaidError("Existing row already linked.")
    elif action=="exclude" and state in ("Ready for review","Possible duplicate"):
        pass
    else:raise PlaidError("Decision not allowed for this transaction.")
    return PlaidProductionDecision.objects.create(source=t,import_row=row,action=action,snapshot={"source":source_snapshot(t),"review":snapshot},reason=reason,actor=actor)


@transaction.atomic
def accept_selected(tokens, actor):
    """All-or-nothing acceptance; every source must still be individually eligible."""
    if not 1 <= len(tokens) <= 50 or len(set(tokens)) != len(tokens):
        raise PlaidError("Select 1 to 50 distinct eligible transactions.")
    if any(not isinstance(t,str) or len(t)>16000 for t in tokens):
        raise PlaidError("Invalid review selection.")
    api.credentials()
    if not actor.is_active or not actor.is_staff:
        raise PlaidError("Staff approval required.")
    PlaidProductionItem.objects.select_for_update().get(pk=1)
    decisions=[]
    for token in tokens:
        decisions.append(decide(token,"accept","Verified bank source for batch review",actor))
    return decisions
