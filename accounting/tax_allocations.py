"""Tax review derived from posted journals, not processor duplicates.
Allocations are filing evidence only; no financial entries are created.
"""
from decimal import Decimal
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.shortcuts import get_object_or_404,render,redirect
from django.core.exceptions import ValidationError
from accounting_profile.models import TaxJurisdictionRate,TaxSaleAllocation
from .models import JournalEntry,SalesTaxRecord
from .period_controls import ensure_open_period
ZERO=Decimal("0")
SALE_ACCOUNTS=("4011","4012","4013","4014","4015","4008")
def facts(entry):
    lines=list(entry.lines.select_related("account"))
    gross=sum((l.credit-l.debit for l in lines if l.account.number in SALE_ACCOUNTS),ZERO)
    taxes={number:sum((l.credit-l.debit for l in lines if l.account.number==number),ZERO) for number in ("2007","2010")}
    taxes={k:v for k,v in taxes.items() if v}
    record=SalesTaxRecord.objects.filter(journal_entry=entry).first()
    if record and not gross: gross=record.sale_amount
    # Existing linked tax register supplies the amount only if no sales account was used.
    return gross,taxes,record

def sale_entries(start,end):
    return JournalEntry.objects.filter(status="posted",date__range=(start,end)).filter(
        lines__account__number__in=SALE_ACCOUNTS+("2007","2010")
    ).exclude(source__in=("sales_tax","opening_balance","category_correction")).distinct().prefetch_related("lines__account")

def evidence_for(entry):
    from accounting_imports.models import WooOrderImport,StripePaymentImport,ExistingWooSettlement
    link=ExistingWooSettlement.objects.filter(journal_entry_id=entry.pk).first()
    kind,_,pk=entry.source_reference.partition(":")
    if link or (entry.source=="reviewed_import" and kind=="woo" and pk.isdecimal()):
        o=link.order if link else WooOrderImport.objects.filter(pk=int(pk)).first()
        if o:
            return dict(label="WooCommerce #"+str(o.source_order_id),location=o.tax_review.get("jurisdiction",""),tax_lines=o.payload.get("tax_lines",[]),shipping=o.shipping_total)
    if entry.source=="reviewed_import" and kind=="stripe" and pk.isdecimal():
        p=StripePaymentImport.objects.filter(pk=int(pk)).first()
        if p:return dict(label="Stripe "+p.charge_id,location=p.review_data.get("jurisdiction",""),tax_lines=[],shipping=p.review_data.get("shipping","0"))
    return dict(label=entry.description,location="",tax_lines=[],shipping="")

class AllocationForm(forms.Form):
    treatment=forms.ChoiceField(choices=[("jurisdiction","Report in verified jurisdiction"),("outside","Outside KS/MO filing scope"),("gallery","Gallery remits tax"),("adjustment","Non-sale / correction — review separately")])
    rate=forms.ModelChoiceField(queryset=TaxJurisdictionRate.objects.none(),required=False,label="Verified jurisdiction rate")
    taxable=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,label="Verified taxable sales (absolute amount)")
    deduction_reason=forms.CharField(max_length=500,required=False,label="Deduction category / explanation")
    state_tax=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,initial=0)
    county_tax=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,initial=0)
    city_tax=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,initial=0)
    district_tax=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,initial=0)
    evidence=forms.CharField(max_length=1000,widget=forms.Textarea(attrs={"rows":3}))
    confirm=forms.BooleanField(label="I verified the sale, jurisdiction, taxable amount and actual tax allocation.")
    def __init__(self,*args,entry,**kwargs):
        super().__init__(*args,**kwargs)
        self.entry=entry
        self.fields["rate"].queryset=TaxJurisdictionRate.objects.filter(effective_from__lte=entry.date)
    def clean(self):
        d=super().clean()
        if self.errors:return d
        gross,taxes,record=facts(self.entry)
        tax=sum(taxes.values(),ZERO)
        rate=d.get("rate")
        components=sum((d[k] for k in ("state_tax","county_tax","city_tax","district_tax")),ZERO)
        if len(taxes)>1 or d["taxable"]>abs(gross):
            raise forms.ValidationError("Mixed tax authorities or taxable amount exceeds the verified sale. Review journal first.")
        if d["treatment"]=="jurisdiction":
            if not rate: self.add_error("rate","Select a verified jurisdiction.")
            elif TaxJurisdictionRate.objects.filter(state=rate.state,code=rate.code,effective_from__gt=rate.effective_from,effective_from__lte=self.entry.date).exists(): self.add_error("rate","Use the rate version effective on the sale date.")
            elif taxes and set(taxes)!={("2007" if rate.state=="KS" else "2010")}: self.add_error("rate","Jurisdiction state must match posted tax liability.")
            if components!=abs(tax): raise forms.ValidationError("Component amounts must equal actual posted tax, not an estimated tax.")
            if abs(gross)>d["taxable"] and not d["deduction_reason"]: self.add_error("deduction_reason","Explain nontaxable sales or deductions.")
        elif tax or components or d["taxable"] or rate:
            raise forms.ValidationError("Tax-bearing entries require verified jurisdiction allocation. For other treatment enter zero taxable/component amounts and no rate.")
        return d

@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def allocate(request,pk):
    entry=get_object_or_404(JournalEntry.objects.select_for_update(),pk=pk,status="posted")
    gross,taxes,record=facts(entry)
    if entry.source in ("opening_balance","sales_tax","category_correction"):
        from django.http import HttpResponseBadRequest
        return HttpResponseBadRequest("Not an allocatable sale.")
    old=TaxSaleAllocation.objects.filter(journal_id=pk).first()
    initial={"taxable":record.taxable_amount if record else None}
    form=AllocationForm(request.POST or None,entry=entry,initial=initial)
    if request.method=="POST" and not old and form.is_valid():
        try: ensure_open_period(entry.date,lock=True)
        except ValidationError as exc: form.add_error(None,exc)
        else:
            d=form.cleaned_data
            TaxSaleAllocation.objects.create(journal_id=pk,rate=d["rate"],actor=request.user,evidence=d["evidence"],snapshot={
                "gross":str(gross),"taxes":{k:str(v) for k,v in taxes.items()},"treatment":d["treatment"],"deduction_reason":d["deduction_reason"],
                **{k:str(d[k]) for k in ("taxable","state_tax","county_tax","city_tax","district_tax")}
            })
            return redirect("accounting:tax_allocate",pk=pk)
    return render(request,"accounting/tax_allocate.html",dict(entry=entry,gross=gross,tax=sum(taxes.values(),ZERO),source=evidence_for(entry),form=form,allocation=old))

def quarter_review(start,end):
    groups={};pending=[];excluded=[]
    for e in sale_entries(start,end):
        gross,taxes,record=facts(e)
        if not gross and not taxes:continue
        a=TaxSaleAllocation.objects.filter(journal_id=e.pk).select_related("rate").first()
        if not a or a.snapshot["gross"]!=str(gross) or a.snapshot["taxes"]!={k:str(v) for k,v in taxes.items()}:
            pending.append(dict(entry=e,gross=gross,tax=sum(taxes.values(),ZERO),source=evidence_for(e)["label"]))
            continue
        s=a.snapshot
        if s["treatment"]!="jurisdiction":
            excluded.append(dict(entry=e,gross=gross,treatment=s["treatment"]))
            continue
        rate=a.rate
        key=rate.pk
        row=groups.setdefault(key,dict(rate=rate,gross=ZERO,taxable=ZERO,deductions=ZERO,state_tax=ZERO,county_tax=ZERO,city_tax=ZERO,district_tax=ZERO,tax=ZERO,deduction_categories={}))
        sign=-1 if gross<0 else 1
        taxable=Decimal(s["taxable"])*sign
        row["gross"]+=gross;row["taxable"]+=taxable;row["deductions"]+=gross-taxable
        if s["deduction_reason"]:
            label=s["deduction_reason"];row["deduction_categories"][label]=row["deduction_categories"].get(label,ZERO)+gross-taxable
        for k in ("state_tax","county_tax","city_tax","district_tax"):row[k]+=Decimal(s[k])*sign
        row["tax"]+=sum(taxes.values(),ZERO)
    return dict(groups=list(groups.values()),pending=pending,excluded=excluded)
