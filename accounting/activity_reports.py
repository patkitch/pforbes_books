"""Posted journal activity, grouped by contact or category. No receipt totals added."""
from collections import defaultdict
from decimal import Decimal
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse,HttpResponseBadRequest,Http404
from django.shortcuts import render
from accounting_contacts.models import TransactionParty,Receipt,Customer,Vendor
from accounting_profile.models import BusinessProfile
from .models import JournalLine
from .report_views import ProfitLossDates
from .date_ranges import working_year,reference_day
from .report_exports import make_pdf,make_xlsx
from django.utils import timezone
from datetime import date
ZERO=Decimal("0")
KINDS={
    "customer":("Sales by Customer",("income","other_income"),"customer"),
    "vendor":("Transaction List by Vendor",("expense","cogs","other_expense"),"vendor"),
    "income":("Sales and Income by Category",("income","other_income"),"account"),
    "expense":("Expenses and COGS by Category",("expense","cogs","other_expense"),"account"),
    "bank":("Bank and Credit Card Transactions",None,"account"),
    "ledger":("General Ledger Transaction Detail",None,"account"),
}
class ActivityForm(ProfitLossDates):
    account=forms.ModelChoiceField(queryset=__import__("accounting.models",fromlist=["Account"]).Account.objects.none(),required=False)
    contact=forms.IntegerField(required=False,min_value=1,max_value=9223372036854775807,widget=forms.HiddenInput)
    def __init__(self,*args,kind,**kwargs):
        super().__init__(*args,**kwargs)
        if kind=="bank":
            from .import_preview import eligible_import_accounts
            self.fields["account"].queryset=eligible_import_accounts()
        else: self.fields.pop("account")
        if kind in ("customer","vendor"):
            model=Customer if kind=="customer" else Vendor
            self.fields["contact"]=forms.ModelChoiceField(queryset=model.objects.all(),required=False,label="Contact")
        else:
            self.fields.pop("contact")

def activity(kind,start,end,contact=None,account=None):
    title,types,grouping=KINDS[kind]
    lines=JournalLine.objects.filter(entry__status="posted",entry__date__range=(start,end))
    if kind=="bank":
        from .import_preview import eligible_import_accounts
        lines=lines.filter(account__in=eligible_import_accounts())
        if account: lines=lines.filter(account=account)
    if types: lines=lines.filter(account__account_type__in=types)
    lines=list(lines.select_related("account","entry").order_by("entry__date","entry_id","pk"))
    ids={l.entry_id for l in lines}
    # Category corrections inherit the original contact when the correction has no explicit link.
    corrections={l.entry_id:int(l.entry.source_reference) for l in lines if l.entry.source=="category_correction" and l.entry.source_reference.isascii() and l.entry.source_reference.isdecimal()}
    original_ids=dict(JournalLine.objects.filter(pk__in=corrections.values()).values_list("pk","entry_id"))
    party_ids=ids|set(original_ids.values())
    parties={p.journal_entry_id:p for p in TransactionParty.objects.filter(journal_entry_id__in=party_ids).select_related("vendor","customer")}
    receipts=defaultdict(list)
    for doc in Receipt.objects.filter(journal_entry_id__in=ids).only("pk","title","journal_entry_id"):
        receipts[doc.journal_entry_id].append(doc)
    groups={}
    for l in lines:
        e=l.entry
        p=parties.get(e.pk) or parties.get(original_ids.get(corrections.get(e.pk)))
        person=getattr(p,grouping,None) if grouping!="account" else None
        if contact and (not person or person.pk!=contact.pk):continue
        if grouping=="account":
            key=l.account_id;label=str(l.account)
        else:
            key=person.pk if person else None;label=person.name if person else "Unassigned "+grouping
        g=groups.setdefault(key,dict(label=label,contact=person,rows=[],total=ZERO,debits=ZERO,credits=ZERO,purchases=set(),journals=set()))
        if kind in ("ledger","bank"): amount=l.debit-l.credit
        elif kind in ("customer","income"):amount=l.credit-l.debit
        else:amount=l.debit-l.credit
        g["total"]+=amount;g["debits"]+=l.debit;g["credits"]+=l.credit;g["journals"].add(e.pk)
        if kind=="customer" and person and amount>0 and e.source not in ("category_correction","manual_reversal") and not e.reversed_by_entry_id:g["purchases"].add(e.pk)
        g["rows"].append(dict(entry=e,account=l.account,amount=amount,debit=l.debit,credit=l.credit,receipts=receipts[e.pk],memo=l.memo))
    ordered=sorted(groups.values(),key=lambda g:g["label"].casefold())
    for g in ordered:g["purchase_count"]=len(g["purchases"]);g["journal_count"]=len(g["journals"])
    return dict(title=title,start=start,end=end,groups=ordered,total=sum((g["total"] for g in ordered),ZERO),debits=sum((g["debits"] for g in ordered),ZERO),credits=sum((g["credits"] for g in ordered),ZERO),kind=kind)

@staff_member_required(login_url="/admin/login/")
def activity_view(request,kind):
    if kind not in KINDS:raise Http404()
    year=working_year()
    defaults={"start":date(year,1,1),"end":reference_day(year,timezone.localdate())}
    form=ActivityForm({**defaults,**request.GET.dict()},kind=kind)
    report=activity(kind,**form.cleaned_data) if form.is_valid() else None
    fmt=request.GET.get("format")
    if fmt:
        if not report or fmt not in ("pdf","xlsx"):return HttpResponseBadRequest("Invalid dates or export format.")
        profile=BusinessProfile.objects.first()
        rows=[(profile.display_name if profile else "P. Forbes Art",None),(report["title"],None),(f'{report["start"]} through {report["end"]} · Cash basis · Posted only',None)]
        for g in report["groups"]:
            rows.append((g["label"],None))
            for x in g["rows"]:
                e=x["entry"]
                label=f"{e.date} | #{e.pk} | {e.description} | {x['account']}"
                if kind in ("ledger","bank"):
                    if x["debit"]:rows.append((label+" — Debit",x["debit"]))
                    if x["credit"]:rows.append((label+" — Credit",x["credit"]))
                else:rows.append((label,x["amount"]))
            if kind=="customer":rows.append((f"Purchases: {g['purchase_count']}",None))
            rows.append(("Total "+g["label"],g["total"]))
        rows.append(("Total net activity",report["total"]))
        if kind in ("ledger","bank"):rows.extend([("Total debits",report["debits"]),("Total credits",report["credits"])])
        response=HttpResponse(make_pdf(rows) if fmt=="pdf" else make_xlsx(rows),content_type="application/pdf" if fmt=="pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"]=f'attachment; filename="{kind}_{report["start"]}_{report["end"]}.{fmt}"'
        response["Cache-Control"]="no-store"
        return response
    from urllib.parse import urlencode
    params={}
    if report:
        params={"start":report["start"],"end":report["end"]}
        if form.cleaned_data.get("account"):params["account"]=form.cleaned_data["account"].pk
        if form.cleaned_data.get("contact"):params["contact"]=form.cleaned_data["contact"].pk
    return render(request,"accounting/activity_report.html",dict(form=form,report=report,title=KINDS[kind][0],kind=kind,query=urlencode(params)))
