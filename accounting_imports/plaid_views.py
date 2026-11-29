"""Staff-only Sandbox workflow, never creates accounting entries."""
import json
from datetime import date
from django.core import signing
from . import plaid_review
from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.http import JsonResponse
from django.shortcuts import render,redirect
from django.contrib import messages
from django.utils import timezone
from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError
from django.db.models import Max,Count
from django.core.paginator import Paginator
from accounting.import_preview import eligible_import_accounts
from .models import PlaidSandboxItem,PlaidSandboxTransaction,ImportRow
from . import plaid_client as api,plaid_service as service

def error_text(exc):
    return str(exc) if isinstance(exc,api.PlaidError) else "Sandbox request could not be completed. No ledger entries were created."

@never_cache
@staff_member_required(login_url="/admin/login/")
def dashboard(request):
    error=None
    result=None
    item=PlaidSandboxItem.objects.first()
    if request.method=="POST":
        try:
            if not api.configured():raise api.PlaidError("Sandbox is not configured.")
            if request.POST.get("confirm")!="yes":raise api.PlaidError("Confirm this Sandbox action.")
            action=request.POST.get("action")
            if action=="simulate":
                if item:raise api.PlaidError("Reuse the existing Sandbox connection.")
                token=api.call("/sandbox/public_token/create",institution_id="ins_109508",initial_products=["transactions"],options={"transactions":{"days_requested":90}})["public_token"]
                service.connect(token,request.user)
            elif action=="map":
                service.map_account(int(request.POST["account"]),int(request.POST["ledger"]) if request.POST.get("ledger") else None)
            elif action=="transition":
                plaid_review.configure(int(request.POST["account"]),date.fromisoformat(request.POST["start"]),request.user)
            elif action=="decision":
                plaid_review.decide(request.POST["token"],request.POST["decision"],request.POST.get("reason",""),request.user)
            elif action=="sync":
                result=service.sync()
            else:raise api.PlaidError("Unknown Sandbox action.")
        except (api.PlaidError,ValueError,KeyError,TypeError,ObjectDoesNotExist,IntegrityError,signing.BadSignature) as exc:error=error_text(exc)
        item=PlaidSandboxItem.objects.first()
    ledger=list(eligible_import_accounts().filter(children__isnull=True))
    dates=dict(ImportRow.objects.filter(batch__undone_at__isnull=True).values("account_id").annotate(last=Max("transaction_date")).values_list("account_id","last"))
    for a in ledger:a.last_csv=dates.get(a.pk)
    accounts=list(item.accounts.order_by("name")) if item else []
    query=PlaidSandboxTransaction.objects.filter(account__item=item) if item else PlaidSandboxTransaction.objects.none()
    totals=dict(total=query.count(),settled=query.filter(pending=False,removed=False).count(),pending=query.filter(pending=True,removed=False).count(),removed=query.filter(removed=True).count())
    selected=request.GET.get("account","")
    if selected.isdecimal() and len(selected)<=18:
        query=query.filter(account_id=int(selected))
    else:selected=""
    status=request.GET.get("status","")
    if status=="settled":query=query.filter(pending=False,removed=False)
    elif status=="pending":query=query.filter(pending=True,removed=False)
    elif status=="removed":query=query.filter(removed=True)
    else:status=""
    page=Paginator(query.select_related("account").order_by("-date","-pk"),50).get_page(request.GET.get("page"))
    rows=list(page.object_list)
    from .plaid_comparison import compare
    comparisons=compare(rows)
    reviews=[plaid_review.preview(t,request.user) for t in rows]
    return render(request,"accounting/plaid_sandbox.html",dict(item=item,accounts=accounts,ledger=ledger,rows=rows,comparisons=comparisons,reviews=reviews,selected=selected,status=status,page=page,totals=totals,ready=api.configured(),error=error,result=result))

@never_cache
@staff_member_required(login_url="/admin/login/")
@require_POST
def link_token(request):
    try:
        if PlaidSandboxItem.objects.exists():raise api.PlaidError("Reuse the existing Sandbox connection.")
        token=api.create_link(request.user.pk)
        request.session["plaid_sandbox_link_started"]={"user":request.user.pk,"expires":int(timezone.now().timestamp())+900}
        return JsonResponse({"link_token":token})
    except (api.PlaidError,KeyError,TypeError) as exc:return JsonResponse({"error":error_text(exc)},status=400)

@never_cache
@staff_member_required(login_url="/admin/login/")
@require_POST
def exchange(request):
    try:
        started=request.session.pop("plaid_sandbox_link_started",None)
        if not isinstance(started,dict) or started.get("user")!=request.user.pk or started.get("expires",0)<int(timezone.now().timestamp()):
            raise api.PlaidError("Start Sandbox Link again. The session is missing or expired.")
        if len(request.body)>4096:raise ValueError()
        token=json.loads(request.body)["public_token"]
        service.connect(token,request.user)
        return JsonResponse({"ok":True})
    except (api.PlaidError,KeyError,ValueError,TypeError,IntegrityError) as exc:return JsonResponse({"error":error_text(exc)},status=400)


@never_cache
@staff_member_required(login_url="/admin/login/")
@require_POST
def update_link(request):
    try:
        item=PlaidSandboxItem.objects.get(pk=1)
        token=api.create_update_link(request.user.pk,api.decrypt(item.encrypted_token))
        return JsonResponse({"link_token":token})
    except (api.PlaidError,KeyError,TypeError,ObjectDoesNotExist) as exc:
        return JsonResponse({"error":error_text(exc)},status=400)
