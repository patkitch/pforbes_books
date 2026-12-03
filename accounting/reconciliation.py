"""Statement completeness review, separate from business ledger balances."""
from decimal import Decimal
from datetime import timedelta
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.core import signing
from django.db import transaction
from django.shortcuts import render,redirect
from django.views.decorators.cache import never_cache
from accounting_profile.models import StatementReview
from accounting_imports.models import ImportRow,ImportBatch
from .import_preview import eligible_import_accounts
from .reporting import account_balances
from .period_controls import ledger_start

SALT="statement-review-v1"
ZERO=Decimal("0")
def statement_batches():
    return ImportBatch.objects.filter(undone_at__isnull=True,account_id__in=eligible_import_accounts().values("pk")).exclude(statement_summary={}).order_by("-created_at")

def imported_initial(batch):
    s=batch.statement_summary
    return dict(account=batch.account_id,opening=s["beginning"],closing=s["ending"],start=s.get("start"),end=s.get("end"),count=s.get("count"),evidence=f"Import #{batch.pk}: {batch.filename}")

def exact_source_matches(batch, result):
    expected={tuple(k) for k in batch.statement_summary["row_keys"]}
    actual={(row[3],row[4]) for row in result["rows"]}
    return expected==actual

class StatementForm(forms.Form):
    account=forms.ModelChoiceField(queryset=eligible_import_accounts())
    start=forms.DateField(widget=forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d"))
    end=forms.DateField(widget=forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d"))
    opening=forms.DecimalField(max_digits=14,decimal_places=2,label="Actual statement opening balance")
    closing=forms.DecimalField(max_digits=14,decimal_places=2,label="Actual statement closing balance")
    count=forms.IntegerField(min_value=0,label="Number of transactions on statement")
    evidence=forms.CharField(max_length=500,label="Statement reference / evidence")
    def clean(self):
        d=super().clean()
        if d.get("start") and d.get("end") and (d["start"]<ledger_start() or d["start"]>d["end"]):
            raise forms.ValidationError("Choose a valid statement period.")
        return d

def snapshot(account,start,end,opening,closing,count):
    rows=list(ImportRow.objects.filter(account_id=account.pk,transaction_date__range=(start,end),batch__undone_at__isnull=True).order_by("pk"))
    # Source amounts use positive credits and negative debits for bank and card CSV.
    # Credit card statement liability is positive owed, hence opposite movement.
    sign=1 if account.account_type=="asset" else -1
    movement=sum((r.amount for r in rows),ZERO)*sign
    pending=sum(r.status in ("pending","reviewed") for r in rows)
    posted=sum(r.status=="posted" for r in rows)
    excluded=sum(r.status=="excluded" for r in rows)
    before=account_balances(end=start-timedelta(days=1)).get(account.pk,ZERO)*sign
    after=account_balances(end=end).get(account.pk,ZERO)*sign
    from .models import JournalLine
    ledger_lines=list(JournalLine.objects.filter(account=account,entry__status="posted",entry__date__range=(start,end)).order_by("pk").values_list("pk","entry_id","debit","credit"))
    ledger_signature=[[pk,jid,str(d),str(c)] for pk,jid,d,c in ledger_lines]
    return dict(ledger_signature=ledger_signature,account=account.pk,start=start.isoformat(),end=end.isoformat(),opening=str(opening),closing=str(closing),movement=str(movement),difference=str(closing-opening-movement),expected_count=count,count=len(rows),pending=pending,posted=posted,excluded=excluded,ledger_opening=str(before),ledger_closing=str(after),rows=[[r.pk,r.status,str(r.amount),r.fingerprint,r.occurrence] for r in rows])

def complete(s):
    return Decimal(s["difference"])==0 and s["count"]==s["expected_count"] and s["pending"]==0 and s["posted"]+s["excluded"]==s["count"]

@never_cache
@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def reconcile(request):
    batches=[b for b in statement_batches() if all(k in b.statement_summary for k in ("beginning","ending"))]
    accounts={a.pk:str(a) for a in eligible_import_accounts()}
    for batch in batches:
        batch.account_label=accounts.get(batch.account_id,"Unknown account")
    selected=None
    raw=request.POST.get("batch","") if request.method=="POST" else request.GET.get("batch","")
    if raw.isascii() and raw.isdecimal() and len(raw)<=18:
        selected=next((b for b in batches if b.pk==int(raw)),None)
    initial=imported_initial(selected) if selected else {}
    bound=request.POST.copy() if request.method=="POST" and request.POST.get("action")=="preview" else None
    if bound is not None and selected:
        for key,value in initial.items():
            if value is not None and key!="evidence":bound[key]=value
        if not bound.get("evidence"):bound["evidence"]=initial["evidence"]
    form=StatementForm(bound,initial=initial)
    result=None;token="";error=None
    if request.method=="POST":
        if request.POST.get("action")=="preview" and form.is_valid():
            d=form.cleaned_data
            result=snapshot(**{k:v for k,v in d.items() if k!="evidence"})
            exact=not selected or "row_keys" not in selected.statement_summary or exact_source_matches(selected,result)
            if raw and not selected:error="Selected statement is unavailable."
            elif not exact:error="Imported statement transactions do not match the rows in this date range. Review overlapping or missing imports."
            elif complete(result):
                token=signing.dumps(dict(user=request.user.pk,snapshot=result,evidence=d["evidence"],batch=selected.pk if selected else None),salt=SALT,compress=True)
        elif request.POST.get("action")=="save":
            try:
                data=signing.loads(request.POST.get("token",""),salt=SALT,max_age=900)
                if data["user"]!=request.user.pk or request.POST.get("confirm")!="yes": raise ValueError("Explicit confirmation required.")
                s=data["snapshot"]
                from datetime import date
                a=eligible_import_accounts().select_for_update().filter(pk=s["account"]).first()
                if not a: raise ValueError("Account no longer eligible.")
                start,end=date.fromisoformat(s["start"]),date.fromisoformat(s["end"])
                list(ImportRow.objects.select_for_update().filter(account_id=a.pk,transaction_date__range=(start,end)).order_by("pk"))
                result=snapshot(a,start,end,Decimal(s["opening"]),Decimal(s["closing"]),s["expected_count"])
                if result!=s or not complete(result): raise ValueError("Statement or ledger changed. Preview again.")
                if data.get("batch"):
                    batch=statement_batches().filter(pk=data["batch"]).first()
                    if not batch or ("row_keys" in batch.statement_summary and not exact_source_matches(batch,result)):raise ValueError("Imported statement changed. Preview again.")
                if not StatementReview.objects.filter(account_id=a.pk,start=start,end=end,snapshot=result).exists():
                    StatementReview.objects.create(account_id=a.pk,start=start,end=end,snapshot=result,evidence=data["evidence"],actor=request.user)
                return redirect("accounting:statement_reconciliation")
            except (ValueError,signing.BadSignature) as exc: error=str(exc)
    history=[]
    from datetime import date
    for review in StatementReview.objects.exclude(snapshot__kind__in=["ledger_reconciliation_v1","ledger_reconciliation_reopen_v1"]).order_by("-pk")[:50]:
        a=eligible_import_accounts().filter(pk=review.account_id).first()
        s=review.snapshot
        review.account_label=str(a) if a else f"Account #{review.account_id}"
        review.current=bool(a and snapshot(a,review.start,review.end,Decimal(s["opening"]),Decimal(s["closing"]),s["expected_count"])==s)
        history.append(review)
    return render(request,"accounting/statement_reconciliation.html",dict(form=form,result=result,token=token,error=error,history=history,batches=batches,selected=selected))
