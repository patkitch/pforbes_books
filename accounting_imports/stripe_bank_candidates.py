"""Read-only candidates, not an authorization to match or post."""
from datetime import timedelta
import re
from django.core.exceptions import ValidationError
from accounting.import_preview import eligible_import_accounts
from .models import ImportRow, StripePayoutMatch, StripeGroupMatch, WooPayoutMatch, ExistingWooSettlement, StripeAPIRehearsalMatch
from .payment_matching import active_match, has_documents
from .plaid_posting_guard import current
from .posting import row_posted

WINDOW_DAYS = 3


def bank_candidates(payout):
    amount, arrival = payout["amount"], payout["arrival"]
    if amount <= 0:
        return []
    if StripePayoutMatch.objects.filter(payout_id=payout["id"],undone_at__isnull=True).exists() or StripeGroupMatch.objects.filter(payout_id=payout["id"],undone_at__isnull=True).exists():
        return []
    if StripeAPIRehearsalMatch.objects.filter(payout_id=payout['id'],undone_at__isnull=True).exists():
        return []
    accounts = {a.pk:a for a in eligible_import_accounts().filter(account_type="asset")}
    rows = ImportRow.objects.filter(account_id__in=accounts, amount=amount,
        status=ImportRow.PENDING, batch__undone_at__isnull=True,
        transaction_date__range=(arrival-timedelta(days=WINDOW_DAYS),arrival+timedelta(days=WINDOW_DAYS)))
    for model in (StripePayoutMatch, StripeGroupMatch, WooPayoutMatch, StripeAPIRehearsalMatch):
        rows = rows.exclude(pk__in=model.objects.filter(undone_at__isnull=True).values("bank_row_id"))
    rows = rows.exclude(pk__in=ExistingWooSettlement.objects.values("bank_row_id"))
    result = []
    for row in rows:
        if row.batch.account_id != row.account_id or not re.search(r"\bstripe\b",row.description,re.I):
            continue
        if row.review_data and row.review_data.get("classification") != "deferred":
            continue
        if row_posted(row.pk) or active_match(row.pk).exists() or has_documents(row):
            continue
        if not current(row):
            continue
        result.append(dict(id=row.pk,day=row.transaction_date,account=str(accounts[row.account_id]),
            description=row.description,amount=row.amount,source=row.source_details.get("source_format","CSV / other"),
            exact_date=row.transaction_date==arrival))
    return result
