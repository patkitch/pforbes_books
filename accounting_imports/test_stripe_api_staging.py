"""Mocked staging tests; no network or database writes."""
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from .stripe_api_staging import fields_for, stage_preview
from .stripe_api_client import StripeReadError
from .stripe_sales_views import DateFilter


class StripeStagingTests(SimpleTestCase):
    def sale(self):
        return dict(created=int(datetime(2026,12,1,6,tzinfo=timezone.utc).timestamp()),
                    gross=Decimal("16.53"), fee=Decimal(".78"), refunded=Decimal("0"),
                    charge_id="ch_example", payment_intent="pi_example", metadata={},
                    checkout=True, payment_link=True, method="link", tax=Decimal("0"),
                    items=[], customer_name="Example", customer_email="", customer_reference="", description="Print")

    def test_before_start_central_time(self):
        data=self.sale()
        data["created"]-=1
        with self.assertRaises(StripeReadError):
            fields_for(data)

    @patch("accounting_imports.stripe_api_staging.WooOrderImport.objects.filter")
    def test_fields_locked(self, lookup):
        lookup.return_value=[]
        fields=fields_for(self.sale())
        self.assertTrue(fields["source_details"]["api_preview_only"])
        self.assertEqual(fields["payout_id"], "")

    @patch("accounting_imports.stripe_api_staging.WooOrderImport.objects.filter")
    def test_woo_conflict(self, lookup):
        lookup.return_value=[SimpleNamespace(source_order_id=10)]
        data=self.sale()
        data["metadata"]={"order_id":"11"}
        with self.assertRaises(StripeReadError):
            fields_for(data)

    def test_refund_blocked(self):
        data=self.sale()
        data["refunded"]=Decimal("1")
        with self.assertRaises(StripeReadError):
            fields_for(data)

    def test_date_filter(self):
        form=DateFilter({"start":"2026-12-01","end":"2026-12-01"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.query()["created[lt]"]-form.query()["created[gte]"],86400)

    def test_reverse_dates(self):
        form=DateFilter({"start":"2026-12-02","end":"2026-12-01"})
        self.assertFalse(form.is_valid())
