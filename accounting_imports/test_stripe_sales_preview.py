from decimal import Decimal
from unittest.mock import patch
from django.test import SimpleTestCase
from .stripe_sales_preview import preview_charge, list_all
from .stripe_api_client import StripeReadError


class StripeSalesPreviewTests(SimpleTestCase):
    def charge(self):
        return dict(id="ch_example", livemode=True, currency="usd", status="succeeded",
                    paid=True, captured=True, amount_captured=1653, amount_refunded=0,
                    payment_intent="pi_example",
                    balance_transaction=dict(currency="usd", amount=1653, fee=78, net=1575))

    @patch("accounting_imports.stripe_sales_preview.get")
    def test_checkout(self, get):
        session = dict(id="cs_live_example", payment_intent="pi_example", currency="usd",
                       payment_status="paid", amount_total=1653, total_details={"amount_tax": 0},
                       payment_link="plink_example")
        get.side_effect = [self.charge(), {"data": [session], "has_more": False},
                           {"data": [{"id": "li_example", "description": "Custom print"}], "has_more": False}]
        r = preview_charge("ch_example")
        self.assertEqual(r["gross"], Decimal("16.53"))
        self.assertEqual(r["fee"], Decimal(".78"))
        self.assertEqual(r["net"], Decimal("15.75"))
        self.assertEqual(r["tax"], Decimal("0"))
        self.assertEqual(len(r["items"]), 1)

    @patch("accounting_imports.stripe_sales_preview.get")
    def test_no_checkout(self, get):
        get.side_effect = [self.charge(), {"data": [], "has_more": False}]
        r = preview_charge("ch_example")
        self.assertFalse(r["checkout"])
        self.assertIsNone(r["tax"])

    @patch("accounting_imports.stripe_sales_preview.get")
    def test_bad_balance(self, get):
        charge = self.charge()
        charge["balance_transaction"]["net"] = 1
        get.return_value = charge
        with self.assertRaises(StripeReadError):
            preview_charge("ch_example")

    @patch("accounting_imports.stripe_sales_preview.get")
    def test_pagination(self, get):
        get.side_effect = [{"data": [{"id": "a"}], "has_more": True},
                           {"data": [{"id": "b"}], "has_more": False}]
        self.assertEqual(len(list_all("/v1/charges")), 2)
        self.assertEqual(get.call_args.kwargs["starting_after"], "a")
