"""Restricted live Stripe reads only. No ledger or database writes."""
import json
import os
import re
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError


class StripeReadError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def credentials():
    if os.environ.get("STRIPE_IMPORT_ENABLED") != "yes":
        raise StripeReadError("Stripe retrieval is disabled.")
    key = os.environ.get("STRIPE_RESTRICTED_API_KEY", "").strip()
    if not key.startswith("rk_live_") or not re.fullmatch(r"[A-Za-z0-9_]+", key):
        raise StripeReadError("A restricted live Stripe key is required.")
    return key


def get(path, **params):
    allowed = r"/v1/(charges|payment_intents|customers|products|balance_transactions|payouts|refunds|checkout/sessions)(/[A-Za-z0-9_]+)?"
    if not (re.fullmatch(allowed, path) or re.fullmatch(r"/v1/checkout/sessions/cs_[A-Za-z0-9_]+/line_items", path)):
        raise StripeReadError("Unsupported Stripe endpoint.")
    req = Request("https://api.stripe.com" + path + ("?" + urlencode(params, doseq=True) if params else ""),
                  headers={"Authorization": "Bearer " + credentials()}, method="GET")
    try:
        with build_opener(NoRedirect()).open(req, timeout=25) as response:
            raw = response.read(8000001)
            if len(raw) > 8000000:
                raise StripeReadError("Stripe response too large.")
            data = json.loads(raw)
    except HTTPError as exc:
        raise StripeReadError("Stripe HTTP " + str(exc.code) + ". Check permissions and configuration.") from None
    except (URLError, OSError, ValueError):
        raise StripeReadError("Stripe request failed.") from None
    if not isinstance(data, dict):
        raise StripeReadError("Unexpected Stripe response.")
    return data
