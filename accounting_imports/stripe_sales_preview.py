"""Read-only preview of one Stripe charge and its Checkout evidence."""
import re
from decimal import Decimal
from .stripe_api_client import get, StripeReadError


def money(value):
    if type(value) is not int:
        raise StripeReadError("Missing or invalid amount.")
    return Decimal(value) / Decimal(100)


def list_all(path, **params):
    rows = []
    cursor = None
    for _ in range(20):
        query = dict(params, limit=100)
        if cursor:
            query["starting_after"] = cursor
        page = get(path, **query)
        data = page.get("data")
        if not isinstance(data, list) or type(page.get("has_more")) is not bool:
            raise StripeReadError("Unexpected Stripe list response.")
        rows.extend(data)
        if not page["has_more"]:
            return rows
        if not data or not isinstance(data[-1].get("id"), str) or data[-1]["id"] == cursor:
            raise StripeReadError("Invalid Stripe pagination.")
        cursor = data[-1]["id"]
    raise StripeReadError("Stripe preview exceeded page limit.")


def preview_charge(charge_id):
    if not re.fullmatch(r"ch_[A-Za-z0-9_]+", charge_id):
        raise StripeReadError("Enter a Stripe charge ID.")
    charge = get("/v1/charges/" + charge_id, **{"expand[]": ["balance_transaction"]})
    if charge.get("id") != charge_id or charge.get("livemode") is not True:
        raise StripeReadError("Unexpected charge identity or environment.")
    if charge.get("currency") != "usd" or charge.get("status") != "succeeded" or charge.get("paid") is not True or charge.get("captured") is not True:
        raise StripeReadError("Only successful captured USD charges are supported.")
    balance = charge.get("balance_transaction")
    if not isinstance(balance, dict) or balance.get("currency") != "usd":
        raise StripeReadError("USD balance transaction is not available.")
    gross, fee, net = money(charge.get("amount_captured")), money(balance.get("fee")), money(balance.get("net"))
    if money(balance.get("amount")) != gross or gross - fee != net:
        raise StripeReadError("Charge and balance amounts disagree.")
    intent = charge.get("payment_intent")
    sessions = list_all("/v1/checkout/sessions", payment_intent=intent) if isinstance(intent, str) and intent.startswith("pi_") else []
    if len(sessions) > 1:
        raise StripeReadError("Multiple Checkout sessions require manual review.")
    session = sessions[0] if sessions else None
    items = []
    tax = None
    if session:
        if session.get("payment_intent") != intent or session.get("currency") != "usd" or session.get("payment_status") != "paid":
            raise StripeReadError("Checkout evidence does not match the charge.")
        if money(session.get("amount_total")) != gross:
            raise StripeReadError("Checkout total does not match the charge.")
        sid = session.get("id", "")
        if not re.fullmatch(r"cs_live_[A-Za-z0-9_]+", sid):
            raise StripeReadError("Unexpected Checkout session identity.")
        items = list_all("/v1/checkout/sessions/" + sid + "/line_items")
        details = session.get("total_details") or {}
        tax = money(details["amount_tax"]) if "amount_tax" in details else None
    method = (charge.get("payment_method_details") or {}).get("type", "unknown")
    return {"gross": gross, "fee": fee, "net": net, "refunded": money(charge.get("amount_refunded")),
            "tax": tax, "method": method, "checkout": bool(session), "items": items,
            "payment_link": bool(session and session.get("payment_link")),
            "charge_id": charge_id, "payment_intent": intent,
            "customer_name": ((session or {}).get("customer_details") or {}).get("name") or (charge.get("billing_details") or {}).get("name") or "",
            "customer_email": ((session or {}).get("customer_details") or {}).get("email") or (charge.get("billing_details") or {}).get("email") or "",
            "description": charge.get("description") or "",
            "created": charge.get("created"), "customer_reference": charge.get("customer") or "",
            "metadata": {k: (charge.get("metadata") or {}).get(k, "") for k in ("order_id", "site_url")},
            "statement_descriptor": charge.get("statement_descriptor") or charge.get("calculated_statement_descriptor") or ""}
