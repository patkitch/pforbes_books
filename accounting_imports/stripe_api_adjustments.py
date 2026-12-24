"""Read-only verification of refund and standalone fee evidence."""
from datetime import datetime
from zoneinfo import ZoneInfo
from django.core.exceptions import ValidationError
from .stripe_api_client import get, StripeReadError
from .stripe_sales_preview import money
from .stripe_payout_preview import preview_payout

def verify_adjustment(a):
    try:
        payout=preview_payout(a.payout_id)
        items=[i for i in payout["items"] if i["id"]==a.balance_id]
        if len(items)!=1:
            raise StripeReadError("Adjustment not found in payout.")
        item=items[0]
        if item["category"]!="adjustment" or (item["gross"],item["fee"],item["net"])!=(a.amount,a.fee,a.net):
            raise StripeReadError("Adjustment amounts disagree with payout.")
        balance=get("/v1/balance_transactions/"+a.balance_id)
        if balance.get("id")!=a.balance_id or balance.get("currency")!="usd" or balance.get("source")!=item["source"] or tuple(money(balance.get(k)) for k in ("amount","fee","net"))!=(a.amount,a.fee,a.net):
            raise StripeReadError("Balance transaction evidence disagrees.")
        if datetime.fromtimestamp(balance["created"],ZoneInfo("America/Chicago")).date()!=a.day:
            raise StripeReadError("Adjustment date disagrees.")
        if a.kind=="refund":
            refund=get("/v1/refunds/"+a.refund_id)
            if item["kind"] not in ("refund","payment_refund") or item["source"]!=a.refund_id or refund.get("id")!=a.refund_id or refund.get("livemode") is not True or refund.get("status")!="succeeded" or refund.get("currency")!="usd" or refund.get("charge")!=a.payment.charge_id or refund.get("balance_transaction")!=a.balance_id or money(refund.get("amount"))!=-a.amount:
                raise StripeReadError("Successful refund evidence disagrees.")
        elif a.kind!="fee" or item["kind"] not in ("stripe_fee","stripe_fx_fee") or a.amount!=0:
            raise StripeReadError("Unsupported standalone fee movement.")
        return item
    except (StripeReadError,KeyError,ValueError,TypeError,OverflowError,OSError) as exc:
        raise ValidationError("Stripe adjustment verification failed: "+str(exc) if isinstance(exc,StripeReadError) else "Invalid Stripe adjustment evidence.") from exc
