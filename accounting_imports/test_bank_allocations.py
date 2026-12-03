"""End-to-end bank allocation checks, using isolated synthetic transactions."""
from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from accounting.models import Account, JournalEntry
from accounting_contacts.models import Vendor
from .models import ImportBatch, ImportRow, CardPaymentMatch
from .posting import post_selected


class BankAllocationTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="bank-allocation",is_staff=True)
        self.client.force_login(self.user)
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.savings=Account.objects.create(number="1003",name="Savings",account_type="asset")
        self.card=Account.objects.create(number="2004",name="Visa",account_type="liability")
        self.draw=Account.objects.create(number="3005",name="Owner Draws",account_type="equity")
        self.invest=Account.objects.create(number="3004",name="Owner Investments",account_type="equity")
        self.expense=Account.objects.create(number="6001",name="Supplies",account_type="expense")
        self.vendor=Vendor.objects.create(name="Supplier")

    def row(self,account,amount,description,review=None):
        batch=ImportBatch.objects.create(account_id=account.pk,filename="synthetic.csv",created_by=self.user)
        return ImportRow.objects.create(batch=batch,account_id=account.pk,transaction_date=date(2026,12,2),
            amount=Decimal(amount),description=description,fingerprint=str(batch.pk).zfill(64),
            status="reviewed" if review else "pending",review_data=review or {})

    def post(self,row):
        return post_selected(["bank:"+str(row.pk)],{},self.user)[0]

    def split(self,account,draw=None):
        return self.row(account,"-100","Mixed supplies",{"classification":"split","vendor":self.vendor.pk,
            "personal_draw_account":draw,"splits":[{"kind":"business","category":self.expense.pk,"amount":"70"},
            {"kind":"personal","category":None,"amount":"30"}]})

    def test_mixed_bank_purchase(self):
        r=self.split(self.bank,self.draw.pk)
        e=self.post(r)
        self.assertEqual(e.lines.get(account=self.expense).debit,70)
        self.assertEqual(e.lines.get(account=self.draw).debit,30)
        self.assertEqual(e.lines.get(account=self.bank).credit,100)

    def test_mixed_personal_card_purchase(self):
        e=self.post(self.split(self.card))
        self.assertEqual(e.lines.get(account=self.expense).debit,70)
        self.assertEqual(e.lines.get(account=self.card).credit,70)
        self.assertFalse(e.lines.filter(account=self.draw).exists())

    def test_missing_or_wrong_draw_blocked(self):
        for draw in (None,self.invest.pk):
            with self.assertRaises(ValidationError):
                self.post(self.split(self.bank,draw))
        self.assertFalse(JournalEntry.objects.exists())

    def test_personally_funded_card_payment_review_and_post(self):
        r=self.row(self.card,"500","PAYMENT RECEIVED")
        response=self.client.post(reverse("accounting:bank_review",args=[r.pk]),{
            "classification":"personal_card_payment","payment_equity":self.invest.pk,
            "payment_business":"125"})
        self.assertEqual(response.status_code,302)
        e=self.post(r)
        self.assertEqual(e.lines.get(account=self.card).debit,125)
        self.assertEqual(e.lines.get(account=self.invest).credit,125)
        self.assertFalse(e.lines.filter(account=self.bank).exists())

    def test_business_funded_card_payment_mixed(self):
        r=self.row(self.bank,"-500","Card payment",{"classification":"card_payment",
            "payment_card":self.card.pk,"payment_funding":"business","payment_business":"125",
            "personal_draw_account":self.draw.pk})
        card=self.row(self.card,"500","PAYMENT")
        CardPaymentMatch.objects.create(bank_row=r,card_row=card,created_by=self.user)
        e=self.post(r)
        self.assertEqual(e.lines.get(account=self.card).debit,125)
        self.assertEqual(e.lines.get(account=self.draw).debit,375)
        self.assertEqual(e.lines.get(account=self.bank).credit,500)
        card.refresh_from_db()
        self.assertEqual(card.status,"posted")

    def test_bank_transfer_balanced_and_consumes_both_rows(self):
        incoming=self.row(self.savings,"100","Transfer in")
        outgoing=self.row(self.bank,"-100","Transfer out",{"classification":"transfer","transfer_row":incoming.pk})
        e=self.post(outgoing)
        self.assertEqual(e.lines.get(account=self.bank).credit,100)
        self.assertEqual(e.lines.get(account=self.savings).debit,100)
        incoming.refresh_from_db()
        self.assertEqual(incoming.status,"posted")
        with self.assertRaises(ValidationError):
            self.post(outgoing)
