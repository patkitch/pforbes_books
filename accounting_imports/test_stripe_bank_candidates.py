from datetime import date, timedelta
from decimal import Decimal
from django.test import TestCase
from accounting.models import Account
from .models import ImportBatch, ImportRow
from .stripe_bank_candidates import bank_candidates


class StripeBankCandidateTests(TestCase):
    def setUp(self):
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset",detail_type="Checking")
        self.batch=ImportBatch.objects.create(account_id=self.bank.pk,filename="synthetic.csv")
        self.day=date(2026,12,1)
        self.payout=dict(id="po_example",amount=Decimal("15.75"),arrival=self.day)

    def row(self, **overrides):
        fields=dict(batch=self.batch,account_id=self.bank.pk,transaction_date=self.day,
            description="STRIPE TRANSFER",amount=Decimal("15.75"),fingerprint="example")
        fields.update(overrides)
        return ImportRow.objects.create(**fields)

    def test_exact_candidate(self):
        r=self.row()
        self.assertEqual([c["id"] for c in bank_candidates(self.payout)],[r.pk])
        r.refresh_from_db()
        self.assertEqual(r.status,ImportRow.PENDING)
        self.assertEqual(r.review_data,{})

    def test_wrong_amount(self):
        self.row(amount=Decimal("15.76"))
        self.assertEqual(bank_candidates(self.payout),[])

    def test_wrong_description(self):
        self.row(description="Other deposit")
        self.assertEqual(bank_candidates(self.payout),[])

    def test_outside_window(self):
        self.row(transaction_date=self.day+timedelta(days=4))
        self.assertEqual(bank_candidates(self.payout),[])

    def test_posted_excluded(self):
        self.row(status=ImportRow.POSTED)
        self.assertEqual(bank_candidates(self.payout),[])

    def test_missing_plaid_evidence(self):
        self.row(source_details={"source_format":"plaid_production"})
        self.assertEqual(bank_candidates(self.payout),[])

    def test_ambiguous_candidates_not_auto_matched(self):
        self.row()
        self.row(fingerprint="example2")
        self.assertEqual(len(bank_candidates(self.payout)),2)
        self.assertEqual(ImportRow.objects.filter(status=ImportRow.PENDING).count(),2)
