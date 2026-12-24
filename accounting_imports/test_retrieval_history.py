"""Regression tests for durable source retrieval, without live credentials."""
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from .models import (StripeRetrievedSource, StripeRetrievalRun, StripePaymentImport,
    ImportRow, PlaidProductionItem, PlaidProductionAccount, PlaidProductionTransaction)
from .stripe_retrieval_history import save_retrieval, saved_rows
from .stripe_api_client import StripeReadError


class StripeRetrievalHistoryTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="retrieval-staff",is_staff=True)
        self.client.force_login(self.user)
        self.sale=dict(id="ch_history",date=date(2026,10,18),amount=Decimal("16.53"),
            name="Test customer",description="Print")
        self.payout=dict(id="po_history",created=date(2026,10,19),arrival=date(2026,10,20),
            amount=Decimal("15.75"),status="paid",automatic=True,reconciliation="completed")

    def test_repeated_download_updates_without_duplicate(self):
        first=save_retrieval("sale",[self.sale],{},False,self.user)
        self.sale["description"]="Updated description"
        second=save_retrieval("sale",[self.sale],{},False,self.user)
        self.assertEqual((first.new_count,second.new_count),(1,0))
        self.assertEqual(StripeRetrievedSource.objects.count(),1)
        self.assertEqual(StripeRetrievalRun.objects.count(),2)
        self.assertEqual(saved_rows("sale")[0]["description"],"Updated description")
        self.assertTrue(saved_rows("sale")[0]["historical"])
        self.assertFalse(StripePaymentImport.objects.exists())

    def test_invalid_download_is_atomic(self):
        save_retrieval("sale",[self.sale],{},False,self.user)
        with self.assertRaises(StripeReadError):
            save_retrieval("sale",[self.sale,self.sale],{},False,self.user)
        self.assertEqual(StripeRetrievalRun.objects.count(),1)
        self.assertEqual(StripeRetrievedSource.objects.count(),1)

    def test_empty_download_preserves_source(self):
        save_retrieval("sale",[self.sale],{},False,self.user)
        run=save_retrieval("sale",[],{},False,self.user)
        self.assertEqual(run.retrieved_count,0)
        self.assertEqual(len(saved_rows("sale")),1)

    def test_date_filters_and_separate_kinds(self):
        save_retrieval("sale",[self.sale],{},False,self.user)
        save_retrieval("payout",[self.payout],{},False,self.user)
        self.assertEqual(saved_rows("sale",start=date(2026,12,1)),[])
        self.assertEqual(saved_rows("payout")[0]["amount"],Decimal("15.75"))
        self.assertFalse(ImportRow.objects.exists())

    @patch("accounting_imports.stripe_sales_views.credentials",side_effect=StripeReadError("disabled"))
    def test_sales_visible_without_credentials(self,mock):
        save_retrieval("sale",[self.sale],{},False,self.user)
        response=self.client.get(reverse("accounting:stripe_sales_preview"))
        self.assertContains(response,"Test customer")
        self.assertContains(response,"Historical")
        self.assertContains(response,"Last successful retrieval")

    @patch("accounting_imports.stripe_payout_preview_views.credentials",side_effect=StripeReadError("disabled"))
    def test_payouts_visible_without_credentials(self,mock):
        save_retrieval("payout",[self.payout],{},False,self.user)
        response=self.client.get(reverse("accounting:stripe_payout_preview"))
        self.assertContains(response,"15.75")
        self.assertContains(response,"Historical")

    @patch("accounting_imports.stripe_sales_views.credentials",return_value=True)
    @patch("accounting_imports.stripe_sales_views.get")
    def test_sales_post_then_get_and_failure(self,get,credentials):
        get.return_value={"data":[dict(id="ch_history",created=int(datetime(2026,10,18,12,tzinfo=timezone.utc).timestamp()),
            livemode=True,currency="usd",status="succeeded",paid=True,captured=True,
            amount_captured=1653,description="Print",billing_details={"name":"Test customer"})],"has_more":False}
        url=reverse("accounting:stripe_sales_preview")
        self.assertContains(self.client.post(url,{"action":"recent"}),"Test customer")
        self.assertContains(self.client.get(url),"Test customer")
        get.side_effect=StripeReadError("Unavailable")
        self.assertContains(self.client.post(url,{"action":"recent"}),"Test customer")
        self.assertEqual(StripeRetrievedSource.objects.count(),1)
        self.assertEqual(StripeRetrievalRun.objects.count(),1)

    @patch("accounting_imports.stripe_payout_preview_views.credentials",return_value=True)
    @patch("accounting_imports.stripe_payout_preview_views.get")
    def test_payout_post_then_get(self,get,credentials):
        stamp=int(datetime(2026,10,20,12,tzinfo=timezone.utc).timestamp())
        get.return_value={"data":[dict(id="po_history",created=stamp,arrival_date=stamp,
            livemode=True,currency="usd",amount=1575,status="paid",automatic=True,
            reconciliation_status="completed")],"has_more":False}
        url=reverse("accounting:stripe_payout_preview")
        self.assertContains(self.client.post(url,{"action":"recent"}),"15.75")
        self.assertContains(self.client.get(url),"15.75")
        self.assertEqual(StripeRetrievedSource.objects.count(),1)


class PlaidSavedVisibilityTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="plaid-history-staff",is_staff=True)
        self.client.force_login(self.user)
        item=PlaidProductionItem.objects.create(item_id="synthetic",encrypted_token="unused",created_by=self.user)
        account=PlaidProductionAccount.objects.create(item=item,external_id="account",name="Test bank",
            kind="depository",currency="USD",start_date=date(2026,12,1))
        for key,day in (("historical",date(2026,11,30)),("current",date(2026,12,1))):
            PlaidProductionTransaction.objects.create(account=account,external_id=key,date=day,
                description=key+" sample",amount=Decimal("10"),currency="USD")

    @patch("accounting_imports.plaid_production_views.ready",return_value=False)
    def test_read_only_saved_history_and_filters(self,ready):
        url=reverse("accounting:plaid_production")
        response=self.client.get(url)
        self.assertContains(response,"historical sample")
        self.assertContains(response,"current sample")
        self.assertEqual(response.context["total"],2)
        self.assertTrue(all(not r["token"] for r in response.context["rows"]))
        response=self.client.get(url,{"scope":"current"})
        self.assertContains(response,"current sample")
        self.assertNotContains(response,"historical sample")
        response=self.client.get(url,{"scope":"historical"})
        self.assertContains(response,"historical sample")
        self.assertNotContains(response,"current sample")
        self.assertFalse(ImportRow.objects.exists())
