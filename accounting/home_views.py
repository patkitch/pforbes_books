"""Read-only accounting home and report directory for the local test ledger."""
from datetime import date
from decimal import Decimal

from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Max
from django.shortcuts import render
from django.utils import timezone

from .models import Account, JournalEntry
from .reporting import account_balances, profit_and_loss
from .period_controls import LEDGER_START


@staff_member_required(login_url="/admin/login/")
def dashboard(request):
    from .date_ranges import DashboardDates,working_year
    from .import_preview import eligible_import_accounts
    from accounting_imports.models import ImportRow
    from .models import JournalEntry
    defaults={"year":working_year(),"preset":"ytd"}
    form=DashboardDates(request.GET if request.GET else defaults)
    if not form.is_valid():
        return render(request,"accounting/dashboard.html",{"date_form":form})
    start,end=form.cleaned_data["start"],form.cleaned_data["end"]
    form=DashboardDates({**form.cleaned_data,"start":start.isoformat(),"end":end.isoformat()})
    report=profit_and_loss(start,end)
    totals=report["totals"]
    raw=account_balances(end=end)
    financial=list(eligible_import_accounts())
    cash=list(Account.objects.filter(number="1001",account_type="asset",is_active=True).exclude(pk__in=[a.pk for a in financial]))
    balances=[{"account":a,"amount":raw.get(a.pk,Decimal("0.00"))*(1 if a.account_type=="asset" else -1)} for a in cash+financial]
    bank_total=sum((b["amount"] for b in balances if b["account"].account_type=="asset"),Decimal("0.00"))
    recent=JournalEntry.objects.filter(status="posted",date__range=(start,end)).order_by("-date","-pk")[:6]
    return render(request,"accounting/dashboard.html",{
        "date_form":form,"as_of":end,"period_start":start,"bank_total":bank_total,
        "income_total":totals["income"]+totals["other_income"],
        "expense_total":totals["expense"]+totals["cogs"]+totals["other_expense"],
        "net_profit":report["net_profit"],"recent":recent,"financial_balances":balances,
        "test_dates_ahead":end>timezone.localdate(),
        "pending_count":ImportRow.objects.filter(status__in=(ImportRow.PENDING,ImportRow.REVIEWED),transaction_date__range=(start,end)).count(),
        "period_label":dict(form.fields["preset"].choices)[form.data["preset"]],
    })


@staff_member_required(login_url="/admin/login/")
def reports_index(request):
    return render(request, "accounting/reports_index.html")


@staff_member_required(login_url="/admin/login/")
def manual_transactions(request):
    return render(request,"accounting/manual_transactions.html")

@staff_member_required(login_url="/admin/login/")
def connections(request):
    from accounting.import_preview import ImportPreviewForm
    from accounting_imports import bank_preview
    from django.core import signing
    from django.core.exceptions import ValidationError
    from accounting_imports.stripe_imports import UploadForm,stripe_upload
    from accounting_imports.woo_views import WooFetchForm,woo_upload
    from accounting_imports.woo_client import configured
    from django.http import HttpResponseBadRequest
    bank_form=ImportPreviewForm()
    stripe_form=UploadForm()
    woo_form=WooFetchForm()
    result=None
    error=None
    source=""
    preview=None
    if request.method=="POST":
        source=request.POST.get("source","")
        if source=="bank":
            if request.POST.get("action")=="confirm":
                try: result=bank_preview.confirm(request)
                except (ValidationError,ValueError,signing.BadSignature) as exc: error="Import not completed: "+str(exc)
            else:
                bank_form=ImportPreviewForm(request.POST,request.FILES)
                if bank_form.is_valid():
                    try: preview=bank_preview.preview(request,bank_form)
                    except ValueError as exc: bank_form.add_error("file",str(exc))
        elif source=="stripe":
            stripe_form,result=stripe_upload(request)
        elif source=="woocommerce":
            _,result,woo_form,error=woo_upload(request)
        else:
            return HttpResponseBadRequest("Choose an import source.")
    return render(request,"accounting/connections.html",dict(bank_form=bank_form,stripe_form=stripe_form,woo_form=woo_form,connection_ready=configured(),result=result,error=error,source=source,preview=preview))
