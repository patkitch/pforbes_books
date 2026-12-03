"""Explicit API staging only; no receipt or ledger creation."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from django.db import transaction
from django.db.models import Q
from .models import StripePaymentImport, WooOrderImport
from .stripe_api_client import StripeReadError

REHEARSAL_START = datetime(2026, 12, 1).date()


def fields_for(result):
    created = datetime.fromtimestamp(result["created"], tz=timezone.utc)
    if created.astimezone(ZoneInfo("America/Chicago")).date() < REHEARSAL_START:
        raise StripeReadError("Before December rehearsal start; preview only.")
    if result["gross"] <= 0 or result["refunded"] != 0:
        raise StripeReadError("Zero or refunded charges require separate review.")
    refs = Q(payment_reference=result["charge_id"])
    if result.get("payment_intent"):
        refs |= Q(payment_reference=result["payment_intent"])
    matches = list(WooOrderImport.objects.filter(refs)[:2])
    if len(matches) > 1:
        raise StripeReadError("Multiple WooCommerce matches; review required.")
    metadata = result.get("metadata") or {}
    order = str(metadata.get("order_id") or "")
    if order and (not order.isdecimal() or len(order)>18 or int(order)==0):
        raise StripeReadError("Invalid order metadata; review required.")
    if matches and order and matches[0].source_order_id != int(order):
        raise StripeReadError("WooCommerce reference and metadata disagree.")
    order_number = matches[0].source_order_id if matches else int(order) if order else None
    # All API imports stay blocked from receipt/reconciliation workflows until
    # source classification, payout evidence and review enforcement are released.
    source = {"source_format":"stripe_api", "api_preview_only":True,
              "payment_intent":result.get("payment_intent") or "",
              "site_url":str(metadata.get("site_url") or "")[:500],
              "statement_descriptor":str(result.get("statement_descriptor") or "")[:200],
              "checkout":result["checkout"], "payment_link":result["payment_link"],
              "method":result["method"],
              "tax":str(result["tax"]) if result["tax"] is not None else None,
              "items":[{k:i.get(k) for k in ("id","description","quantity","amount_subtotal","amount_tax","amount_total")} for i in result["items"]]}
    return dict(charge_id=result["charge_id"], created_utc=created, gross=result["gross"],
                fee=result["fee"], refunded=result["refunded"], currency="usd",
                payment_status="paid", captured=True, payout_id="", woo_order_number=order_number,
                customer_name=result["customer_name"][:200], customer_email=result["customer_email"][:254],
                customer_reference=result["customer_reference"][:180],
                description=result["description"][:500], source_details=source)


@transaction.atomic
def stage_preview(result, actor):
    fields = fields_for(result)
    record, created = StripePaymentImport.objects.get_or_create(
        charge_id=fields["charge_id"], defaults={**fields, "imported_by":actor})
    if not created and any(getattr(record,k)!=v for k,v in fields.items()):
        raise StripeReadError("Existing charge differs from API evidence. No changes made.")
    return created


def eligible_direct_draft(payment):
    """Recheck local source evidence at every draft or receipt action."""
    import re
    if not (payment.source_details.get("api_preview_only") and
            payment.source_details.get("source_format") == "stripe_api" and
            payment.created_utc.astimezone(ZoneInfo("America/Chicago")).date() >= REHEARSAL_START and
            payment.currency == "usd" and payment.payment_status == "paid" and
            payment.captured and payment.gross > 0 and not payment.refunded and
            not payment.woo_order_number and not payment.source_details.get("site_url")):
        return False
    refs = Q(payment_reference=payment.charge_id)
    if payment.source_details.get("payment_intent"):
        refs |= Q(payment_reference=payment.source_details["payment_intent"])
    return not WooOrderImport.objects.filter(refs).exists() and not re.search(
        r"\border\s*#?\s*\d+|\bO\s*#\d+", payment.description + " " +
        payment.source_details.get("statement_descriptor", ""), re.I)


def verify_current_payment(payment):
    """Re-fetch source evidence before approval; fail closed on any change."""
    from .stripe_sales_preview import preview_charge
    try:
        result=preview_charge(payment.charge_id)
        fields=fields_for(result)
    except (KeyError,TypeError,ValueError,OverflowError,OSError) as exc:
        raise StripeReadError("Invalid current Stripe evidence.") from exc
    if any(getattr(payment,k)!=v for k,v in fields.items() if k!="payout_id"):
        raise StripeReadError("Stripe source changed; review the payment before approval.")
    if not eligible_direct_draft(payment):
        raise StripeReadError("Payment is not an eligible direct sale.")
    return result


def approved_direct_sale(payment):
    """Separate posting eligibility from legacy CSV matching classification."""
    from django.conf import settings
    return bool(getattr(settings,"STRIPE_API_SALE_POSTING_ENABLED",False)
        and eligible_direct_draft(payment)
        and payment.review_data.get("state")=="api_draft"
        and payment.review_data.get("receipt_id"))
