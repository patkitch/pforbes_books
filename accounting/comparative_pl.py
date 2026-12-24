"""Comparative cash-basis P&L. Pre-conversion and future periods are unavailable."""
import calendar
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render
from django.http import HttpResponseBadRequest
from django.utils import timezone
from django.views.decorators.cache import never_cache
from .date_ranges import working_year
from .period_controls import ledger_start
from .reporting import profit_and_loss
from .verification_exports import export

ZERO=Decimal("0")
class ComparisonForm(forms.Form):
    year=forms.IntegerField(min_value=2026,max_value=9998)
    mode=forms.ChoiceField(choices=[("month","Monthly"),("quarter","Quarterly"),("year","Year over year")])
    through=forms.DateField(required=False,widget=forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d"),label="Through date (optional)")
    def clean(self):
        d=super().clean()
        if d.get("through") and d.get("year") and d["through"].year!=d["year"]:
            self.add_error("through","Through date must be in the selected year.")
        return d

def compare(year,mode,through=None,*,today=None):
    today=today or timezone.localdate()
    end=min(through or date(year,12,31),today)
    periods=[]
    if mode=="year":
        chosen=through or min(date(year,12,31),today) if year<=today.year else through or date(year,12,31)
        last=chosen.replace(year=year-1,day=min(chosen.day,calendar.monthrange(year-1,chosen.month)[1]))
        periods=[(str(year-1),date(year-1,1,1),last),(str(year),date(year,1,1),chosen)]
    else:
        step=1 if mode=="month" else 3
        for m in range(1,13,step):
            last=m+step-1
            periods.append((calendar.month_abbr[m] if step==1 else f"Q{(m-1)//3+1}",date(year,m,1),date(year,last,calendar.monthrange(year,last)[1])))
    reports=[]
    columns=[]
    for label,a,b in periods:
        cutoff=min(b,today)
        if a.year==year: cutoff=min(cutoff,end)
        available=a>=ledger_start() and cutoff>=a
        columns.append(dict(label=label,start=a,end=cutoff if available else b,available=available,partial=available and cutoff<b))
        reports.append(profit_and_loss(a,cutoff) if available else None)
    rows=[]
    for key,title in (("income","Income"),("cogs","Cost of Goods Sold"),("expense","Operating Expenses"),("other_income","Other Income"),("other_expense","Other Expenses")):
        labels={}
        maps=[]
        for r in reports:
            group=next((g for g in r["groups"] if g["key"]==key),None) if r else None
            values={}
            if group:
                for x in group["rows"]:
                    a=x["account"]; k=(a.number,bool(x.get("is_subtotal")))
                    labels[k]=("Subtotal " if k[1] else "")+str(a)
                    values[k]=x["amount"]
            maps.append(values)
        for k,label in sorted(labels.items(),key=lambda kv:(("4019" if kv[0][1] and kv[0][0]=="4010" else kv[0][0]),kv[0][1])):
            rows.append(dict(label=label,values=[m.get(k,ZERO) if r else None for m,r in zip(maps,reports)],total=False))
        rows.append(dict(label="Total "+title,values=[r["totals"][key] if r else None for r in reports],total=True))
        if key in ("cogs","expense"):
            metric="gross_profit" if key=="cogs" else "operating_profit"
            rows.append(dict(label=metric.replace("_"," ").title(),values=[r[metric] if r else None for r in reports],total=True))
    rows.append(dict(label="Net profit / loss",values=[r["net_profit"] if r else None for r in reports],total=True))
    if mode=="year":
        columns.append(dict(label="Change",available=all(r is not None for r in reports)))
        for row in rows:
            a,b=row["values"]
            row["values"].append(b-a if a is not None and b is not None else None)
    else:
        columns.append(dict(label="Total available periods",available=any(r is not None for r in reports)))
        for row in rows:
            v=[x for x in row["values"] if x is not None]
            row["values"].append(sum(v,ZERO) if v else None)
    return dict(columns=columns,rows=rows,year=year,mode=mode)

@never_cache
@staff_member_required(login_url="/admin/login/")
def comparison(request):
    form=ComparisonForm(request.GET if request.GET else {"year":working_year(),"mode":"month"})
    report=compare(**form.cleaned_data) if form.is_valid() else None
    fmt=request.GET.get("format")
    if fmt:
        if not report:return HttpResponseBadRequest("Invalid report parameters.")
        rows=[("P. Forbes Art",None),("Comparative Profit & Loss — cash basis, posted only",None)]
        for idx,col in enumerate(report["columns"]):
            rows.append((col["label"],None))
            if not col["available"]:
                rows.append(("No comparable ledger period",None));continue
            if col.get("start"):rows.append((f"{col['start']} through {col['end']}",None))
            for row in report["rows"]:rows.append((row["label"],row["values"][idx]))
        return export(rows,f"comparative_pl_{report['year']}_{report['mode']}",fmt)
    return render(request,"accounting/comparative_pl.html",dict(form=form,report=report,query=urlencode({k:v for k,v in form.cleaned_data.items() if v is not None}) if report else ""))
