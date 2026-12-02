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

    def test_bank_status_and_review_protected(self):
        from django.urls import reverse
        self.confirm()
        self.client.force_login(self.user)
        response=self.client.post(reverse("accounting:import_status",args=[self.row.pk]),{"status":"excluded"})
        self.assertEqual(response.status_code,400)
        response=self.client.get(reverse("accounting:bank_review",args=[self.row.pk]))
        self.assertRedirects(response,reverse("accounting:stripe_payout_preview"),fetch_redirect_response=False)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status,ImportRow.PENDING)

    @override_settings(ACCOUNTING_HOSTED_READ_ONLY=False)
    def test_existing_entry_and_batch_undo_blocked(self):
        from .ledger_match import eligible
        from .views import exclusion_allowed, _undo_allowed
        self.confirm()
        self.assertFalse(eligible(self.row))
        self.assertFalse(exclusion_allowed(self.row))
        self.assertFalse(_undo_allowed(self.batch,[self.row]))

    def test_posting_guard_and_worklist(self):
        from .posting import bank_account, bank_plan, payout_plan
        from .posting_views import candidates
        self.confirm()
        with self.assertRaisesMessage(ValidationError,"Undo the Stripe rehearsal match"):
            bank_account(self.row)
        with self.assertRaisesMessage(ValidationError,"Undo the Stripe rehearsal match"):
            payout_plan(self.row.pk,{})
        self.row.status=ImportRow.REVIEWED
        self.row.review_data={"classification":"income"}
        self.row.save(update_fields=["status","review_data"])
        with self.assertRaisesMessage(ValidationError,"Undo the Stripe rehearsal match"):
            bank_plan(self.row.pk,{})
        self.assertNotIn("bank:"+str(self.row.pk),[x[0] for x in candidates()])
        self.assertFalse(JournalEntry.objects.exists())

    def test_woo_candidates_protected_and_restored(self):
        from .models import WooOrderImport
        from .woo_payouts import candidates
        order=WooOrderImport.objects.create(source_order_id=100,order_date=self.day,woo_status="completed",
            payment_method="Stripe",payment_reference="ch_example",total=Decimal("16.53"),
            payload={"currency":"USD","date_paid":"2026-12-02T09:00:00"})
        self.assertIn(self.row.pk,[r.pk for r in candidates(order)])
        m=self.confirm()
        self.assertNotIn(self.row.pk,[r.pk for r in candidates(order)])
        undo_match(m.pk,self.user,"Correction",confirmed=True)
        self.assertIn(self.row.pk,[r.pk for r in candidates(order)])

    def test_second_payout_cannot_reuse_deposit(self):
        self.confirm()
        self.payout["id"]="po_other"
        with self.assertRaises(ValidationError):
            self.confirm()

    def test_undo_does_not_erase_history(self):
        m=self.confirm()
        undo_match(m.pk,self.user,"Correction",confirmed=True)
        self.confirm()
        self.assertEqual(StripeAPIRehearsalMatch.objects.count(),2)
        self.assertEqual(StripeAPIRehearsalMatch.objects.filter(undone_at__isnull=True).count(),1)
