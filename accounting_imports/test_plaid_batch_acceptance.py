"""Batch bank source acceptance regression coverage (synthetic data only)."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from accounting.models import Account, JournalEntry
from .models import PlaidProductionItem, PlaidProductionAccount, PlaidProductionTransaction, PlaidProductionDecision, ImportRow, ImportBatch
from .plaid_production_review import preview, accept_selected
from .plaid_client import PlaidError


class PlaidBatchAcceptanceTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="batch-staff",is_staff=True)
        self.client.force_login(self.user)
        ledger=Account.objects.create(number="1002",name="Checking",account_type="asset",detail_type="Checking")
        item=PlaidProductionItem.objects.create(item_id="synthetic",encrypted_token="unused",created_by=self.user)
        self.account=PlaidProductionAccount.objects.create(item=item,external_id="bank",name="Checking",kind="depository",
            subtype="checking",currency="USD",ledger_account_id=ledger.pk,start_date=date(2026,12,1))
        self.a=self.source("a","-10")
        self.b=self.source("b","-20")
        self.old=self.source("old","-30",day=date(2026,11,30))
        self.pending=self.source("pending","-40",pending=True)

    def source(self,key,amount,day=date(2026,12,2),pending=False):
        return PlaidProductionTransaction.objects.create(account=self.account,external_id=key,date=day,
            description=key,amount=Decimal(amount),currency="USD",pending=pending)

    def token(self,source):
        return preview(source,self.user)["token"]

    @patch("accounting_imports.plaid_production_review.api.credentials",return_value=True)
    def test_accept_multiple(self,mock):
        result=accept_selected([self.token(self.a),self.token(self.b)],self.user)
        self.assertEqual(len(result),2)
        self.assertEqual(ImportRow.objects.filter(status="pending").count(),2)
        self.assertEqual(PlaidProductionDecision.objects.filter(action="accept",actor=self.user).count(),2)
        self.assertEqual(JournalEntry.objects.count(),0)
        self.assertEqual(PlaidProductionTransaction.objects.count(),4)

    @patch("accounting_imports.plaid_production_review.api.credentials",return_value=True)
    def test_stale_second_rolls_back_first(self,mock):
        tokens=[self.token(self.a),self.token(self.b)]
        self.b.amount=Decimal("-21")
        self.b.save(update_fields=["amount"])
        with self.assertRaises(PlaidError):
            accept_selected(tokens,self.user)
        self.assertFalse(ImportRow.objects.exists())
        self.assertFalse(ImportBatch.objects.exists())
        self.assertFalse(PlaidProductionDecision.objects.exists())

    @patch("accounting_imports.plaid_production_review.api.credentials",return_value=True)
    def test_same_amount_possible_duplicate_rolls_back(self,mock):
        c=self.source("c","-10")
        with self.assertRaises(PlaidError):
            accept_selected([self.token(self.a),self.token(c)],self.user)
        self.assertFalse(ImportRow.objects.exists())

    def test_ineligible_sources_have_no_token(self):
        self.assertFalse(self.token(self.old))
        self.assertFalse(self.token(self.pending))

    def test_duplicate_or_empty_selection_rejected(self):
        token=self.token(self.a)
        for tokens in ([],[token,token],[token]*51):
            with self.assertRaises(PlaidError):
                accept_selected(tokens,self.user)
        self.assertFalse(ImportRow.objects.exists())

    @patch("accounting_imports.plaid_production_review.api.credentials",return_value=True)
    @patch("accounting_imports.plaid_production_views.ready",return_value=True)
    def test_screen_confirmation_and_acceptance(self,ready,credentials):
        url=reverse("accounting:plaid_production")+"?scope=unreviewed"
        response=self.client.get(url)
        self.assertContains(response,"Send selected to To Review")
        self.assertEqual(response.context["ready_count"],2)
        tokens=[self.token(self.a),self.token(self.b)]
        self.client.post(url,{"action":"accept_selected","tokens":tokens})
        self.assertFalse(ImportRow.objects.exists())
        response=self.client.post(url,{"action":"accept_selected","tokens":tokens,"confirm":"yes"})
        self.assertContains(response,"2 transactions sent to To Review")
        self.assertEqual(ImportRow.objects.count(),2)
        self.assertNotContains(response,"Send selected to To Review")
        self.assertFalse(JournalEntry.objects.exists())

    @patch("accounting_imports.plaid_production_views.ready",return_value=False)
    def test_disabled_connection_cannot_accept(self,ready):
        self.client.post(reverse("accounting:plaid_production"),{"action":"accept_selected",
            "tokens":[self.token(self.a)],"confirm":"yes"})
        self.assertFalse(ImportRow.objects.exists())

    @patch("accounting_imports.plaid_production_review.api.credentials",return_value=True)
    def test_replay_rejected(self,mock):
        token=self.token(self.a)
        accept_selected([token],self.user)
        with self.assertRaises(PlaidError):
            accept_selected([token],self.user)
        self.assertEqual(ImportRow.objects.count(),1)
