"""Reconcile quarterly filing evidence to the posted tax liability, by authority."""
from decimal import Decimal
from datetime import timedelta
from django.db.models import Sum
from .models import JournalLine
from .reporting import account_balances

ZERO=Decimal("0")

def liability_review(authority,start,end,filing):
    before=-account_balances(end=start-timedelta(days=1)).get(authority.pk,ZERO)
    after=-account_balances(end=end).get(authority.pk,ZERO)
    lines=JournalLine.objects.filter(account=authority,entry__status="posted",entry__date__range=(start,end)).select_related("entry").order_by("entry__date","pk")
    verified=sum((g["tax"] for g in filing["groups"] if ("2007" if g["rate"].state=="KS" else "2010")==authority.number),ZERO)
    # Only entries actually included in the filing review can contribute here.
    from .tax_allocations import sale_entries
    eligible=set(sale_entries(start,end).values_list("pk",flat=True))
    sales=ZERO;payments=ZERO;other=ZERO;details=[]
    for l in lines:
        delta=l.credit-l.debit
        if l.entry.source=="sales_tax":
            payments-=delta
            category="Tax payment"
        elif l.entry_id in eligible:
            sales+=delta
            category="Sale / refund"
        else:
            other+=delta
            category="Opening balance / other liability adjustment"
        details.append(dict(journal=l.entry_id,day=l.entry.date,description=l.entry.description,category=category,amount=delta))
    return dict(opening=before,closing=after,net_sales_tax=sales,payments=payments,other=other,
        verified=verified,unclassified=sales-verified,difference=after-(before+sales-payments+other),details=details)
