"""Business ledger reconciliation, separate from full personal statement completeness."""
from decimal import Decimal
from datetime import date
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import render, redirect
from django.views.decorators.cache import never_cache
from accounting_profile.models import StatementReview
from .models import Account, JournalLine
from .import_preview import eligible_import_accounts
from .period_controls import ledger_start

KIND="ledger_reconciliation_v1"
SALT="ledger-reconciliation-v1"
ZERO=Decimal("0")

def history(account=None):
    qs=StatementReview.objects.filter(snapshot__kind=KIND)
    return qs.filter(account_id=account.pk) if account else qs

def lines_at(account,end):
    sign=1 if account.account_type=="asset" else -1
    return [dict(id=l.pk,journal=l.entry_id,day=l.entry.date.isoformat(),description=l.entry.description,
        amount=str((l.debit-l.credit)*sign)) for l in JournalLine.objects.filter(account=account,
        entry__status="posted",entry__date__lte=end).select_related("entry").order_by("entry__date","pk")]

def prior_review(account):
    reopened=StatementReview.objects.filter(account_id=account.pk,snapshot__kind="ledger_reconciliation_reopen_v1").values_list("snapshot",flat=True)
    return history(account).exclude(pk__in=[s["review"] for s in reopened]).order_by("-end","-pk").first()

def calculation(account,start,end,target,selected,*,business_only=False):
    if start<ledger_start() or start>end: raise ValidationError("Invalid statement period.")
    if account.account_type=="liability" and not business_only:
        raise ValidationError("For mixed-use cards, enter the verified business-only statement balance.")
    prior=prior_review(account)
    if prior and start<=prior.end:
        raise ValidationError("Start after the previous completed reconciliation.")
    if prior and (start-prior.end).days!=1:
        raise ValidationError("Statement periods must be consecutive.")
    all_lines=lines_at(account,end)
    by_id={r["id"]:r for r in all_lines}
    carried=[]
    if prior:
        if lines_at(account,prior.end)!=prior.snapshot["ledger_lines"]:
            raise ValidationError("Previously reconciled ledger changed. Review the prior period before continuing.")
        carried=prior.snapshot["cleared_ids"]
    if len(selected)!=len(set(selected)) or set(selected)&set(carried) or not set(selected)<=set(by_id):
        raise ValidationError("Invalid or previously cleared transaction selection.")
    cleared=sorted(set(carried)|set(selected))
    balance=sum((Decimal(by_id[i]["amount"]) for i in cleared),ZERO)
    ledger=sum((Decimal(r["amount"]) for r in all_lines),ZERO)
    return dict(kind=KIND,account=account.pk,start=start.isoformat(),end=end.isoformat(),target=str(target),
        business_only=business_only,cleared_ids=cleared,new_ids=sorted(selected),ledger_lines=all_lines,
        cleared_balance=str(balance),ledger_balance=str(ledger),outstanding=str(ledger-balance),
        difference=str(target-balance),prior=prior.pk if prior else None)

class ReconcileForm(forms.Form):
    account=forms.ModelChoiceField(queryset=Account.objects.none())
    start=forms.DateField(widget=forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d"))
    end=forms.DateField(widget=forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d"))
    target=forms.DecimalField(max_digits=14,decimal_places=2,label="Verified statement ending balance (business portion only for cards)")
    business_only=forms.BooleanField(required=False,label="I verified the business-only balance, excluding personal activity")
    evidence=forms.CharField(max_length=500,label="Statement reference and explanation of business-only balance, if applicable")
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["account"].queryset=eligible_import_accounts().filter(children__isnull=True)

@never_cache
@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def reconcile(request):
    action=request.POST.get("action","") if request.method=="POST" else ""
    form=ReconcileForm(request.POST if action in ("load","preview") else None)
    rows=[];result=None;token="";error=""
    try:
        if action in ("load","preview") and form.is_valid():
            d=form.cleaned_data
            selected=[int(x) for x in request.POST.getlist("cleared")] if action=="preview" else []
            if len(selected)>5000: raise ValidationError("Too many selected transactions.")
            result=calculation(d["account"],d["start"],d["end"],d["target"],selected,business_only=d["business_only"])
            prior=prior_review(d["account"])
            previous=set(prior.snapshot["cleared_ids"]) if prior else set()
            rows=[{**r,"checked":r["id"] in selected} for r in result["ledger_lines"] if r["id"] not in previous]
            if action=="preview" and Decimal(result["difference"])==ZERO:
                token=signing.dumps(dict(user=request.user.pk,result=result,evidence=d["evidence"]),salt=SALT,compress=True)
        elif action=="reopen":
            if request.POST.get("confirm")!="yes": raise ValidationError("Explicit confirmation required.")
            reason=request.POST.get("reason","").strip()
            if not reason or len(reason)>500: raise ValidationError("Enter a correction reason (up to 500 characters).")
            item=history().filter(pk=int(request.POST.get("review",""))).first()
            if not item: raise ValidationError("Reconciliation unavailable.")
            a=Account.objects.select_for_update().get(pk=item.account_id)
            latest=prior_review(a)
            if not latest or latest.pk!=item.pk: raise ValidationError("Reopen the latest completed period first.")
            from .period_controls import ensure_open_period
            ensure_open_period(item.start,lock=True)
            StatementReview.objects.create(account_id=a.pk,start=item.start,end=item.end,snapshot={"kind":"ledger_reconciliation_reopen_v1","review":item.pk},evidence=reason,actor=request.user)
            return redirect("accounting:ledger_reconciliation")
        elif action=="save":
            payload=signing.loads(request.POST.get("token",""),salt=SALT,max_age=900)
            if payload["user"]!=request.user.pk or request.POST.get("confirm")!="yes":
                raise ValidationError("Explicit confirmation required.")
            s=payload["result"]
            a=eligible_import_accounts().select_for_update().filter(pk=s["account"],children__isnull=True).first()
            if not a: raise ValidationError("Account unavailable.")
            start,end=date.fromisoformat(s["start"]),date.fromisoformat(s["end"])
            fresh=calculation(a,start,end,Decimal(s["target"]),s["new_ids"],business_only=s["business_only"])
            if fresh!=s or Decimal(fresh["difference"])!=ZERO: raise ValidationError("Ledger changed; preview again.")
            StatementReview.objects.create(account_id=a.pk,start=start,end=end,snapshot=s,evidence=payload["evidence"],actor=request.user)
            return redirect("accounting:ledger_reconciliation")
    except (ValidationError,ValueError,TypeError,KeyError,signing.BadSignature) as exc:
        error="; ".join(exc.messages) if isinstance(exc,ValidationError) else "Invalid or expired reconciliation. Preview again."
    saved=[]
    reopened={s["review"]:s for s in StatementReview.objects.filter(snapshot__kind="ledger_reconciliation_reopen_v1").values("pk","evidence","actor__username","created_at","snapshot") for s in [{**s,"review":s["snapshot"]["review"]}]}
    for item in history().order_by("-end","-pk")[:50]:
        a=Account.objects.filter(pk=item.account_id).first()
        item.account_label=str(a) if a else "Unavailable account"
        item.current=bool(a and lines_at(a,item.end)==item.snapshot["ledger_lines"])
        item.reopened=reopened.get(item.pk)
        latest=prior_review(a) if a else None
        item.can_reopen=bool(latest and latest.pk==item.pk)
        saved.append(item)
    return render(request,"accounting/ledger_reconciliation.html",dict(form=form,rows=rows,result=result,token=token,error=error,history=saved))
