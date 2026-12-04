"""Staff-only real-bank review. Local HTTP cannot initiate live authorization."""
from datetime import date
import json
from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.http import JsonResponse
from django.shortcuts import render,redirect
from django.urls import reverse
from django.utils import timezone
from django.core import signing
from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError
from django.core.paginator import Paginator
from django.db.models import Max, F, Q
from accounting.import_preview import eligible_import_accounts
from .models import PlaidProductionItem,PlaidProductionTransaction,ImportRow
from . import plaid_production_client as api,plaid_production_service as service,plaid_production_review as review
from .plaid_client import PlaidError

def ready(request):
    if not request.is_secure() or not api.configured():return False
    return request.build_absolute_uri(reverse("accounting:plaid_production_oauth"))==api.credentials()[3]

def error_text(exc):
    return str(exc) if isinstance(exc,PlaidError) else "Request not completed. Refresh the page and review the existing connection before retrying."

def session_state(request):
    state=request.session.get("plaid_production_link")
    if not isinstance(state,dict) or state.get("user")!=request.user.pk or state.get("expires",0)<int(timezone.now().timestamp()):
        raise PlaidError("Authorization session expired. Check the existing connection before restarting.")
    return state

@never_cache
@staff_member_required(login_url="/admin/login/")
def dashboard(request):
    enabled=ready(request)
    item=PlaidProductionItem.objects.first()
    error=None
    result=None
    if request.method=="POST":
        try:
            if not enabled:raise PlaidError("Production is disabled on this host.")
            if request.POST.get("confirm")!="yes":raise PlaidError("Confirm this action.")
            action=request.POST.get("action")
            if action=="accounts":result={"message":f"{service.refresh_accounts()} accounts retrieved."}
            elif action=="sync":
                service.refresh_accounts()
                result=service.sync()
            elif action=="map":service.map_account(int(request.POST["account"]),int(request.POST["ledger"]),date.fromisoformat(request.POST["start"]),request.POST["mask"])
            elif action=="accept_selected":
                accepted=review.accept_selected(request.POST.getlist("tokens"),request.user)
                result={"message":f"{len(accepted)} transactions sent to To Review. Nothing posted."}
            elif action=="review":
                review.decide(request.POST["token"],request.POST["decision"],request.POST.get("reason",""),request.user,int(request.POST["match"]) if request.POST.get("match") else None)
            else:raise PlaidError("Unknown action.")
        except (PlaidError,ValueError,KeyError,TypeError,ObjectDoesNotExist,IntegrityError,signing.BadSignature) as exc:error=error_text(exc)
        item=PlaidProductionItem.objects.first()
    ledger=list(eligible_import_accounts().filter(children__isnull=True))
    dates=dict(ImportRow.objects.filter(batch__undone_at__isnull=True).exclude(source_details__source_format="plaid_production").values("account_id").annotate(last=Max("transaction_date")).values_list("account_id","last"))
    for a in ledger:a.last_csv=dates.get(a.pk)
    accounts=list(item.accounts.order_by("name")) if item else []
    query=PlaidProductionTransaction.objects.filter(account__item=item) if item else PlaidProductionTransaction.objects.none()
    total=query.count()
    selected=request.GET.get("account","")
    if selected.isdecimal() and len(selected)<=18:query=query.filter(account_id=int(selected))
    else:selected=""
    scope=request.GET.get("scope","all")
    if scope=="current":query=query.filter(account__start_date__isnull=False,date__gte=F("account__start_date"))
    elif scope=="historical":query=query.filter(Q(account__start_date__isnull=True)|Q(date__lt=F("account__start_date")))
    elif scope=="unreviewed":query=query.filter(decision__isnull=True,account__start_date__isnull=False,date__gte=F("account__start_date"),pending=False,removed=False)
    elif scope=="accepted":query=query.filter(decision__action__in=("accept","duplicate"))
    else:scope="all"
    page=Paginator(query.select_related("account").order_by("-date","-pk"),50).get_page(request.GET.get("page"))
    rows=[dict(source=t,**review.preview(t,request.user)) for t in page.object_list]
    if not enabled:
        for row in rows:row["token"]=""
    ready_count=sum(bool(row["token"]) and row["state"]=="Ready for review" for row in rows)
    return render(request,"accounting/plaid_production.html",dict(enabled=enabled,item=item,scope=scope,ready_count=ready_count,ledger=ledger,accounts=accounts,rows=rows,page=page,selected=selected,total=total,error=error,result=result))

@never_cache
@staff_member_required(login_url="/admin/login/")
@require_POST
def link(request):
    try:
        if not ready(request):raise PlaidError("Production is disabled on this host.")
        item=PlaidProductionItem.objects.first()
        mode=request.POST.get("mode")
        if request.POST.get("confirm")!="yes":raise PlaidError("Confirm the bank authorization.")
        if mode not in ("new","update") or bool(item)!=(mode=="update"):raise PlaidError("Check the existing Item; do not create a replacement.")
        token=api.create_link(request.user.pk,api.decrypt(item.encrypted_token) if item else None)
        request.session["plaid_production_link"]={"user":request.user.pk,"expires":int(timezone.now().timestamp())+1800,"token":token,"mode":mode}
        return JsonResponse({"link_token":token,"mode":mode})
    except (PlaidError,KeyError,TypeError) as exc:return JsonResponse({"error":error_text(exc)},status=400)

@never_cache
@staff_member_required(login_url="/admin/login/")
def oauth(request):
    try:
        if not ready(request):raise PlaidError("Production is disabled on this host.")
        state=session_state(request)
        if not request.GET.get("oauth_state_id"):raise PlaidError("Missing OAuth state.")
        return render(request,"accounting/plaid_production_oauth.html",dict(link_token=state["token"],mode=state["mode"]))
    except PlaidError as exc:return render(request,"accounting/plaid_production_oauth.html",dict(error=error_text(exc)),status=400)

@never_cache
@staff_member_required(login_url="/admin/login/")
@require_POST
def finish(request):
    try:
        if not ready(request):raise PlaidError("Production is disabled on this host.")
        state=session_state(request)
        if len(request.body)>4096:raise ValueError()
        data=json.loads(request.body)
        if state["mode"]=="new":
            service.connect(data["public_token"],request.user)
        elif not PlaidProductionItem.objects.exists():raise PlaidError("Existing Item missing.")
        request.session.pop("plaid_production_link",None)
        return JsonResponse({"ok":True})
    except (PlaidError,ValueError,KeyError,TypeError,IntegrityError) as exc:return JsonResponse({"error":error_text(exc)},status=400)
