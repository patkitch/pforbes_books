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
from .models import JournalEntry,SalesTaxRecord,AuditEvent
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
            address=o.payload.get("shipping") or {}
            destination=", ".join(str(address.get(k) or "").strip() for k in ("address_1","address_2","city","state","postcode","country") if address.get(k))
            return dict(label="WooCommerce #"+str(o.source_order_id),location=o.tax_review.get("jurisdiction",""),destination=destination,tax_lines=o.payload.get("tax_lines",[]),shipping=o.shipping_total)
    if entry.source=="reviewed_import" and kind=="stripe" and pk.isdecimal():
        p=StripePaymentImport.objects.filter(pk=int(pk)).first()
        if p:return dict(label="Stripe "+p.charge_id,location=p.review_data.get("jurisdiction",""),tax_lines=[],shipping=p.review_data.get("shipping","0"))
    return dict(label=entry.description,location="",tax_lines=[],shipping="")

class AllocationForm(forms.Form):
    treatment=forms.ChoiceField(label="Tax Status",choices=[("jurisdiction","Taxable"),("nontaxable","Non-taxable")],widget=forms.RadioSelect)
    rate=forms.ModelChoiceField(queryset=TaxJurisdictionRate.objects.none(),required=False,label="Verified jurisdiction rate")
    taxable=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,required=False,label="Verified taxable sales (absolute amount)")
    deduction_reason=forms.CharField(max_length=500,required=False,label="Reason / Memo")
    state_tax=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,required=False,initial=0)
    county_tax=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,required=False,initial=0)
    city_tax=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,required=False,initial=0)
    district_tax=forms.DecimalField(max_digits=14,decimal_places=2,min_value=ZERO,required=False,initial=0)
    evidence=forms.CharField(max_length=1000,required=False,widget=forms.Textarea(attrs={"rows":3}))
    correction_reason=forms.CharField(required=False,max_length=1000,label="Reason for revising a saved allocation")
    confirm=forms.BooleanField(label="I verified the tax status and any applicable tax amounts.")
    def __init__(self,*args,entry,**kwargs):
        super().__init__(*args,**kwargs)
        self.entry=entry
        # Hidden taxable-only controls can still be submitted by a browser
        # without JavaScript. Discard those irrelevant inputs for a non-taxable
        # classification, but always validate actual posted tax in clean().
        if self.is_bound and self.data.get("treatment")=="nontaxable":
            self.data=self.data.copy()
            for key in ("rate","taxable","state_tax","county_tax","city_tax","district_tax","evidence"):
                self.data[key]=""
        self.fields["rate"].queryset=TaxJurisdictionRate.objects.filter(effective_from__lte=entry.date)
    def clean(self):
        d=super().clean()
        if self.errors:return d
        gross,taxes,record=facts(self.entry)
        tax=sum(taxes.values(),ZERO)
        rate=d.get("rate")
        for k in ("taxable","state_tax","county_tax","city_tax","district_tax"):
            d[k]=d.get(k) or ZERO
        components=sum((d[k] for k in ("state_tax","county_tax","city_tax","district_tax")),ZERO)
        if len(taxes)>1 or d["taxable"]>abs(gross):
            raise forms.ValidationError("Mixed tax authorities or taxable amount exceeds the verified sale. Review journal first.")
        if d["treatment"]=="jurisdiction":
            if not d["taxable"] and gross: self.add_error("taxable","Enter the taxable amount.")
            if not d["evidence"]: self.add_error("evidence","Enter the source used to verify the allocation.")
            if not rate: self.add_error("rate","Select a verified jurisdiction.")
            elif TaxJurisdictionRate.objects.filter(state=rate.state,code=rate.code,effective_from__gt=rate.effective_from,effective_from__lte=self.entry.date).exists(): self.add_error("rate","Use the rate version effective on the sale date.")
            elif taxes and set(taxes)!={("2007" if rate.state=="KS" else "2010")}: self.add_error("rate","Jurisdiction state must match posted tax liability.")
            if components!=abs(tax): raise forms.ValidationError("Component amounts must equal actual posted tax, not an estimated tax.")
            if abs(gross)>d["taxable"] and not d["deduction_reason"]: self.add_error("deduction_reason","Explain nontaxable sales or deductions.")
        else:
            if tax or components or d["taxable"] or rate:
                raise forms.ValidationError("Non-taxable sales cannot have posted tax or a taxable allocation. Correct the journal first if necessary.")
            if not d["deduction_reason"]:self.add_error("deduction_reason","Explain why this sale is non-taxable for your filing.")
            d["evidence"]=d["evidence"] or d["deduction_reason"]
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
    editing=bool(old and (request.GET.get("revise")=="1" or request.POST.get("revise")=="1"))
    initial={"treatment":"jurisdiction" if taxes else "","taxable":record.taxable_amount if record else abs(gross) if taxes else None}
    source=evidence_for(entry)
    if not old:
        # Only explicitly identified components can be suggested. Ambiguous labels
        # or totals never matching the journal require manual verification.
        components=component_suggestion(source["tax_lines"],sum(taxes.values(),ZERO))
        if components:initial.update(components)
    if editing:
        initial.update(old.snapshot)
        if old.snapshot["treatment"]!="jurisdiction":
            initial["treatment"]="nontaxable"
            initial["deduction_reason"]=old.snapshot.get("deduction_reason") or old.snapshot["treatment"]
        initial.update(rate=old.rate_id,evidence=old.evidence)
    form=AllocationForm(request.POST or None,entry=entry,initial=initial)
    if request.method=="POST" and (not old or editing) and form.is_valid():
        if old and not form.cleaned_data["correction_reason"]:
            form.add_error("correction_reason","Enter a reason for changing the saved allocation.")
        try:ensure_open_period(entry.date,lock=True)
        except ValidationError as exc:form.add_error(None,exc)
        if not form.errors:
            d=form.cleaned_data
            new_snapshot={
                "gross":str(gross),"taxes":{k:str(v) for k,v in taxes.items()},"treatment":d["treatment"],"deduction_reason":d["deduction_reason"],
                **{k:str(d[k]) for k in ("taxable","state_tax","county_tax","city_tax","district_tax")}
            }
            if old:
                import json
                AuditEvent.objects.create(entry=entry,action="tax_allocation_revised",actor=request.user,note=json.dumps(dict(previous=old.snapshot,previous_rate=old.rate_id,previous_evidence=old.evidence,previous_actor=old.actor_id,reason=d["correction_reason"],replacement=new_snapshot,replacement_rate=d["rate"].pk if d["rate"] else None)))
            TaxSaleAllocation.objects.update_or_create(journal_id=pk,defaults=dict(rate=d["rate"],actor=request.user,evidence=d["evidence"],snapshot=new_snapshot))
            return redirect("accounting:tax_allocate",pk=pk)
    return render(request,"accounting/tax_allocate.html",dict(entry=entry,gross=gross,tax=sum(taxes.values(),ZERO),source=source,form=form,allocation=old,editing=editing,history=entry.audit_events.filter(action="tax_allocation_revised")))

def component_suggestion(lines,tax):
    import re
    from decimal import InvalidOperation
    result={k+"_tax":ZERO for k in ("state","county","city","district")}
    if not isinstance(lines,list) or not lines or tax<=0:return {}
    for line in lines:
        if not isinstance(line,dict):return {}
        label=str(line.get("label","")).casefold()
        keys=[k for k in ("state","county","city","district") if re.search(r"\b"+k+r"\b",label)]
        if len(keys)!=1:return {}
        try:
            value=Decimal(str(line["tax_total"]))+Decimal(str(line.get("shipping_tax_total","0")))
            if not value.is_finite() or value<0 or value!=value.quantize(Decimal(".01")):return {}
        except (KeyError,InvalidOperation,ValueError,TypeError):return {}
        result[keys[0]+"_tax"]+=value
    return result if sum(result.values(),ZERO)==tax else {}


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
            excluded.append(dict(entry=e,gross=gross,treatment="Non-taxable",reason=s.get("deduction_reason") or s["treatment"]))
            continue
        rate=a.rate
        key=rate.pk
        row=groups.setdefault(key,dict(rate=rate,gross=ZERO,taxable=ZERO,deductions=ZERO,state_tax=ZERO,county_tax=ZERO,city_tax=ZERO,district_tax=ZERO,tax=ZERO,deduction_categories={}))
        sign=-1 if gross<0 else 1
        tax_sign=-1 if sum(taxes.values(),ZERO)<0 else 1
        taxable=Decimal(s["taxable"])*sign
        row["gross"]+=gross;row["taxable"]+=taxable;row["deductions"]+=gross-taxable
        if s["deduction_reason"]:
            label=s["deduction_reason"];row["deduction_categories"][label]=row["deduction_categories"].get(label,ZERO)+gross-taxable
        for k in ("state_tax","county_tax","city_tax","district_tax"):row[k]+=Decimal(s[k])*tax_sign
        row["tax"]+=sum(taxes.values(),ZERO)
    return dict(groups=list(groups.values()),pending=pending,excluded=excluded)
