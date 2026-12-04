"""Explicit verification of imported tax allocations; not a tax rate calculator."""
from decimal import Decimal,InvalidOperation
from django import forms
from django.core.exceptions import ValidationError
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.shortcuts import get_object_or_404,redirect,render
from django.http import HttpResponseBadRequest
from django.utils import timezone
from accounting.models import Account
from accounting.import_preview import eligible_import_accounts
from .models import WooOrderImport

def tax_accounts():
    return Account.objects.filter(is_active=True,account_type="liability",children__isnull=True).exclude(pk__in=eligible_import_accounts().values("pk")).filter(number__in=("2007","2010"))

def jurisdiction_matches(account,jurisdiction):
    import re
    if not account: return False
    j=jurisdiction.strip().casefold()
    states={"2007":r"\b(?:kansas|ks)\b","2010":r"\b(?:missouri|mo)\b"}
    if account.number not in states: return False
    j=re.sub(r"\bkansas city\b","",j)
    return bool(re.search(states[account.number],j)) and not any(re.search(pattern,j) for number,pattern in states.items() if number!=account.number)

class TaxReviewForm(forms.Form):
    jurisdiction=forms.CharField(max_length=160,label="Verified tax jurisdiction")
    account=forms.ModelChoiceField(queryset=Account.objects.none(),label="Sales tax payable account")
    evidence=forms.CharField(max_length=500,label="Verification source",widget=forms.Textarea(attrs={"rows":3}))
    confirm=forms.BooleanField(label="I verified the jurisdiction, collected tax and payable account against the order and tax records.")
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["account"].queryset=tax_accounts()
    def clean(self):
        d=super().clean()
        a=d.get("account")
        j=d.get("jurisdiction","").casefold()
        if a and not jurisdiction_matches(a,j):
            self.add_error("jurisdiction","Enter the verified state (Kansas or Missouri) matching the payable account.")
        return d

def verified_account(order):
    d=order.tax_review
    a=tax_accounts().filter(pk=d.get("account")).first()
    try:
        amount_matches=Decimal(str(d.get("amount")))==order.tax_total
    except (InvalidOperation,ValueError,TypeError):
        amount_matches=False
    if not a or not d.get("jurisdiction") or not d.get("evidence") or not amount_matches or not d.get("reviewed_by"):
        raise ValidationError("Verify the sales tax jurisdiction and payable account on WooCommerce order #"+str(order.source_order_id)+" before posting.")
    if not jurisdiction_matches(a,d["jurisdiction"]):
        raise ValidationError("Verified state does not match the sales tax payable account.")
    return a

@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def review(request,pk):
    from .posting import sale_posted
    order=get_object_or_404(WooOrderImport.objects.select_for_update(),pk=pk)
    if not order.tax_total or sale_posted("woo",pk):
        return HttpResponseBadRequest("Only unposted taxable orders can be reviewed here.")
    form=TaxReviewForm(request.POST if request.method=="POST" else None,initial=order.tax_review)
    if request.method=="POST" and form.is_valid():
        d=form.cleaned_data
        order.tax_review={"account":d["account"].pk,"jurisdiction":d["jurisdiction"],"evidence":d["evidence"],"amount":str(order.tax_total),"reviewed_by":request.user.pk,"reviewed_at":timezone.now().isoformat()}
        order.save(update_fields=["tax_review"])
        return redirect("accounting:woo_detail",pk=pk)
    return render(request,"accounting_imports/tax_review.html",{"order":order,"form":form})
