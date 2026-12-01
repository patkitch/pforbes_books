"""Staff-only Stripe sales preview and explicit locked staging; no ledger writes."""
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django.shortcuts import render
from django.db.models import Q
from .stripe_sales_preview import preview_charge
from .stripe_api_client import StripeReadError, get, credentials
from .models import WooOrderImport, StripePaymentImport
from .stripe_api_staging import stage_preview, fields_for


class PreviewForm(forms.Form):
    charge_id = forms.RegexField(regex=r"^ch_[A-Za-z0-9_]+$", max_length=180, label="Stripe charge ID")


@never_cache
@staff_member_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def sales_preview(request):
    form = PreviewForm()
    sales = []
    result = None
    error = None
    more = False
    notice = None
    try:
        credentials()
        enabled = True
    except StripeReadError:
        enabled = False
    if request.method == "POST" and enabled:
        try:
            if request.POST.get("action") == "recent":
                page = get("/v1/charges", limit=25)
                if not isinstance(page.get("data"), list):
                    raise StripeReadError("Unexpected Stripe list response.")
                more = bool(page.get("has_more"))
                for c in page["data"]:
                    if c.get("livemode") is True and c.get("currency") == "usd" and c.get("status") == "succeeded" and c.get("paid") is True and c.get("captured") is True:
                        from .stripe_sales_preview import money
                        sales.append({"id": c["id"], "amount": money(c.get("amount_captured")), "description": c.get("description") or "", "name": (c.get("billing_details") or {}).get("name") or ""})
            elif request.POST.get("action") in ("preview", "stage"):
                form = PreviewForm(request.POST)
                if form.is_valid():
                    result = preview_charge(form.cleaned_data["charge_id"])
                    refs = Q(payment_reference=result["charge_id"])
                    if result.get("payment_intent"):
                        refs |= Q(payment_reference=result["payment_intent"])
                    result["woo_refs"] = list(WooOrderImport.objects.filter(refs).values_list("source_order_id", flat=True)[:20])
                    result["already_staged"] = StripePaymentImport.objects.filter(charge_id=result["charge_id"]).exists()
                    try:
                        fields_for(result)
                        result["can_stage"] = True
                    except StripeReadError as exc:
                        result["stage_reason"] = str(exc)
                    if request.POST.get("action") == "stage":
                        if request.POST.get("confirm") != "yes":
                            raise StripeReadError("Confirm staging first.")
                        created = stage_preview(result, request.user)
                        notice = "Payment staged; review locked." if created else "Already staged; no duplicate created."
                        result["already_staged"] = True
            else:
                raise StripeReadError("Unknown preview action.")
        except StripeReadError as exc:
            error = str(exc)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            error = "Unexpected Stripe response; nothing imported."
    return render(request, "accounting_imports/stripe_sales_preview.html", {"form": form, "sales": sales, "result": result, "error": error, "enabled": enabled, "more": more, "notice": notice})
