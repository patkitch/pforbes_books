"""Integration tests: synthetic Stripe records in an isolated Django test database."""
from datetime import datetime, timezone
from decimal import Decimal
from django.conf import settings
from django.test import TestCase, override_settings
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

    def draft_fields(self):
        from accounting.models import Account
        revenue=Account.objects.create(number="4013",name="Art sales",account_type="income")
        return dict(action="save", customer_name="Test Customer",customer_email="test@example.invalid",
            artwork="Custom print",item_type="print",size="7 x 9",finish="print_only",
            sales_channel="phone",quantity="1",unit_price="16.53",shipping="0",tax="0",
            revenue=str(revenue.pk),confirm="on")

    def test_save_and_edit_draft(self):
        from accounting.models import JournalEntry
        p=self.stage()
        url=reverse("accounting:stripe_review",args=[p.pk])
        fields=self.draft_fields()
        self.assertEqual(self.client.post(url,fields).status_code,302)
        p.refresh_from_db()
        self.assertEqual(p.review_data["state"],"api_draft")
        self.assertEqual(p.review_data["size"],"7 x 9")
        self.assertEqual(p.review_data["finish"],"print_only")
        self.assertEqual(p.review_data["sales_channel"],"phone")
        fields["size"]="8 x 10"
        self.assertEqual(self.client.post(url,fields).status_code,302)
        p.refresh_from_db()
        self.assertEqual(p.review_data["size"],"8 x 10")
        self.assertEqual(p.review_history[-1]["previous"]["size"],"7 x 9")
        self.assertFalse(Receipt.objects.exists())
        self.assertFalse(Customer.objects.exists())
        self.assertFalse(JournalEntry.objects.exists())

    def test_wrong_total_rejected(self):
        p=self.stage()
        fields=self.draft_fields()
        fields["unit_price"]="15.53"
        response=self.client.post(reverse("accounting:stripe_review",args=[p.pk]),fields)
        self.assertIn("unit_price",response.context["form"].errors)
        p.refresh_from_db()
        self.assertEqual(p.review_data,{})

    def test_missing_print_finish_rejected(self):
        p=self.stage()
        fields=self.draft_fields()
        fields["finish"]=""
        response=self.client.post(reverse("accounting:stripe_review",args=[p.pk]),fields)
        self.assertIn("finish",response.context["form"].errors)

    def test_exclusion_and_restore(self):
        p=self.stage()
        url=reverse("accounting:stripe_review",args=[p.pk])
        self.assertEqual(self.client.post(url,{"action":"exclude","reason":"Test charge","confirm":"yes"}).status_code,302)
        p.refresh_from_db()
        self.assertEqual(p.review_data["state"],"excluded")
        self.assertIn("locked",classify(p)[0])
        self.assertEqual(self.client.post(url,{"action":"restore","confirm":"yes"}).status_code,302)
        p.refresh_from_db()
        self.assertEqual(p.review_data,{})
        self.assertEqual([e["action"] for e in p.review_history],["exclude","restore"])

    def test_order_description_blocks_draft(self):
        self.data["description"]="Order #123"
        p=self.stage()
        response=self.client.get(reverse("accounting:stripe_review",args=[p.pk]))
        self.assertFalse(response.context["eligible"])

    @override_settings(STRIPE_API_RECEIPT_APPROVAL_ENABLED=True)
    def test_approve_saved_api_draft(self):
        from accounting.models import JournalEntry
        p=self.stage()
        url=reverse("accounting:stripe_review",args=[p.pk])
        self.assertEqual(self.client.post(url,self.draft_fields()).status_code,302)
        self.assertEqual(self.client.post(url,{"action":"receipt","confirm":"yes"}).status_code,302)
        p.refresh_from_db()
        receipt=Receipt.objects.get(pk=p.review_data["receipt_id"])
        self.assertEqual(receipt.amount,Decimal("16.53"))
        self.assertEqual(receipt.items.get().size,"7 x 9")
        self.assertEqual(receipt.woo_snapshot["sales_channel"],"phone")
        self.assertEqual(receipt.woo_snapshot["line_items"][0]["meta_data"][1]["display_value"],"Print only — no mat")
        self.assertEqual(Customer.objects.count(),1)
        self.assertIn("locked",classify(p)[0])
        self.assertFalse(JournalEntry.objects.exists())
        self.assertEqual(self.client.post(url,{"action":"receipt","confirm":"yes"}).status_code,400)
        self.assertEqual(Receipt.objects.count(),1)

    @override_settings(STRIPE_API_RECEIPT_APPROVAL_ENABLED=True)
    def test_walk_in_receipt_without_customer_record(self):
        self.data.update(customer_name="",customer_email="",method="card_present")
        p=self.stage()
        url=reverse("accounting:stripe_review",args=[p.pk])
        fields=self.draft_fields()
        fields.update(customer_name="",customer_email="",sales_channel="in_person")
        self.assertEqual(self.client.post(url,fields).status_code,302)
        self.assertEqual(self.client.post(url,{"action":"receipt","confirm":"yes"}).status_code,302)
        receipt=Receipt.objects.get()
        self.assertIsNone(receipt.customer_id)
        self.assertEqual(receipt.woo_snapshot["billing"]["first_name"],"Walk-in customer")
        self.assertFalse(Customer.objects.exists())

    @override_settings(STRIPE_API_RECEIPT_APPROVAL_ENABLED=True)
    def test_approval_blocks_late_woo_order(self):
        p=self.stage()
        url=reverse("accounting:stripe_review",args=[p.pk])
        self.assertEqual(self.client.post(url,self.draft_fields()).status_code,302)
        WooOrderImport.objects.create(source_order_id=123,order_date=datetime(2026,12,1).date(),
            woo_status="completed",payment_method="stripe",payment_reference="pi_testexample",
            total=Decimal("16.53"),payload={})
        self.assertEqual(self.client.post(url,{"action":"receipt","confirm":"yes"}).status_code,400)
        self.assertFalse(Receipt.objects.exists())

    @override_settings(STRIPE_API_RECEIPT_APPROVAL_ENABLED=True)
    def test_approval_revalidates_inactive_revenue(self):
        from accounting.models import Account
        p=self.stage()
        url=reverse("accounting:stripe_review",args=[p.pk])
        self.assertEqual(self.client.post(url,self.draft_fields()).status_code,302)
        Account.objects.filter(number="4013").update(is_active=False)
        response=self.client.post(url,{"action":"receipt","confirm":"yes"})
        self.assertContains(response,"Saved draft is no longer valid")
        self.assertFalse(Receipt.objects.exists())
