"""Approved direct API sales: isolated accounting integration tests."""
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse
from accounting.models import Account, JournalEntry
from accounting_contacts.models import Receipt, Customer
from .models import StripePaymentImport, WooOrderImport
from .stripe_api_staging import stage_preview
from .posting import post_selected
from .posting_views import candidates


@override_settings(STRIPE_API_RECEIPT_APPROVAL_ENABLED=True, STRIPE_API_SALE_POSTING_ENABLED=True,
    STRIPE_API_LIVE_APPROVAL_VERIFY=True, ACCOUNTING_HOSTED_READ_ONLY=False)
class APISalePostingTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="api-sales",is_staff=True)
        self.client.force_login(self.user)
        self.clear=Account.objects.create(number="1030",name="Payments to Deposit",account_type="asset")
        self.rev=Account.objects.create(number="4012",name="Print Sales",account_type="income")
        self.fee=Account.objects.create(number="6047",name="Processing fees",account_type="expense")
        self.cfg={"stripe_clearing":self.clear.pk,"processor_fee":self.fee.pk}
        self.data=dict(created=int(datetime(2026,12,2,12,tzinfo=timezone.utc).timestamp()),
            gross=Decimal("16.53"),fee=Decimal(".78"),refunded=Decimal("0"),
            charge_id="ch_testdirect",payment_intent="pi_testdirect",metadata={},
            checkout=True,payment_link=True,method="link",tax=Decimal("0"),
            items=[dict(id="li_test",description="Print",quantity=1,amount_subtotal=1653,amount_tax=0,amount_total=1653)],
            customer_name="Buyer",customer_email="buyer@example.invalid",customer_reference="",description="Print")

    def approve(self,anonymous=False):
        if anonymous:self.data.update(customer_name="",customer_email="",method="card_present")
        stage_preview(self.data,self.user)
        p=StripePaymentImport.objects.get()
        url=reverse("accounting:stripe_review",args=[p.pk])
        fields=dict(action="save",customer_name=self.data["customer_name"],customer_email=self.data["customer_email"],
            artwork="Print",item_type="print",size="7 x 9",finish="print_only",
            sales_channel="in_person" if anonymous else "phone",quantity="1",unit_price="16.53",
            shipping="0",tax="0",revenue=self.rev.pk,confirm="on")
        self.assertEqual(self.client.post(url,fields).status_code,302)
        with patch("accounting_imports.stripe_sales_preview.preview_charge",return_value=self.data):
            self.assertEqual(self.client.post(url,{"action":"receipt","confirm":"yes"}).status_code,302)
        p.refresh_from_db()
        return p

    def post(self,p):
        with patch("accounting_imports.stripe_sales_preview.preview_charge",return_value=self.data):
            return post_selected(["stripe:"+str(p.pk)],self.cfg,self.user)[0]

    def test_approved_sale_posts_once(self):
        p=self.approve()
        self.assertIn("stripe:"+str(p.pk),[x[0] for x in candidates()])
        e=self.post(p)
        self.assertEqual(e.lines.get(account=self.clear).debit,Decimal("15.75"))
        self.assertEqual(e.lines.get(account=self.fee).debit,Decimal(".78"))
        self.assertEqual(e.lines.get(account=self.rev).credit,Decimal("16.53"))
        self.assertEqual(Receipt.objects.get().journal_entry_id,e.pk)
        with self.assertRaises(ValidationError):self.post(p)
        self.assertEqual(JournalEntry.objects.count(),1)

    def test_anonymous_sale(self):
        p=self.approve(anonymous=True)
        e=self.post(p)
        self.assertEqual(e.lines.get(account=self.rev).credit,Decimal("16.53"))
        self.assertFalse(Customer.objects.exists())

    def test_refund_after_approval_blocks_posting(self):
        p=self.approve()
        self.data["refunded"]=Decimal("1")
        with self.assertRaises(ValidationError):self.post(p)
        self.assertFalse(JournalEntry.objects.exists())

    def test_late_woo_association_blocks_posting(self):
        p=self.approve()
        WooOrderImport.objects.create(source_order_id=91,order_date=datetime(2026,12,2).date(),
            woo_status="completed",payment_reference="pi_testdirect",payment_method="stripe",
            total=Decimal("16.53"),payload={})
        with self.assertRaises(ValidationError):self.post(p)
        self.assertFalse(JournalEntry.objects.exists())

    def test_gate_disabled(self):
        p=self.approve()
        with override_settings(STRIPE_API_SALE_POSTING_ENABLED=False):
            self.assertNotIn("stripe:"+str(p.pk),[x[0] for x in candidates()])
            with self.assertRaises(ValidationError):self.post(p)
        self.assertFalse(JournalEntry.objects.exists())

    def test_hosted_read_only_blocks_post(self):
        p=self.approve()
        with override_settings(ACCOUNTING_HOSTED_READ_ONLY=True):
            with self.assertRaises(ValidationError):self.post(p)
        self.assertFalse(JournalEntry.objects.exists())
