"""API settlement integration tests using synthetic payout and ledger evidence."""
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from accounting.models import Account, JournalEntry, JournalLine
from .models import ImportBatch, ImportRow, StripePaymentImport, StripeAPIRehearsalMatch
from .stripe_api_rehearsal_match import payout_snapshot, bank_snapshot
from .posting import post_selected
from .posting_views import candidates

@override_settings(STRIPE_API_SETTLEMENT_ENABLED=True,ACCOUNTING_HOSTED_READ_ONLY=False)
class APISettlementTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="settlement-staff",is_staff=True)
        self.client.force_login(self.user)
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.clear=Account.objects.create(number="1030",name="Payments to Deposit",account_type="asset")
        self.revenue=Account.objects.create(number="4012",name="Print Sales",account_type="income")
        self.fee=Account.objects.create(number="6047",name="Processor fees",account_type="expense")
        self.day=date(2026,12,2)
        self.items=[]
        self.payments=[]
        for idx,gross,fee in [(1,"16.53",".78"),(2,"34.99","1.31")]:
            gross,fee=Decimal(gross),Decimal(fee)
            p=StripePaymentImport.objects.create(charge_id=f"ch_test{idx}",created_utc=datetime(2026,12,2,12,tzinfo=timezone.utc),
                gross=gross,fee=fee,refunded=0,currency="usd",payment_status="paid",captured=True,imported_by=self.user)
            self.payments.append(p)
            e=JournalEntry.objects.create(date=self.day,status="posted",source="reviewed_import",source_reference=f"stripe:{p.pk}")
            JournalLine.objects.create(entry=e,account=self.clear,debit=gross-fee)
            JournalLine.objects.create(entry=e,account=self.fee,debit=fee)
            JournalLine.objects.create(entry=e,account=self.revenue,credit=gross)
            self.items.append(dict(id=f"txn_test{idx}",source=p.charge_id,kind="charge",category="sale",gross=gross,fee=fee,net=gross-fee,charge=True))
        self.payout=dict(id="po_test",arrival=self.day,arrival_date=int(datetime(2026,12,2,12,tzinfo=timezone.utc).timestamp()),
            amount=Decimal("49.43"),has_other=False,held_change=Decimal("0"),items=self.items)
        batch=ImportBatch.objects.create(account_id=self.bank.pk,filename="synthetic.csv")
        self.row=ImportRow.objects.create(batch=batch,account_id=self.bank.pk,transaction_date=self.day,
            description="STRIPE TRANSFER",amount=Decimal("49.43"),fingerprint="api-settlement-test")
        self.match=StripeAPIRehearsalMatch.objects.create(payout_id="po_test",bank_row=self.row,
            snapshot={"payout":payout_snapshot(self.payout),"bank":bank_snapshot(self.row)},created_by=self.user)
        self.key=f"api_payout:{self.match.pk}"
        self.cfg={"stripe_clearing":self.clear.pk}

    def post(self):
        with patch("accounting_imports.stripe_api_settlement.preview_payout",return_value=self.payout):
            return post_selected([self.key],self.cfg,self.user)[0]

    def test_grouped_payout_clears_without_duplicate_income(self):
        e=self.post()
        self.assertEqual(e.lines.get(account=self.bank).debit,Decimal("49.43"))
        self.assertEqual(e.lines.get(account=self.clear).credit,Decimal("49.43"))
        self.assertFalse(e.lines.filter(account=self.revenue).exists())
        self.assertEqual(sum((l.debit-l.credit for l in JournalLine.objects.filter(account=self.clear)),Decimal("0")),0)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status,"posted")
        with self.assertRaises(ValidationError):self.post()
        self.assertEqual(JournalEntry.objects.count(),3)

    def test_unposted_sale_blocks_settlement(self):
        JournalEntry.objects.filter(source_reference=f"stripe:{self.payments[0].pk}").update(status="draft")
        with self.assertRaises(ValidationError):self.post()
        self.assertEqual(JournalEntry.objects.count(),2)

    def test_changed_bank_evidence_blocks(self):
        ImportRow.objects.filter(pk=self.row.pk).update(description="STRIPE CHANGED")
        with self.assertRaises(ValidationError):self.post()

    def test_changed_payout_evidence_blocks(self):
        self.payout["items"][0]["fee"]=Decimal("1")
        with self.assertRaises(ValidationError):self.post()

    def test_nonoffsetting_reserve_blocks(self):
        self.payout["held_change"]=Decimal("10")
        with self.assertRaises(ValidationError):self.post()

    def test_disabled_gate(self):
        with override_settings(STRIPE_API_SETTLEMENT_ENABLED=False):
            self.assertNotIn(self.key,[x[0] for x in candidates()])
            with self.assertRaises(ValidationError):self.post()

    def test_bank_worklist_exposes_approval(self):
        self.assertIn(self.key,[x[0] for x in candidates()])
        self.assertContains(self.client.get(reverse("accounting:import_inbox")),self.key)

    def test_hosted_readonly(self):
        with override_settings(ACCOUNTING_HOSTED_READ_ONLY=True):
            with self.assertRaises(ValidationError):self.post()
        self.assertEqual(JournalEntry.objects.count(),2)


    @override_settings(STRIPE_API_RESERVE_ENABLED=True)
    def test_hold_and_later_release(self):
        self.payout["items"].append(dict(id="txn_hold",source="hold",kind="payout_minimum_balance_hold",
            category="hold",gross=Decimal("-10"),fee=Decimal("0"),net=Decimal("-10"),charge=False))
        self.payout.update(amount=Decimal("39.43"),held_change=Decimal("10"))
        self.row.amount=Decimal("39.43")
        self.row.save(update_fields=["amount"])
        self.match.snapshot={"payout":payout_snapshot(self.payout),"bank":bank_snapshot(self.row)}
        self.match.save(update_fields=["snapshot"])
        self.post()
        self.assertEqual(sum((l.debit-l.credit for l in JournalLine.objects.filter(account=self.clear)),Decimal("0")),10)
        release=dict(id="po_release",arrival=self.day,arrival_date=self.payout["arrival_date"],
            amount=Decimal("10"),held_change=Decimal("-10"),has_other=False,items=[
                dict(id="txn_release",source="release",kind="payout_minimum_balance_release",category="release",
                    gross=Decimal("10"),fee=Decimal("0"),net=Decimal("10"),charge=False)])
        row=ImportRow.objects.create(batch=self.row.batch,account_id=self.bank.pk,transaction_date=self.day,
            description="STRIPE RELEASE",amount=Decimal("10"),fingerprint="release-test")
        m=StripeAPIRehearsalMatch.objects.create(payout_id=release["id"],bank_row=row,
            snapshot={"payout":payout_snapshot(release),"bank":bank_snapshot(row)},created_by=self.user)
        with patch("accounting_imports.stripe_api_settlement.preview_payout",return_value=release):
            entry=post_selected([f"api_payout:{m.pk}"],self.cfg,self.user)[0]
        self.assertEqual(entry.lines.get(account=self.bank).debit,10)
        self.assertEqual(sum((l.debit-l.credit for l in JournalLine.objects.filter(account=self.clear)),Decimal("0")),0)

    @override_settings(STRIPE_API_RESERVE_ENABLED=True)
    def test_unverified_opening_reserve_release_blocked(self):
        from .stripe_api_reserve import validate_reserve
        payout=dict(held_change=Decimal("-10"),items=[dict(category="release",gross="10",fee="0",net="10")])
        with self.assertRaisesMessage(ValidationError,"exceeds verified retained funds"):
            validate_reserve(payout,self.match,self.row)
