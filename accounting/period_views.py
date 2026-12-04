"""Explicit staff-only cutoff changes; reopening is audited."""
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.shortcuts import render,redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from accounting_profile.models import PeriodControl,PeriodControlEvent
from accounting_imports.models import ImportRow
from .period_controls import ledger_start,configured_cutoff,locked_through
from .models import JournalEntry

class CloseForm(forms.Form):
    cutoff=forms.DateField(required=False,label="Close through (blank reopens all unlocked periods)",widget=forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d"))
    reason=forms.CharField(max_length=1000,widget=forms.Textarea(attrs={"rows":3}))
    confirm=forms.BooleanField(label="I reviewed the financial reports and understand this changes the posting lock.")
    def clean_cutoff(self):
        d=self.cleaned_data["cutoff"]
        if d and not ledger_start()<=d<=timezone.localdate():
            raise forms.ValidationError("Choose a date within the ledger and no later than today.")
        return d

@never_cache
@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def periods(request):
    control,_=PeriodControl.objects.select_for_update().get_or_create(pk=1)
    form=CloseForm(request.POST if request.method=="POST" else None,initial={"cutoff":control.closed_through})
    if request.method=="POST" and form.is_valid():
        target=form.cleaned_data["cutoff"]
        if target and (not control.closed_through or target>control.closed_through):
            if JournalEntry.objects.filter(date__range=(ledger_start(),target),status="draft").exclude(source="opening_balance").exists() or ImportRow.objects.filter(transaction_date__range=(ledger_start(),target),batch__undone_at__isnull=True,status__in=("pending","reviewed")).exists():
                form.add_error("cutoff","Resolve outstanding drafts and imported transactions before closing this period.")
        if not form.errors:
            if target!=control.closed_through:
                PeriodControlEvent.objects.create(previous=control.closed_through,current=target,reason=form.cleaned_data["reason"],actor=request.user)
                control.closed_through=target
                control.save(update_fields=["closed_through"])
            return redirect("accounting:period_controls")
    return render(request,"accounting/period_controls.html",dict(form=form,cutoff=locked_through(),configured=configured_cutoff(),events=PeriodControlEvent.objects.order_by("-pk")[:50]))
