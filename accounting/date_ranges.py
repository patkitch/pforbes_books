"""Explicit read-only report windows; never infer a year from future postings."""
from datetime import date,timedelta
import calendar
from django import forms
from django.utils import timezone
from accounting_profile.models import AccountingSettings
from .period_controls import LEDGER_START

PRESETS=[("ytd","Year to Date"),("month","This month"),("last_month","Last month"),("quarter","This quarter"),("year","Full year"),("last_year","Prior year"),("custom","Custom dates")]

def working_year():
    saved=AccountingSettings.objects.filter(pk=1).first()
    return saved.working_year if saved and LEDGER_START.year<=saved.working_year<=9998 else max(LEDGER_START.year,timezone.localdate().year)

def reference_day(year,today):
    if year<today.year: return date(year,12,31)
    if year>today.year: return date(year,1,1)
    return max(today,LEDGER_START)

class DashboardDates(forms.Form):
    year=forms.IntegerField(min_value=LEDGER_START.year,max_value=9998,label="Accounting year")
    preset=forms.ChoiceField(choices=PRESETS,label="Period")
    start=forms.DateField(required=False,widget=forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d"),label="From")
    end=forms.DateField(required=False,widget=forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d"),label="Through")
    def clean(self):
        d=super().clean()
        if "year" not in d or "preset" not in d:return d
        year,preset=d["year"],d["preset"]
        ref=reference_day(year,timezone.localdate())
        start,end=date(year,1,1),ref
        if preset=="custom":
            start,end=d.get("start"),d.get("end")
        elif preset=="year": end=date(year,12,31)
        elif preset=="last_year": start,end=date(year-1,1,1),date(year-1,12,31)
        elif preset=="month": start=ref.replace(day=1)
        elif preset=="last_month":
            end=ref.replace(day=1)-timedelta(days=1)
            start=end.replace(day=1)
        elif preset=="quarter": start=ref.replace(month=((ref.month-1)//3)*3+1,day=1)
        if not start or not end or start<LEDGER_START or end<start:
            raise forms.ValidationError("Choose a valid date range beginning January 1, 2026 or later.")
        d.update(start=start,end=end)
        return d
