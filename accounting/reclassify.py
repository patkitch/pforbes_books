"""Non-destructive P&L category correction linked to an original journal line."""
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction, IntegrityError
from django.shortcuts import get_object_or_404, redirect, render
from .models import Account, JournalEntry, JournalLine, AuditEvent
from .services import post_entry
from .period_controls import ensure_open_period
from accounting_contacts.models import TransactionParty
from accounting_contacts.services import link_contact

INCOME=("income","other_income")
EXPENSE=("expense","cogs","other_expense")

def family(a):
    return INCOME if a.account_type in INCOME else EXPENSE if a.account_type in EXPENSE else ()

def available(entry):
    if entry.status!="posted" or entry.reversed_by_entry_id or entry.source in ("manual_reversal","category_correction"):
        return []
    used=set(JournalEntry.objects.filter(source="category_correction").values_list("source_reference",flat=True))
    return [l for l in entry.lines.select_related("account") if family(l.account) and str(l.pk) not in used]

class CorrectionForm(forms.Form):
    line=forms.ModelChoiceField(queryset=JournalLine.objects.none(),label="Original category and amount")
    category=forms.ModelChoiceField(queryset=Account.objects.none(),label="Correct category")
    reason=forms.CharField(max_length=255)
    def __init__(self,*args,entry,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["line"].queryset=JournalLine.objects.filter(pk__in=[l.pk for l in available(entry)]).select_related("account")
        self.fields["line"].label_from_instance=lambda l: f"{l.account} | Debit {l.debit} | Credit {l.credit}"
        self.fields["category"].queryset=Account.objects.filter(is_active=True,children__isnull=True,account_type__in=INCOME+EXPENSE)
    def clean(self):
        d=super().clean()
        line,a=d.get("line"),d.get("category")
        if line and a and (a.pk==line.account_id or a.account_type not in family(line.account)):
            self.add_error("category","Choose a different category in the same income or expense family.")
        return d

def create_correction(entry,line,category,reason,actor):
    ensure_open_period(entry.date)
    if line.pk not in {l.pk for l in available(entry)}:
        raise ValidationError("Original line is no longer eligible.")
    if not category.is_active or category.children.exists() or category.pk==line.account_id or category.account_type not in family(line.account):
        raise ValidationError("Invalid replacement category.")
    e=JournalEntry.objects.create(date=entry.date,payee=entry.payee,
        description=f"Category correction of #{entry.pk}: {entry.description}"[:255],
        memo=reason,source="category_correction",source_reference=str(line.pk),created_by=actor)
    JournalLine.objects.create(entry=e,account=line.account,debit=line.credit,credit=line.debit)
    JournalLine.objects.create(entry=e,account=category,debit=line.debit,credit=line.credit)
    party=TransactionParty.objects.filter(journal_entry_id=entry.pk).first()
    if party:
        link_contact(e,vendor=party.vendor,customer=party.customer,actor=actor,allow_inactive=True)
    e=post_entry(e.pk,actor=actor)
    AuditEvent.objects.create(entry=entry,action="category_corrected",actor=actor,
        note=f"Journal #{e.pk}: {line.account} to {category}. {reason}")
    return e

@staff_member_required(login_url="/admin/login/")
def correct(request,pk):
    entry=get_object_or_404(JournalEntry,pk=pk)
    form=CorrectionForm(request.POST if request.method=="POST" and request.POST.get("action")=="preview" else None,entry=entry)
    preview=None
    error=""
    token=""
    try:
        if request.method=="POST":
            if request.POST.get("action")=="preview" and form.is_valid():
                ensure_open_period(entry.date)
                d=form.cleaned_data
                line,a=d["line"],d["category"]
                preview=(line,a,d["reason"])
                token=signing.dumps({"entry":entry.pk,"line":line.pk,"category":a.pk,"reason":d["reason"],"user":request.user.pk,"debit":str(line.debit),"credit":str(line.credit),"old":line.account_id},salt="category-correction")
            elif request.POST.get("action")=="post":
                d=signing.loads(request.POST.get("token",""),salt="category-correction",max_age=1800)
                if request.POST.get("confirm")!="yes" or d["entry"]!=pk or d["user"]!=request.user.pk:
                    raise ValidationError("Explicit approval of your own preview is required.")
                with transaction.atomic():
                    entry=JournalEntry.objects.select_for_update().get(pk=pk)
                    line=entry.lines.select_related("account").get(pk=d["line"])
                    a=Account.objects.get(pk=d["category"])
                    if (str(line.debit),str(line.credit),line.account_id)!=(d["debit"],d["credit"],d["old"]):
                        raise ValidationError("Original line changed. Preview again.")
                    create_correction(entry,line,a,d["reason"],request.user)
                return redirect("accounting:transaction_list")
    except (ValidationError,IntegrityError,signing.BadSignature,JournalLine.DoesNotExist,Account.DoesNotExist) as exc:
        error="; ".join(exc.messages) if isinstance(exc,ValidationError) else "Preview expired or changed. Nothing posted."
    return render(request,"accounting/reclassify.html",{"entry":entry,"form":form,"preview":preview,"token":token,"error":error})
