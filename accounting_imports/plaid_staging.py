"""Internal staging adapter; only exercised with test data in automated tests.

No web route invokes this adapter. Sandbox decisions never call it.
Production identity, authorization, and cross-source concurrency must be
implemented before enabling it for actual financial records.
"""
from hashlib import sha256
from django.db import transaction
from accounting.import_preview import eligible_import_accounts
from .models import ImportBatch,ImportRow
from .plaid_client import PlaidError

@transaction.atomic
def stage_test_transaction(*,account_id,external_id,day,description,amount,actor):
    # Deliberately restrict this rehearsal adapter to isolated CI/test settings.
    from django.conf import settings
    db=settings.DATABASES["default"]
    if db["ENGINE"]!="django.db.backends.sqlite3" or not (db["NAME"]==":memory:" or db["NAME"]=="file:memorydb_default?mode=memory&cache=shared"):
        raise PlaidError("Staging rehearsal is available only in isolated automated tests.")
    account=eligible_import_accounts().filter(pk=account_id,children__isnull=True).first()
    if not account:raise PlaidError("Invalid financial account.")
    if not isinstance(external_id,str) or not external_id or len(external_id)>255:
        raise PlaidError("Invalid source identity.")
    fp=sha256(("plaid-rehearsal:"+external_id).encode()).hexdigest()
    existing=ImportRow.objects.filter(fingerprint=fp).first()
    if existing:
        if (existing.account_id,existing.transaction_date,existing.description,existing.amount)!=(account_id,day,description,amount):
            raise PlaidError("Source changed after staging; review required.")
        return existing,False
    from datetime import timedelta
    if ImportRow.objects.filter(account_id=account_id,amount=amount,transaction_date__range=(day-timedelta(days=3),day+timedelta(days=3)),batch__undone_at__isnull=True).exists():
        raise PlaidError("Possible existing transaction; manual review required.")
    batch=ImportBatch.objects.create(account_id=account_id,filename="Plaid rehearsal",created_by=actor)
    row=ImportRow.objects.create(batch=batch,account_id=account_id,transaction_date=day,description=description,amount=amount,fingerprint=fp,source_details={"source_format":"plaid_rehearsal","external_id":external_id})
    return row,True
