"""Read-only CSV transition analysis. Similarity is never proof of duplication."""
from datetime import timedelta
from collections import defaultdict
from accounting.import_preview import eligible_import_accounts
from .models import ImportRow

def normalize(value):
    return " ".join(str(value).casefold().split())

def compare(rows):
    rows=list(rows)
    eligible=set(eligible_import_accounts().values_list("pk",flat=True))
    ids={t.account.ledger_account_id for t in rows if t.account.ledger_account_id in eligible}
    history=defaultdict(list)
    for r in ImportRow.objects.filter(account_id__in=ids,batch__undone_at__isnull=True).order_by("transaction_date","pk"):
        history[r.account_id].append(r)
    result=[]
    for t in rows:
        key=t.account.ledger_account_id
        matches=[]
        if t.removed:status="Removed — do not import"
        elif t.pending:status="Pending — wait for settlement"
        elif t.currency!="USD":status="Unsupported currency"
        elif key not in eligible:status="Unmapped or inactive account"
        else:
            candidates=history[key]
            matches=[r for r in candidates if r.amount==t.amount and abs(r.transaction_date-t.date)<=timedelta(days=3)]
            exact=[r for r in matches if r.transaction_date==t.date and normalize(r.description)==normalize(t.description)]
            if len(matches)>1:status="Multiple possible matches — review"
            elif exact:status="Exact-looking match — verify"
            elif matches:status="Possible duplicate — review"
            elif not candidates:status="No CSV history — establish start date"
            elif t.date<=candidates[-1].transaction_date:status="Within CSV history — review missing match"
            else:status="After last CSV date — potential new transaction"
        result.append(dict(transaction=t,status=status,matches=matches))
    return result
