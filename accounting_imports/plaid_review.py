"""Transition rehearsal, isolated from all live accounting workflows."""
from datetime import date
from django.core import signing
from django.db import transaction
from django.core.exceptions import ObjectDoesNotExist
from accounting.import_preview import eligible_import_accounts
from .models import PlaidSandboxItem,PlaidSandboxAccount,PlaidSandboxTransaction,PlaidSandboxTransition,PlaidSandboxDecision
from .plaid_client import PlaidError
from .plaid_comparison import compare

SALT="plaid-sandbox-review-v1"

def valid_mapping(account):
    return eligible_import_accounts().filter(pk=account.ledger_account_id,children__isnull=True).exists() and account.currency=="USD"

@transaction.atomic
def configure(account_id,start,actor):
    PlaidSandboxItem.objects.select_for_update().get(pk=1)
    account=PlaidSandboxAccount.objects.get(pk=account_id)
    if not valid_mapping(account):raise PlaidError("Map an eligible USD account first.")
    if not isinstance(start,date):raise PlaidError("Choose a valid start date.")
    if PlaidSandboxDecision.objects.filter(source__account=account).exists():
        raise PlaidError("Transition is locked after rehearsal decisions. Existing decisions must be preserved.")
    PlaidSandboxTransition.objects.update_or_create(account=account,defaults=dict(ledger_account_id=account.ledger_account_id,start_date=start,confirmed_by=actor))

def facts(t):
    a=t.account
    transition=PlaidSandboxTransition.objects.filter(account=a,ledger_account_id=a.ledger_account_id).first()
    candidates=compare([t])[0]
    snapshot=dict(account=a.pk,ledger=a.ledger_account_id,date=t.date.isoformat(),description=t.description,amount=format(t.amount,".2f"),currency=t.currency,pending=t.pending,removed=t.removed,start=transition.start_date.isoformat() if transition else None,matches=[dict(pk=r.pk,date=r.transaction_date.isoformat(),amount=format(r.amount,".2f"),description=r.description,status=r.status) for r in candidates["matches"]])
    if not valid_mapping(a):state="Unmapped"
    elif t.removed or t.pending or t.currency!="USD":state="Not eligible"
    elif not transition:state="Set transition date"
    elif t.date<transition.start_date:state="Before transition date"
    elif candidates["matches"]:state="Possible duplicate"
    elif candidates["status"]=="Within CSV history — review missing match":state="Within CSV history — investigate"
    elif candidates["status"]=="No CSV history — establish start date":state="Eligible for rehearsal"
    else:state="Eligible for rehearsal"
    return snapshot,state

def preview(t,actor):
    snapshot,state=facts(t)
    decision=PlaidSandboxDecision.objects.filter(source=t).first()
    if decision:
        state="Decision recorded" if decision.snapshot==snapshot and valid_mapping(t.account) else "Changed after decision — review required"
    token=signing.dumps(dict(pk=t.pk,user=actor.pk,snapshot=snapshot),salt=SALT) if not decision and state in ("Possible duplicate","Eligible for rehearsal") else ""
    return dict(source=t,state=state,token=token,decision=decision,matches=snapshot["matches"])

@transaction.atomic
def decide(token,action,reason,actor):
    data=signing.loads(token,salt=SALT,max_age=900)
    if data["user"]!=actor.pk:raise PlaidError("Preview belongs to another user.")
    PlaidSandboxItem.objects.select_for_update().get(pk=1)
    t=PlaidSandboxTransaction.objects.select_related("account").get(pk=data["pk"])
    snapshot,state=facts(t)
    if snapshot!=data["snapshot"]:raise PlaidError("Source changed; refresh preview.")
    if PlaidSandboxDecision.objects.filter(source=t).exists():raise PlaidError("Decision already recorded.")
    if state not in ("Possible duplicate","Eligible for rehearsal"):raise PlaidError("Transaction is not eligible.")
    if action not in ("accept","exclude","duplicate"):raise PlaidError("Choose a review decision.")
    if action=="accept" and state=="Possible duplicate":raise PlaidError("Possible duplicate cannot be accepted in this rehearsal.")
    if action=="duplicate" and state!="Possible duplicate":raise PlaidError("No CSV candidate found.")
    reason=reason.strip()
    if not reason or len(reason)>500:raise PlaidError("Provide a reason (up to 500 characters).")
    return PlaidSandboxDecision.objects.create(source=t,ledger_account_id=t.account.ledger_account_id,snapshot=snapshot,action=action,reason=reason,actor=actor)
