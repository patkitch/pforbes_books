from datetime import date
from decimal import Decimal
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse
from accounting_profile.models import StatementReview
from .models import Account,JournalEntry,JournalLine
from .ledger_reconciliation import calculation,prior_review

class LedgerReconciliationTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="reconciler",is_staff=True)
        self.client.force_login(self.user)
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.start=date(2026,12,1)
        self.end=date(2026,12,31)
        self.line=self.make_line(self.start,100)
        self.outstanding=self.make_line(self.end,-20)
        self.url=reverse("accounting:ledger_reconciliation")
    def make_line(self,day,amount):
        e=JournalEntry.objects.create(date=day,status="posted",description="Synthetic transaction")
        return JournalLine.objects.create(entry=e,account=self.bank,debit=max(amount,0),credit=max(-amount,0))
    def save_review(self):
        s=calculation(self.bank,self.start,self.end,Decimal("100"),[self.line.pk])
        return StatementReview.objects.create(account_id=self.bank.pk,start=self.start,end=self.end,snapshot=s,evidence="Synthetic statement",actor=self.user)
    def test_outstanding_balance(self):
        s=calculation(self.bank,self.start,self.end,Decimal("100"),[self.line.pk])
        self.assertEqual(Decimal(s["difference"]),0)
        self.assertEqual(Decimal(s["outstanding"]),-20)
    def test_next_period_carry_forward(self):
        self.save_review()
        s=calculation(self.bank,date(2027,1,1),date(2027,1,31),Decimal("80"),[self.outstanding.pk])
        self.assertEqual(Decimal(s["difference"]),0)
        self.assertEqual(len(s["cleared_ids"]),2)
    def test_duplicate_selection_blocked(self):
        with self.assertRaises(ValidationError):
            calculation(self.bank,self.start,self.end,Decimal("200"),[self.line.pk,self.line.pk])
    def test_prior_period_changed_blocks(self):
        self.save_review()
        self.make_line(self.end,5)
        with self.assertRaises(ValidationError):
            calculation(self.bank,date(2027,1,1),date(2027,1,31),Decimal("80"),[self.outstanding.pk])
    def test_gap_blocked(self):
        self.save_review()
        with self.assertRaises(ValidationError):
            calculation(self.bank,date(2027,2,1),date(2027,2,28),Decimal("80"),[])
    def test_card_requires_business_only(self):
        card=Account.objects.create(number="2004",name="Visa",account_type="liability")
        with self.assertRaises(ValidationError):
            calculation(card,self.start,self.end,Decimal("0"),[])
    def test_reopen_retains_history(self):
        review=self.save_review()
        response=self.client.post(self.url,dict(action="reopen",review=review.pk,reason="Incorrect cleared entry",confirm="yes"))
        self.assertEqual(response.status_code,302)
        self.assertIsNone(prior_review(self.bank))
        self.assertEqual(StatementReview.objects.count(),2)
    def test_pdf_and_excel(self):
        review=self.save_review()
        for fmt in ("pdf","xlsx"):
            self.assertEqual(self.client.get(reverse("accounting:statement_export",args=[review.pk,fmt])).status_code,200)
