"""Explicit API staging only; no receipt or ledger creation."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from django.db import transaction
from django.db.models import Q
from .models import StripePaymentImport, WooOrderImport
from .stripe_api_client import StripeReadError

REHEARSAL_START = datetime(2026, 12, 1).date()


def import_start():
    from accounting.period_controls import ledger_start
    return max(REHEARSAL_START,ledger_start())


def fields_for(result):
    created = datetime.fromtimestamp(result["created"], tz=timezone.utc)
    if created.astimezone(ZoneInfo("America/Chicago")).date() < import_start():
        raise StripeReadError("Before accounting import start; preview only.")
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
            payment.created_utc.astimezone(ZoneInfo("America/Chicago")).date() >= import_start() and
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


def associated_payments(order):
    """Include exact charge/intent references even when order arrived after Stripe."""
    refs=Q(woo_order_number=order.source_order_id)
    if order.payment_reference:
        refs |= Q(charge_id=order.payment_reference)|Q(source_details__payment_intent=order.payment_reference)
    return StripePaymentImport.objects.filter(refs)


def verified_woo_fee(order,payment):
    """A Stripe payment supplies fee evidence, never another website sale."""
    from .woo_payouts import eligible_order, processor_for
    from .posting import existing
    from accounting_contacts.models import Receipt
    if not eligible_order(order) or processor_for(order)!="Stripe":
        raise StripeReadError("WooCommerce order is not an eligible Stripe sale.")
    if payment.source_details.get("source_format")!="stripe_api" or not payment.source_details.get("api_preview_only"):
        raise StripeReadError("Expected API payment evidence.")
    refs={payment.charge_id,payment.source_details.get("payment_intent") or ""}
    refs.discard("")
    if not order.payment_reference or order.payment_reference not in refs:
        raise StripeReadError("Exact WooCommerce charge or payment intent reference required.")
    if payment.woo_order_number and payment.woo_order_number!=order.source_order_id:
        raise StripeReadError("Stripe order metadata conflicts with WooCommerce.")
    if payment.gross!=order.total or payment.refunded or not payment.captured or payment.payment_status.casefold()!="paid" or payment.currency.lower()!="usd":
        raise StripeReadError("Stripe payment and WooCommerce order disagree.")
    if WooOrderImport.objects.filter(payment_reference__in=refs).exclude(pk=order.pk).exists() or associated_payments(order).exclude(pk=payment.pk).exists():
        raise StripeReadError("Ambiguous WooCommerce payment association.")
    if payment.review_data.get("state")=="excluded" or existing("stripe:"+str(payment.pk)) or Receipt.objects.filter(source="stripe_direct",source_reference=payment.charge_id).exists():
        raise StripeReadError("Payment already excluded or used as a direct sale; resolve the conflict.")
    from .stripe_sales_preview import preview_charge
    try:
        current=fields_for(preview_charge(payment.charge_id))
    except (KeyError,TypeError,ValueError,OverflowError,OSError) as exc:
        raise StripeReadError("Invalid current Stripe evidence.") from exc
    # A late exact Woo order may populate the order number, but no other evidence may change.
    if current.get("woo_order_number")!=order.source_order_id or any(getattr(payment,k)!=v for k,v in current.items() if k not in ("payout_id","woo_order_number")):
        raise StripeReadError("Current Stripe evidence differs from the saved payment.")
    return payment.fee
