"""Exact API payment association and website revenue regression tests."""
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from accounting.models import Account, JournalEntry
from accounting_contacts.models import Receipt, Customer
from .models import StripePaymentImport, WooOrderImport
from .stripe_api_staging import stage_preview, eligible_direct_draft
from .posting import post_selected


class WooAPIPriceTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="woo-api",is_staff=True)
        self.clear=Account.objects.create(number="1030",name="Payments to Deposit",account_type="asset")
        self.rev=Account.objects.create(number="4014",name="Website Sales",account_type="income")
        self.fee=Account.objects.create(number="6047",name="Processor fees",account_type="expense")
        self.cfg={"stripe_clearing":self.clear.pk,"website_revenue":self.rev.pk,"processor_fee":self.fee.pk}
        self.data=dict(created=int(datetime(2026,12,2,12,tzinfo=timezone.utc).timestamp()),
            gross=Decimal("16.53"),fee=Decimal(".78"),refunded=Decimal("0"),
            charge_id="ch_wootest",payment_intent="pi_wootest",metadata={},checkout=False,
            payment_link=False,method="card",tax=None,items=[],customer_name="Buyer",
            customer_email="buyer@example.invalid",customer_reference="",description="Print")

    def order(self,ref="pi_wootest"):
        return WooOrderImport.objects.create(source_order_id=91,order_date=datetime(2026,12,2).date(),
            woo_status="completed",payment_reference=ref,payment_method="stripe",total=Decimal("16.53"),
            payload={"id":91,"date_created":"2026-12-02T12:00:00","date_paid":"2026-12-02T12:00:00",
                "currency":"USD","total":"16.53","payment_method":"stripe","billing":{"first_name":"Buyer","email":"buyer@example.invalid"},
                "line_items":[{"name":"Fine art print","quantity":1,"total":"16.53"}]})

    def stage(self):
        stage_preview(self.data,self.user)
        return StripePaymentImport.objects.get(charge_id=self.data["charge_id"])

    def post(self,o):
        with patch("accounting_imports.stripe_sales_preview.preview_charge",return_value=self.data):
            return post_selected(["woo:"+str(o.pk)],self.cfg,self.user)[0]

    def test_exact_intent_posts_website_revenue_once(self):
        o=self.order()
        p=self.stage()
        self.assertFalse(eligible_direct_draft(p))
        e=self.post(o)
        self.assertEqual(e.lines.get(account=self.rev).credit,Decimal("16.53"))
        self.assertEqual(e.lines.get(account=self.clear).debit,Decimal("15.75"))
        self.assertEqual(e.lines.get(account=self.fee).debit,Decimal(".78"))
        self.assertEqual(Receipt.objects.count(),1)
        with self.assertRaises(ValidationError):self.post(o)
        self.assertEqual(JournalEntry.objects.count(),1)

    def test_late_order_exact_charge(self):
        p=self.stage()
        o=self.order("ch_wootest")
        p.refresh_from_db()
        self.assertFalse(eligible_direct_draft(p))
        self.assertEqual(self.post(o).lines.get(account=self.rev).credit,Decimal("16.53"))

    def test_refund_blocks_website_posting(self):
        o=self.order()
        self.stage()
        self.data["refunded"]=Decimal("1")
        with self.assertRaises(ValidationError):self.post(o)
        self.assertFalse(JournalEntry.objects.exists())
        self.assertFalse(Receipt.objects.exists())

    def test_metadata_without_exact_reference_blocks(self):
        o=self.order("other_reference")
        self.data["metadata"]={"order_id":"91"}
        self.stage()
        with self.assertRaises(ValidationError):self.post(o)
        self.assertFalse(JournalEntry.objects.exists())

    def test_existing_direct_receipt_blocks_website_post(self):
        p=self.stage()
        Receipt.objects.create(title="Direct receipt",receipt_type="sale",date=datetime(2026,12,2).date(),
            amount=p.gross,source="stripe_direct",source_reference=p.charge_id,
            customer=Customer.objects.create(name="Buyer"))
        o=self.order()
        with self.assertRaises(ValidationError):self.post(o)
        self.assertEqual(Receipt.objects.count(),1)
        self.assertFalse(JournalEntry.objects.exists())
