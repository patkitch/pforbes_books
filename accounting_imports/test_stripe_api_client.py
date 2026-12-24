import os
from unittest.mock import patch
from django.test import SimpleTestCase
from .stripe_api_client import credentials, get, StripeReadError


class StripeReadClientTests(SimpleTestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_disabled(self):
        with self.assertRaises(StripeReadError):
            credentials()

    @patch.dict(os.environ, {"STRIPE_IMPORT_ENABLED": "yes", "STRIPE_RESTRICTED_API_KEY": "sk_live_fake"}, clear=True)
    def test_unrestricted_key_rejected(self):
        with self.assertRaises(StripeReadError):
            credentials()

    @patch.dict(os.environ, {"STRIPE_IMPORT_ENABLED": "yes", "STRIPE_RESTRICTED_API_KEY": "rk_live_fake"}, clear=True)
    def test_read_only_request(self):
        with patch("accounting_imports.stripe_api_client.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"data":[]}'
            self.assertEqual(get("/v1/charges", limit=1), {"data": []})
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(req.get_method(), "GET")
            self.assertEqual(req.full_url, "https://api.stripe.com/v1/charges?limit=1")
            self.assertEqual(req.get_header("Authorization"), "Bearer rk_live_fake")

    def test_arbitrary_path_rejected(self):
        with self.assertRaises(StripeReadError):
            get("/v1/transfers")
        with self.assertRaises(StripeReadError):
            get("https://example.com")

    @patch.dict(os.environ, {"STRIPE_IMPORT_ENABLED": "yes", "STRIPE_RESTRICTED_API_KEY": "rk_live_fake"}, clear=True)
    def test_expansion_query(self):
        with patch("accounting_imports.stripe_api_client.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{}'
            get("/v1/charges/ch_example", **{"expand[]": ["balance_transaction"]})
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, "https://api.stripe.com/v1/charges/ch_example?expand%5B%5D=balance_transaction")
