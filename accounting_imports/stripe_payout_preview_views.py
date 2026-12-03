"""Staff-only read-only payout discovery and component inspection."""
from datetime import datetime
from zoneinfo import ZoneInfo
from django import forms
from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django.shortcuts import render
from .stripe_sales_views import DateFilter
from .stripe_api_client import credentials, get, StripeReadError
from .stripe_payout_preview import preview_payout
from .stripe_sales_preview import money
from .models import StripePaymentImport, WooOrderImport, ImportRow, StripeAPIRehearsalMatch
from .stripe_api_rehearsal_match import confirm_match, undo_match, payout_snapshot, bank_snapshot
from .stripe_api_staging import REHEARSAL_START
from .stripe_bank_candidates import bank_candidates
from .stripe_retrieval_history import save_retrieval, saved_rows, latest_run

SALT = "stripe-rehearsal-match-v1"
LOCAL = ZoneInfo("America/Chicago")


class PayoutForm(forms.Form):
    payout_id = forms.RegexField(regex=r"^po_[A-Za-z0-9_]+$", max_length=180, label="Stripe payout ID")


def local_date(value):
    if type(value) is not int:
        raise StripeReadError("Invalid Stripe payout date.")
    return datetime.fromtimestamp(value, LOCAL).date()


@never_cache
@staff_member_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def payouts(request):
    dates = DateFilter()
    form = PayoutForm()
    rows, result, error, more = saved_rows("payout"), None, None, False
    try:
        credentials()
        enabled = True
    except StripeReadError:
        enabled = False
    if enabled and request.method == "POST":
        try:
            action = request.POST.get("action")
            if action == "recent":
                dates = DateFilter(request.POST)
                if not dates.is_valid():
                    raise StripeReadError("Check the date range.")
                page = get("/v1/payouts", limit=25, **dates.query())
                if not isinstance(page.get("data"), list) or type(page.get("has_more")) is not bool:
                    raise StripeReadError("Unexpected Stripe payout list.")
                more = page["has_more"]
                downloaded = []
                for p in page["data"]:
                    if p.get("livemode") is True and p.get("currency") == "usd":
                        downloaded.append(dict(id=p["id"], amount=money(p["amount"]), created=local_date(p["created"]),
                            arrival=local_date(p["arrival_date"]), status=p.get("status"), automatic=p.get("automatic"),
                            reconciliation=p.get("reconciliation_status")))
                run = save_retrieval("payout", downloaded, dates.cleaned_data, more, request.user)
                messages.success(request,f"Retrieved {run.retrieved_count} payouts; {run.new_count} new. Saved for review.")
                rows = saved_rows("payout", dates.cleaned_data.get("start"), dates.cleaned_data.get("end"))
            elif action == "confirm_match":
                payload = signing.loads(request.POST.get("evidence",""), salt=SALT, max_age=900)
                if payload["actor"] != request.user.pk:
                    raise ValidationError("Preview belongs to another user.")
                confirm_match(payload["payout"]["payout_id"],payload["bank"]["id"],
                    {"payout":payload["payout"],"bank":payload["bank"]},request.user,
                    confirmed=request.POST.get("confirm")=="yes")
                messages.success(request,"Rehearsal match recorded. No ledger entry created.")
                return redirect("accounting:stripe_payout_preview")
            elif action == "undo_match":
                undo_match(int(request.POST.get("match_id","")),request.user,request.POST.get("reason",""),
                    confirmed=request.POST.get("confirm")=="yes")
                messages.success(request,"Rehearsal match undone; history retained.")
                return redirect("accounting:stripe_payout_preview")
            elif action == "preview":
                form = PayoutForm(request.POST)
                if form.is_valid():
                    result = preview_payout(form.cleaned_data["payout_id"])
                    result["arrival"] = local_date(result["arrival_date"])
                    result["bank_candidates"] = bank_candidates(result)
                    result["history"] = StripeAPIRehearsalMatch.objects.filter(payout_id=result["id"]).select_related("bank_row","created_by","undone_by").order_by("-created_at")
                    result["match_enabled"] = getattr(settings,"STRIPE_API_REHEARSAL_MATCH_ENABLED",False)
                    from .stripe_api_reserve import reserve_enabled
                    if result["match_enabled"] and result["arrival"] >= REHEARSAL_START and (not result["has_other"] or getattr(settings,"STRIPE_API_ADJUSTMENTS_ENABLED",False)) and (not result["held_change"] or reserve_enabled()) and (any(i["charge"] for i in result["items"]) or (reserve_enabled() and result["held_change"]<0)):
                        for candidate in result["bank_candidates"]:
                            row = ImportRow.objects.filter(pk=candidate["id"]).first()
                            if row and row.transaction_date >= REHEARSAL_START:
                                candidate["token"] = signing.dumps({"actor":request.user.pk,"payout":payout_snapshot(result),"bank":bank_snapshot(row)},salt=SALT)

                    for item in result["items"]:
                        if not item["charge"]:
                            item["association"] = {"hold":"Minimum balance hold — retained funds, not expense", "release":"Minimum balance release — returned funds, not revenue"}.get(item["category"], "Adjustment — separate review required")
                            continue
                        payment = StripePaymentImport.objects.filter(charge_id=item["source"]).first()
                        orders = list(WooOrderImport.objects.filter(payment_reference=item["source"]).values_list("source_order_id",flat=True)[:3])
                        if payment and payment.source_details.get("payment_intent"):
                            orders = sorted(set(orders + list(WooOrderImport.objects.filter(payment_reference=payment.source_details["payment_intent"]).values_list("source_order_id",flat=True)[:3])))
                        item["orders"] = orders
                        item["staged"] = bool(payment)
                        if payment:
                            item["association"] = "Staged payment — review required"
                            if payment.gross != item["gross"] or payment.fee != item["fee"] or (payment.payout_id and payment.payout_id != result["id"]):
                                item["association"] = "Staged evidence conflict — review required"
                        elif orders:
                            item["association"] = "WooCommerce reference found"
                        else:
                            item["association"] = "Not staged; source not classified"
            else:
                raise StripeReadError("Unknown payout action.")
        except signing.BadSignature:
            error = "Preview expired or invalid. Retrieve the payout again."
        except ValidationError as exc:
            error = "; ".join(exc.messages)
        except StripeReadError as exc:
            error = str(exc)
            result = None
            rows = saved_rows("payout")
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            error = "Unexpected Stripe response; nothing imported."
            result = None
            rows = []
    return render(request,"accounting_imports/stripe_payout_preview.html",dict(
        dates=dates,form=form,rows=rows,result=result,error=error,more=more,enabled=enabled,last_run=latest_run("payout")))
