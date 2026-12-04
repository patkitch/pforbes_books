from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render, redirect
from django.db import transaction
from django.core.validators import MinValueValidator, MaxValueValidator
from .models import AccountingSettings
from accounting_imports.posting_views import MappingForm

class SettingsForm(MappingForm):
    working_year = forms.IntegerField(min_value=2026, max_value=2099, label="Working year")
    accounting_method = forms.ChoiceField(choices=[("cash", "Cash basis"), ("accrual", "Accrual — not implemented")])
    def clean_accounting_method(self):
        if self.cleaned_data["accounting_method"] != "cash":
            raise forms.ValidationError("Accrual accounting requires receivables and payables and is not yet available.")
        return "cash"

@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def settings_view(request):
    from accounting_imports.posting_views import default_mapping
    obj = AccountingSettings.objects.select_for_update().filter(pk=1).first()
    initial = {**default_mapping(), "working_year": obj.working_year if obj else 2027, "accounting_method": "cash"}
    form = SettingsForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        AccountingSettings.objects.update_or_create(pk=1, defaults={
            "working_year": values["working_year"], "accounting_method": "cash",
            "posting_mapping": {k: v.pk if v else None for k,v in values.items() if k not in ("working_year","accounting_method")}
        })
        return redirect("accounting:business_profile")
    return render(request, "accounting_profile/accounting_settings.html", {"form": form})
