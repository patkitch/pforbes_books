"""Read-only evidence for automatic Stripe payouts. Never stage or post."""
import re
from decimal import Decimal
from .stripe_api_client import get, StripeReadError
from .stripe_sales_preview import list_all, money


def preview_payout(payout_id):
    if not re.fullmatch(r"po_[A-Za-z0-9_]+", payout_id):
        raise StripeReadError("Enter a Stripe payout ID.")
    p = get("/v1/payouts/" + payout_id)
    if p.get("id") != payout_id or p.get("livemode") is not True or p.get("currency") != "usd":
        raise StripeReadError("Unexpected payout identity, currency or environment.")
    if p.get("automatic") is not True or p.get("status") != "paid" or p.get("reconciliation_status") != "completed":
        raise StripeReadError("Only paid automatic payouts with completed reconciliation can be inspected.")
    amount = money(p.get("amount"))
    if amount <= 0:
        raise StripeReadError("Unsupported payout amount.")
    rows = list_all("/v1/balance_transactions", payout=payout_id)
    seen = set()
    sources = set()
    items = []
    for row in rows:
        tid = row.get("id")
        if not isinstance(tid, str) or not tid.startswith("txn_") or tid in seen or row.get("currency") != "usd":
            raise StripeReadError("Invalid or repeated balance transaction.")
        seen.add(tid)
        gross, fee, net = (money(row.get(k)) for k in ("amount","fee","net"))
        if gross - fee != net:
            raise StripeReadError("Balance transaction amounts disagree.")
        source = row.get("source") or ""
        kind = row.get("type") or ""
        if tid == p.get("balance_transaction"):
            if kind != "payout" or source != payout_id or gross != -amount or fee != 0:
                raise StripeReadError("Payout transfer entry disagrees.")
            continue
        charge = kind in ("charge","payment") and isinstance(source,str) and source.startswith("ch_") and gross > 0 and 0 <= fee < gross
        if charge and source in sources:
            raise StripeReadError("Repeated charge source.")
        if charge:
            sources.add(source)
        items.append(dict(id=tid,source=source,kind=kind,gross=gross,fee=fee,net=net,charge=charge))
    if not items:
        raise StripeReadError("No payout components returned.")
    total = sum((i["net"] for i in items),Decimal("0"))
    if total != amount:
        raise StripeReadError("Payout components do not balance to the payout amount.")
    return dict(id=payout_id,amount=amount,arrival_date=p.get("arrival_date"),items=items,
                gross=sum((i["gross"] for i in items),Decimal("0")),
                fee=sum((i["fee"] for i in items),Decimal("0")),
                charge_only=all(i["charge"] for i in items))
