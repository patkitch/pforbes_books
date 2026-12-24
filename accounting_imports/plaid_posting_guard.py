"""Reject stale or missing Production evidence before posting or matching."""
from django.core.exceptions import ValidationError
from django.db import connection
from .models import PlaidProductionDecision,PlaidProductionTransaction
from .plaid_production_review import source_snapshot

def assert_current(row,*,lock=False):
    from accounting.period_controls import ledger_start
    if row.transaction_date<ledger_start():
        raise ValidationError("Historical transaction is reference only.")
    decision=PlaidProductionDecision.objects.filter(import_row_id=row.pk).first()
    is_plaid=row.source_details.get("source_format")=="plaid_production"
    if not decision:
        if is_plaid:raise ValidationError("Plaid evidence missing. Do not post.")
        return
    qs=PlaidProductionTransaction.objects
    if lock:
        if not connection.in_atomic_block:raise ValidationError("Posting requires a transaction.")
        qs=qs.select_for_update()
    t=qs.get(pk=decision.source_id)
    a=t.account
    if (decision.action not in ("accept","duplicate") or decision.snapshot.get("source")!=source_snapshot(t)
        or not a.start_date or t.date<a.start_date or t.pending or t.removed or not a.available or a.ledger_account_id!=row.account_id
        or t.currency!="USD" or t.amount!=row.amount or row.batch.undone_at):
        raise ValidationError("Plaid source changed or is unavailable. Resolve it in Plaid Production before posting.")
    if is_plaid and (decision.action!="accept" or row.source_details.get("external_id")!=t.external_id
        or row.transaction_date!=t.date or row.description!=t.description):
        raise ValidationError("Plaid import differs from its source. Do not post.")

def current(row):
    try:assert_current(row)
    except ValidationError:return False
    return True
