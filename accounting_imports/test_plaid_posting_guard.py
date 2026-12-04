from django.test import TestCase,override_settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from datetime import date
from decimal import Decimal
from accounting.models import Account,JournalEntry
from accounting.services import post_entry
from .models import PlaidProductionItem,PlaidProductionAccount,PlaidProductionTransaction,PlaidProductionDecision,ImportRow,ImportBatch
from .plaid_production_review import source_snapshot
from .plaid_posting_guard import assert_current

class PlaidPostingGuardTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="guard",is_staff=True)
        self.ledger=Account.objects.create(number="1002",name="Checking",account_type="asset")
        item=PlaidProductionItem.objects.create(item_id="guard",encrypted_token="test",created_by=self.user)
        self.account=PlaidProductionAccount.objects.create(item=item,external_id="a",name="Checking",kind="depository",currency="USD",ledger_account_id=self.ledger.pk,start_date=date(2026,11,1))
        self.source=PlaidProductionTransaction.objects.create(account=self.account,external_id="t",date=date(2026,11,25),description="Shop",amount=Decimal("-15"),currency="USD")
        batch=ImportBatch.objects.create(account_id=self.ledger.pk,filename="Plaid Production")
        self.row=ImportRow.objects.create(batch=batch,account_id=self.ledger.pk,transaction_date=self.source.date,description="Shop",amount=self.source.amount,fingerprint="guard",source_details={"source_format":"plaid_production","external_id":"t"})
        self.decision=PlaidProductionDecision.objects.create(source=self.source,import_row=self.row,action="accept",snapshot={"source":source_snapshot(self.source)},reason="test",actor=self.user)
    def test_current_and_changed(self):
        assert_current(self.row)
        self.source.amount=Decimal("-16")
        self.source.save()
        with self.assertRaises(ValidationError):assert_current(self.row,lock=True)
    def test_removed_and_unavailable(self):
        self.source.removed=True
        self.source.save()
        with self.assertRaises(ValidationError):assert_current(self.row)
        self.source.removed=False
        self.source.save()
        self.account.available=False
        self.account.save()
        with self.assertRaises(ValidationError):assert_current(self.row)
    def test_missing_evidence(self):
        self.decision.delete()
        with self.assertRaises(ValidationError):assert_current(self.row)
    @override_settings(ACCOUNTING_HOSTED_READ_ONLY=True)
    def test_hosted_posting_disabled(self):
        with self.assertRaisesMessage(ValidationError,"Journal posting disabled"):
            post_entry(999,actor=self.user)
