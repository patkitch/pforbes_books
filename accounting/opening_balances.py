"""One initial, balanced conversion journal; never copy full personal statements."""
from datetime import date
from decimal import Decimal
from django import forms
from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction,IntegrityError
from django.shortcuts import render,redirect
from django.views.decorators.cache import never_cache
from .models import Account,JournalEntry,JournalLine,AuditEvent
from .services import post_entry
from .period_controls import ledger_start,ensure_open_period

SALT="opening-balances-v1"
START=date(2027,1,1)
def accounts():
    return Account.objects.filter(is_active=True,account_type__in=("asset","liability","equity"),children__isnull=True).order_by("number")

class OpeningForm(forms.Form):
    evidence=forms.CharField(max_length=500,label="Source of verified business balances",widget=forms.Textarea(attrs={"rows":2}))
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.accounts=list(accounts())
        for a in self.accounts:
            self.fields["balance_"+str(a.pk)]=forms.DecimalField(label=str(a),required=False,max_digits=14,decimal_places=2,widget=forms.NumberInput(attrs={"step":"0.01"}),help_text=a.normal_side_label+" normal balance; negative for opposite side.")
    def clean(self):
        d=super().clean()
        lines=[]
        for a in self.accounts:
            v=d.get("balance_"+str(a.pk)) or Decimal("0")
            if v:
                net=v if a.normal_side=="debit" else -v
                lines.append((a.pk,str(max(net,Decimal("0"))),str(max(-net,Decimal("0")))))
        debit=sum((Decimal(x[1]) for x in lines),Decimal("0"))
        credit=sum((Decimal(x[2]) for x in lines),Decimal("0"))
        if not self.errors and debit!=credit:
            raise forms.ValidationError(f"Opening balances must balance. Debits {debit:.2f}; credits {credit:.2f}; difference {debit-credit:.2f}. Enter verified equity, not an automatic plug.")
        d.update(lines=lines,debit=debit,credit=credit)
        return d

def eligibility():
    ensure_open_period(START)
    if JournalEntry.objects.filter(source="opening_balance").exists():
        raise ValidationError("Opening balances have already been established.")
    if JournalEntry.objects.filter(status="posted").exists():
        raise ValidationError("This ledger already contains posted history. Balances carry forward automatically; do not enter them again. Use a clean production ledger for conversion.")

@transaction.atomic
def establish(data,actor):
    # Serialize competing conversion requests using the account rows and unique source key.
    if getattr(settings,"ACCOUNTING_HOSTED_READ_ONLY",False):
        raise ValidationError("Opening balance approval is disabled during hosted rehearsal.")
    ensure_open_period(START,lock=True)
    active={a.pk:a for a in accounts().select_for_update()}
    eligibility()
    if data.get("accounts") != [[a.pk,a.number,a.name,a.account_type,a.normal_side] for a in active.values()]:
        raise ValidationError("Opening account definitions changed. Preview again.")
    if data.get("start")!=START.isoformat() or data.get("ledger_start")!=ledger_start().isoformat():
        raise ValidationError("Accounting conversion date changed. Preview again.")
    lines=data["lines"]
    if any(pk not in active for pk,d,c in lines) or len({pk for pk,d,c in lines})!=len(lines):
        raise ValidationError("Account list changed. Preview again.")
    if not lines:
        # A zero-opening declaration is auditable without a fake zero-value posted journal.
        entry=JournalEntry.objects.create(date=START,description="Zero opening balances confirmed",memo=data["evidence"],source="opening_balance",source_reference="initial",created_by=actor)
        AuditEvent.objects.create(entry=entry,actor=actor,action="zero_opening_confirmed",note="No financial journal lines required.")
        return entry
    entry=JournalEntry.objects.create(date=START,description="Initial business opening balances",memo=data["evidence"],source="opening_balance",source_reference="initial",created_by=actor)
    for pk,d,c in lines:
        JournalLine.objects.create(entry=entry,account_id=pk,debit=Decimal(d),credit=Decimal(c))
    post_entry(entry.pk,actor=actor)
    return entry

@never_cache
@staff_member_required(login_url="/admin/login/")
def opening(request):
    form=OpeningForm(request.POST if request.method=="POST" and request.POST.get("action")=="preview" else None)
    error=None;token="";preview=[]
    existing=JournalEntry.objects.filter(source="opening_balance").first()
    try: eligibility()
    except ValidationError as exc: error="; ".join(exc.messages)
    if request.method=="POST" and not error:
        try:
            if request.POST.get("action")=="preview" and form.is_valid():
                d=form.cleaned_data
                preview=[(Account.objects.get(pk=pk),debit,credit) for pk,debit,credit in d["lines"]]
                token=signing.dumps({"user":request.user.pk,"lines":d["lines"],"evidence":d["evidence"],"accounts":[[a.pk,a.number,a.name,a.account_type,a.normal_side] for a in form.accounts],"start":START.isoformat(),"ledger_start":ledger_start().isoformat()},salt=SALT)
            elif request.POST.get("action")=="post":
                if request.POST.get("confirm")!="yes": raise ValidationError("Explicit confirmation required.")
                data=signing.loads(request.POST.get("token",""),salt=SALT,max_age=900)
                if data["user"]!=request.user.pk: raise ValidationError("Preview belongs to another user.")
                establish(data,request.user)
                return redirect("accounting:opening_balances")
        except (ValidationError,signing.BadSignature,IntegrityError) as exc:
            error="Opening balances not saved: "+str(exc)
    return render(request,"accounting/opening_balances.html",dict(form=form,error=error,existing=existing,token=token,preview=preview,start=START))
