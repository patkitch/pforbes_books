from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from accounting.models import Account,JournalEntry
from .models import PlaidSandboxItem,PlaidSandboxAccount,PlaidSandboxTransaction,PlaidSandboxDecision,ImportRow,ImportBatch
from .plaid_review import configure,preview,decide
from .plaid_client import PlaidError

class TransitionRehearsalTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="review",is_staff=True)
        ledger=Account.objects.create(number="1002",name="Checking",account_type="asset")
        item=PlaidSandboxItem.objects.create(item_id="i",encrypted_token="test",created_by=self.user)
        self.a=PlaidSandboxAccount.objects.create(item=item,external_id="a",name="Checking",kind="depository",subtype="checking",currency="USD",ledger_account_id=ledger.pk)
        self.t=PlaidSandboxTransaction.objects.create(account=self.a,external_id="t",date=date(2026,11,25),description="Shop",amount=Decimal("-15"),currency="USD")
    def test_cutoff_and_acceptance_isolation(self):
        self.assertEqual(preview(self.t,self.user)["state"],"Set transition date")
        configure(self.a.pk,date(2026,11,26),self.user)
        self.assertEqual(preview(self.t,self.user)["state"],"Before transition date")
        configure(self.a.pk,date(2026,11,1),self.user)
        token=preview(self.t,self.user)["token"]
        decide(token,"accept","Rehearsal only",self.user)
        self.assertEqual(PlaidSandboxDecision.objects.count(),1)
        self.assertFalse(ImportRow.objects.exists())
        self.assertFalse(JournalEntry.objects.exists())
        with self.assertRaises(PlaidError):decide(token,"accept","Repeat",self.user)
    def test_changed_source_rejected(self):
        configure(self.a.pk,date(2026,11,1),self.user)
        token=preview(self.t,self.user)["token"]
        self.t.amount=Decimal("-16")
        self.t.save()
        with self.assertRaises(PlaidError):decide(token,"accept","Old preview",self.user)
        self.assertFalse(PlaidSandboxDecision.objects.exists())
    def test_candidate_blocks_accept(self):
        configure(self.a.pk,date(2026,11,1),self.user)
        batch=ImportBatch.objects.create(account_id=self.a.ledger_account_id,filename="sample.csv")
        ImportRow.objects.create(batch=batch,account_id=self.a.ledger_account_id,transaction_date=self.t.date,description="Shop",amount=self.t.amount,fingerprint="sample")
        p=preview(self.t,self.user)
        self.assertEqual(p["state"],"Possible duplicate")
        with self.assertRaises(PlaidError):decide(p["token"],"accept","Not safe",self.user)
        decide(p["token"],"duplicate","Simulation candidate",self.user)
        self.assertEqual(ImportRow.objects.count(),1)
        self.assertFalse(JournalEntry.objects.exists())

    def test_rehearsal_adapter_stages_once_and_never_posts(self):
        from .plaid_staging import stage_test_transaction
        args=dict(account_id=self.a.ledger_account_id,external_id="test-1",day=self.t.date,description=self.t.description,amount=self.t.amount,actor=self.user)
        row,created=stage_test_transaction(**args)
        self.assertTrue(created)
        self.assertEqual(row.status,ImportRow.PENDING)
        self.assertEqual(row.source_details["source_format"],"plaid_rehearsal")
        again,created=stage_test_transaction(**args)
        self.assertFalse(created)
        self.assertEqual(row.pk,again.pk)
        with self.assertRaises(PlaidError):stage_test_transaction(**dict(args,amount=Decimal("-16")))
        with self.assertRaises(PlaidError):stage_test_transaction(**dict(args,external_id="test-2"))
        self.assertEqual(ImportRow.objects.count(),1)
        self.assertFalse(JournalEntry.objects.exists())

    def test_staging_adapter_disabled_outside_isolated_database(self):
        from .plaid_staging import stage_test_transaction
        from unittest.mock import patch
        from django.conf import settings
        with patch.dict(settings.DATABASES["default"],{"NAME":"not-an-isolated-db"}):
            with self.assertRaises(PlaidError):
                stage_test_transaction(account_id=self.a.ledger_account_id,external_id="test",day=self.t.date,description="Shop",amount=self.t.amount,actor=self.user)
        self.assertFalse(ImportRow.objects.exists())

    def test_unmatched_overlap_cannot_be_accepted(self):
        configure(self.a.pk,date(2026,11,1),self.user)
        batch=ImportBatch.objects.create(account_id=self.a.ledger_account_id,filename="sample.csv")
        ImportRow.objects.create(batch=batch,account_id=self.a.ledger_account_id,transaction_date=self.t.date,description="Different",amount=Decimal("-99"),fingerprint="sample")
        p=preview(self.t,self.user)
        self.assertEqual(p["state"],"Within CSV history — investigate")
        self.assertFalse(p["token"])

    def test_decision_changes_are_visible_and_original_preserved(self):
        configure(self.a.pk,date(2026,11,1),self.user)
        self.t.refresh_from_db()
        decision=decide(preview(self.t,self.user)["token"],"accept","Simulation",self.user)
        self.t.removed=True
        self.t.save()
        p=preview(self.t,self.user)
        self.assertEqual(p["state"],"Changed after decision — review required")
        self.assertFalse(p["token"])
        decision.refresh_from_db()
        self.assertFalse(decision.snapshot["removed"])
        self.assertEqual(PlaidSandboxDecision.objects.count(),1)
        self.assertFalse(ImportRow.objects.exists())

    def test_dashboard_filter_by_account_and_status(self):
        from django.urls import reverse
        self.client.force_login(self.user)
        self.t.description="Unique settled example"
        self.t.save()
        PlaidSandboxTransaction.objects.create(account=self.a,external_id="pending",date=self.t.date,description="Unique pending example",amount=self.t.amount,currency="USD",pending=True)
        response=self.client.get(reverse("accounting:plaid_dashboard"),{"account":self.a.pk,"status":"settled"})
        self.assertContains(response,"Unique settled example")
        self.assertNotContains(response,"Unique pending example")
