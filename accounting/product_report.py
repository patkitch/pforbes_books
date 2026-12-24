"""Posted artwork sales, with explicit unallocated revenue and refund differences."""
from decimal import Decimal, InvalidOperation
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render
from django.http import HttpResponseBadRequest
from django.views.decorators.cache import never_cache
from accounting_contacts.models import Receipt
from .models import JournalLine
from .report_views import ProfitLossDates,default_profit_loss_dates
from .verification_exports import export
from urllib.parse import urlencode

ZERO=Decimal("0")
SALES=("4011","4012","4014","4015")

def product_report(start,end):
    from collections import defaultdict
    totals=defaultdict(lambda:ZERO)
    for l in JournalLine.objects.filter(entry__status="posted",entry__date__range=(start,end),account__number__in=SALES):
        totals[l.entry_id]+=l.credit-l.debit
    docs=defaultdict(list)
    for r in Receipt.objects.filter(journal_entry_id__in=totals,receipt_type="sale").prefetch_related("items"):
        docs[r.journal_entry_id].append(r)
    groups={};exceptions=[];allocated=ZERO
    for jid,amount in totals.items():
        receipts=docs[jid]
        if amount<=0 or len(receipts)!=1:
            if amount: exceptions.append((jid,amount,"Refund, correction or missing unique sales receipt"))
            continue
        r=receipts[0];items=list(r.items.all())
        values=[i.line_total for i in items]
        # Woo order line totals preserve actual discounts and rounding.
        if r.source=="woocommerce":
            raw=r.woo_snapshot.get("line_items",[])
            try:
                if len(raw)!=len(items): raise ValueError
                values=[Decimal(str(x["total"])) for x in raw]
                if any(int(x["quantity"])!=i.quantity or str(x.get("name",""))[:200]!=i.artwork_title for x,i in zip(raw,items)): raise ValueError
            except (ValueError,TypeError,KeyError,InvalidOperation):
                values=[]
        if not items or len(values)!=len(items) or any(not v.is_finite() or v<0 for v in values) or sum(values,ZERO)!=amount:
            exceptions.append((jid,amount,"Item totals do not agree with posted artwork revenue"))
            continue
        for i,v in zip(items,values):
            key=(i.artwork_title,i.item_type,i.size)
            g=groups.setdefault(key,dict(title=i.artwork_title,kind=i.get_item_type_display(),size=i.size,quantity=0,amount=ZERO,rows=[]))
            g["quantity"]+=i.quantity;g["amount"]+=v
            g["rows"].append(dict(receipt=r,journal=jid,quantity=i.quantity,amount=v))
            allocated+=v
    total=sum(totals.values(),ZERO)
    return dict(groups=sorted(groups.values(),key=lambda g:(g["title"].casefold(),g["kind"],g["size"])),exceptions=exceptions,allocated=allocated,ledger_total=total,unallocated=total-allocated,start=start,end=end)

@never_cache
@staff_member_required(login_url="/admin/login/")
def products(request):
    form=ProfitLossDates(request.GET if request.GET else default_profit_loss_dates())
    report=product_report(**form.cleaned_data) if form.is_valid() else None
    fmt=request.GET.get("format")
    if fmt:
        if not report:return HttpResponseBadRequest("Invalid report dates.")
        rows=[("P. Forbes Art",None),("Sales by Product — posted artwork revenue",None),(f"{report['start']} through {report['end']}",None)]
        for g in report["groups"]:
            rows.append((f"{g['title']} | {g['kind']} | {g['size']} | Quantity {g['quantity']}",g["amount"]))
            for x in g["rows"]:rows.append((f"Journal #{x['journal']} | Qty {x['quantity']}",x["amount"]))
        for jid,amount,reason in report["exceptions"]:rows.append((f"Unallocated journal #{jid}: {reason}",amount))
        rows.extend([("Itemized sales",report["allocated"]),("Unallocated net activity",report["unallocated"]),("Posted artwork revenue",report["ledger_total"])])
        return export(rows,"sales_by_product",fmt)
    return render(request,"accounting/product_report.html",dict(form=form,report=report,query=urlencode(form.cleaned_data) if report else ""))
