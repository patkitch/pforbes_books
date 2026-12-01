"""Integration tests: synthetic Stripe records in an isolated Django test database."""
from datetime import datetime, timezone
from decimal import Decimal
from django.conf import settings
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.core.exceptions import ValidationError
from .stripe_api_staging import stage_preview
from .stripe_api_client import StripeReadError
from .stripe_imports import classify
from .stripe_receipts import create_receipt
from .models import StripePaymentImport, WooOrderImport
from accounting_contacts.models import Receipt, Customer


class StripeAPIDatabaseTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="stripe-test-staff", is_staff=True)
        self.client.force_login(self.user)
        self.data = dict(created=int(datetime(2026,12,1,12,tzinfo=timezone.utc).timestamp()),
            gross=Decimal("16.53"), fee=Decimal(".78"), refunded=Decimal("0"),
            charge_id="ch_testexample", payment_intent="pi_testexample", metadata={},
            checkout=True, payment_link=True, method="link", tax=Decimal("0"),
            items=[dict(id="li_example",description="Custom print",quantity=1,amount_subtotal=1653,amount_tax=0,amount_total=1653)],
            customer_name="Test Customer",customer_email="test@example.invalid",
            customer_reference="",description="Custom print")

    def stage(self):
        stage_preview(self.data, self.user)
        return StripePaymentImport.objects.get(charge_id=self.data["charge_id"])

    def test_duplicate_stage(self):
        self.assertTrue(stage_preview(self.data,self.user))
        self.assertFalse(stage_preview(self.data,self.user))
        self.assertEqual(StripePaymentImport.objects.count(),1)

    def test_changed_evidence_does_not_overwrite(self):
        p=self.stage()
        self.data["fee"]=Decimal(".79")
        with self.assertRaises(StripeReadError):
            stage_preview(self.data,self.user)
        p.refresh_from_db()
        self.assertEqual(p.fee,Decimal(".78"))

    def test_receipt_blocked_even_with_reviewed_state(self):
        p=self.stage()
        p.review_data={"state":"reviewed"}
        p.save(update_fields=["review_data"])
        self.assertIn("locked",classify(p)[0])
        with self.assertRaises(ValidationError):
            create_receipt(p)
        self.assertFalse(Receipt.objects.exists())

    def test_draft_form_prefills_evidence(self):
        p=self.stage()
        response=self.client.get(reverse("accounting:stripe_review",args=[p.pk]))
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.context["eligible"])
        self.assertTrue(response.context["api_locked"])
        initial=response.context["form"].initial
        self.assertEqual(initial["artwork"],"Custom print")
        self.assertEqual(initial["unit_price"],Decimal("16.53"))
        self.assertEqual(initial["shipping"],Decimal("0"))
        self.assertEqual(initial["tax"],"0")
        self.assertContains(response,"Print only")

    def test_receipt_action_blocked(self):
        p=self.stage()
        response=self.client.post(reverse("accounting:stripe_review",args=[p.pk]),{"action":"receipt","confirm":"yes"})
        self.assertEqual(response.status_code,400)
        self.assertFalse(Receipt.objects.exists())
        self.assertFalse(Customer.objects.exists())

    def test_late_woo_match_blocks_draft(self):
        p=self.stage()
        WooOrderImport.objects.create(source_order_id=123,order_date=datetime(2026,12,1).date(),
            woo_status="completed",payment_method="stripe",payment_reference="pi_testexample",
            total=Decimal("16.53"),payload={})
        response=self.client.get(reverse("accounting:stripe_review",args=[p.pk]))
        self.assertEqual(response.status_code,200)
        self.assertFalse(response.context["eligible"])
        response=self.client.post(reverse("accounting:stripe_review",args=[p.pk]),{"action":"save"})
        self.assertEqual(response.status_code,400)
        p.refresh_from_db()
        self.assertEqual(p.review_data,{})
