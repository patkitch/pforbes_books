"""Isolated integration tests for reversible API payout evidence."""
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from accounting.models import Account, JournalEntry
from .models import ImportBatch, ImportRow, StripeAPIRehearsalMatch
from .stripe_api_rehearsal_match import confirm_match, undo_match, payout_snapshot, bank_snapshot
from .stripe_bank_candidates import bank_candidates


@override_settings(STRIPE_API_REHEARSAL_MATCH_ENABLED=True)
class StripeAPIRehearsalMatchTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="match-staff",is_staff=True)
        self.account=Account.objects.create(number="1002",name="Checking",account_type="asset",detail_type="Checking")
        self.batch=ImportBatch.objects.create(account_id=self.account.pk,filename="synthetic.csv")
        self.day=date(2026,12,2)
        self.row=ImportRow.objects.create(batch=self.batch,account_id=self.account.pk,transaction_date=self.day,
            description="STRIPE TRANSFER",amount=Decimal("15.75"),fingerprint="test")
        self.payout=dict(id="po_example",arrival=self.day,arrival_date=int(datetime(2026,12,2,12,tzinfo=timezone.utc).timestamp()),
            amount=Decimal("15.75"),has_other=False,held_change=Decimal("0"),
            items=[dict(id="txn_example",source="ch_example",kind="charge",category="sale",gross=Decimal("16.53"),
                fee=Decimal(".78"),net=Decimal("15.75"),charge=True)])

    def evidence(self):
        return {"payout":payout_snapshot(self.payout),"bank":bank_snapshot(self.row)}

    def confirm(self,expected=None,confirmed=True):
        with patch("accounting_imports.stripe_api_rehearsal_match.preview_payout",return_value=self.payout):
            return confirm_match(self.payout["id"],self.row.pk,expected or self.evidence(),self.user,confirmed=confirmed)

    def test_confirm_and_undo(self):
        m=self.confirm()
        self.assertEqual(m.bank_row_id,self.row.pk)
        self.assertEqual(bank_candidates(self.payout),[])
        self.row.refresh_from_db()
        self.assertEqual(self.row.status,ImportRow.PENDING)
        self.assertFalse(JournalEntry.objects.exists())
        undo_match(m.pk,self.user,"Wrong deposit",confirmed=True)
        m.refresh_from_db()
        self.assertEqual(m.undo_reason,"Wrong deposit")
        self.assertEqual(m.undone_by,self.user)
        self.assertIsNotNone(m.undone_at)
        self.assertEqual(len(bank_candidates(self.payout)),1)

    def test_duplicate_match_blocked(self):
        self.confirm()
        with self.assertRaises(ValidationError):
            self.confirm()
        self.assertEqual(StripeAPIRehearsalMatch.objects.count(),1)

    def test_changed_bank_evidence(self):
        expected=self.evidence()
        ImportRow.objects.filter(pk=self.row.pk).update(description="STRIPE NEW DESCRIPTION")
        with self.assertRaises(ValidationError):
            self.confirm(expected)
        self.assertFalse(StripeAPIRehearsalMatch.objects.exists())

    def test_requires_confirmation(self):
        with self.assertRaises(ValidationError):
            self.confirm(confirmed=False)

    @override_settings(STRIPE_API_REHEARSAL_MATCH_ENABLED=False)
    def test_disabled_by_default(self):
        with self.assertRaises(ValidationError):
            self.confirm()

    def test_historical_blocked(self):
        self.payout["arrival_date"]=int(datetime(2026,11,30,12,tzinfo=timezone.utc).timestamp())
        with self.assertRaises(ValidationError):
            self.confirm()

    def test_unbalanced_reserve_blocked(self):
        self.payout["held_change"]=Decimal("10")
        with self.assertRaises(ValidationError):
            self.confirm()

    def test_undo_requires_reason(self):
        m=self.confirm()
        with self.assertRaises(ValidationError):
            undo_match(m.pk,self.user,"",confirmed=True)
        m.refresh_from_db()
        self.assertIsNone(m.undone_at)
