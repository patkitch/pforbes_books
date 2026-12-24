"""Verified rate versions. Never derive a tax rate from rounded payment amounts."""
from decimal import Decimal
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction,IntegrityError
from django.shortcuts import render,redirect
from accounting_profile.models import TaxJurisdictionRate

class RateForm(forms.ModelForm):
    confirm=forms.BooleanField(label="I verified these component rates, code and effective date against an official source.")
    class Meta:
        model=TaxJurisdictionRate
        fields=("state","county","city","code","special_district","effective_from","state_rate","county_rate","city_rate","district_rate","evidence")
        widgets={"effective_from":forms.DateInput(attrs={"type":"date"}),"evidence":forms.Textarea(attrs={"rows":2})}
    def clean_code(self): return self.cleaned_data["code"].strip().upper()
    def clean(self):
        d=super().clean()
        vals=[d.get(x) for x in ("state_rate","county_rate","city_rate","district_rate")]
        if all(v is not None for v in vals) and (min(vals)<0 or sum(vals)>Decimal("100")):
            raise forms.ValidationError("Enter percentage rates from 0 to 100; combined rate cannot exceed 100%.")
        if d.get("district_rate") and not d.get("special_district"):
            self.add_error("special_district","Identify the applicable special district(s).")
        return d

@staff_member_required(login_url="/admin/login/")
def directory(request):
    form=RateForm(request.POST or None)
    if request.method=="POST" and form.is_valid():
        try:
            with transaction.atomic():
                obj=form.save(commit=False);obj.verified_by=request.user;obj.save()
        except IntegrityError: form.add_error(None,"This code and effective date already exist. Historical rates are preserved.")
        else: return redirect("accounting:tax_directory")
    return render(request,"accounting/tax_directory.html",{"form":form,"rates":TaxJurisdictionRate.objects.all()})
