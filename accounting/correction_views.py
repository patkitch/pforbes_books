"""Auditable posted-entry reversal. Never rewrite or delete posted journal lines."""
from datetime import date

from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render

from .models import AuditEvent, JournalEntry, JournalLine
from .services import post_entry
from .period_controls import period_is_locked, LEDGER_START


class ReversalForm(forms.Form):
    date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}), initial=LEDGER_START
    )
    reason = forms.CharField(
        max_length=255, label="Reason for reversing the transaction"
    )

    def clean_date(self):
        value = self.cleaned_data["date"]
        if period_is_locked(value):
            raise forms.ValidationError("This accounting period is locked.")
        if value < LEDGER_START:
            raise forms.ValidationError("This new ledger begins January 1, 2026.")
        return value


@staff_member_required(login_url="/admin/login/")
def reverse_transaction(request, pk):
    original = get_object_or_404(
        JournalEntry.objects.prefetch_related("lines__account"), pk=pk
    )
    if original.status != "posted":
        raise Http404("Only posted entries can be reversed.")
    if original.reversed_by_entry_id is not None or original.source in ("manual_reversal","category_correction","reviewed_import","opening_balance"):
        raise Http404("This entry has already been reversed or is a reversal.")
    # Reversing the original alone would strand its category correction.
    from accounting_imports.models import ImportRow
    if ImportRow.objects.filter(status="posted",review_data__matched_journal=original.pk).exists():
        return HttpResponseForbidden("This journal is linked to an imported transaction; use a controlled source correction.")
    corrected_lines = [str(x) for x in original.lines.values_list("pk",flat=True)]
    if JournalEntry.objects.filter(source="category_correction",source_reference__in=corrected_lines).exists():
        return HttpResponseForbidden("This entry has a category correction. Use a reviewed compensating journal; automatic reversal is unavailable.")
    form = ReversalForm(
        request.POST or None,
        initial={"date": max(LEDGER_START, original.date)},
    )
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        if values["date"] < original.date:
            form.add_error("date", "A reversal cannot predate the original transaction.")
        else:
            with transaction.atomic():
                locked = JournalEntry.objects.select_for_update().get(pk=pk)
                if (
                    locked.status != "posted" or locked.reversed_by_entry_id is not None
                    or locked.source in ("manual_reversal","category_correction","reviewed_import","opening_balance")
                    or ImportRow.objects.filter(status="posted",review_data__matched_journal=locked.pk).exists()
                    or JournalEntry.objects.filter(source="category_correction",source_reference__in=[str(x) for x in locked.lines.values_list("pk",flat=True)]).exists()
                ):
                    return HttpResponseForbidden("This entry is no longer eligible for reversal.")
                reversal = JournalEntry.objects.create(
                    date=values["date"], payee=locked.payee,
                    description=f"Reversal of #{locked.pk}: {locked.description}"[:255],
                    memo=values["reason"], source="manual_reversal",
                    source_reference=str(locked.pk), created_by=request.user,
                )
                for line in locked.lines.all():
                    JournalLine.objects.create(
                        entry=reversal, account_id=line.account_id,
                        debit=line.credit, credit=line.debit,
                        memo=line.memo,
                    )
                post_entry(reversal.pk, actor=request.user)
                # A reversal belongs to the same vendor/customer as the original
                # entry, so contact-level totals net to zero without manual relinking.
                from accounting_contacts.models import TransactionParty
                from accounting_contacts.services import link_contact
                original_party = TransactionParty.objects.filter(
                    journal_entry_id=locked.pk
                ).first()
                if original_party:
                    link_contact(
                        reversal, vendor=original_party.vendor,
                        customer=original_party.customer, actor=request.user,
                        allow_inactive=True,
                    )
                locked.reversed_by_entry = reversal
                locked.save(update_fields=["reversed_by_entry"])
                AuditEvent.objects.create(
                    entry=locked, action="reversed", actor=request.user,
                    note=f"Reversal entry #{reversal.pk}: {values['reason']}",
                )
            return redirect("accounting:transaction_list")
    return render(request, "accounting/reversal_form.html", {
        "form": form, "entry": original,
    })
