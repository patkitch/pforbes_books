from datetime import date
from django.test import TestCase, override_settings
from django.core.exceptions import ValidationError
from accounting.models import Account,JournalEntry,JournalLine
from accounting.services import post_entry
from accounting.period_controls import ledger_start,ensure_open_period,period_is_locked
from accounting_profile.models import PeriodControl

@override_settings(ACCOUNTING_LEDGER_START="2027-01-01",ACCOUNTING_HOSTED_READ_ONLY=False)
class LedgerBoundaryTests(TestCase):
    def setUp(self):
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.income=Account.objects.create(number="4012",name="Print Sales",account_type="income")
    def draft(self,day,account=None):
        e=JournalEntry.objects.create(date=day)
        JournalLine.objects.create(entry=e,account=self.bank,debit=10)
        JournalLine.objects.create(entry=e,account=account or self.income,credit=10)
        return e
    def test_historical_post_blocked(self):
        e=self.draft(date(2026,12,31))
        with self.assertRaises(ValidationError): post_entry(e.pk)
        e.refresh_from_db()
        self.assertEqual(e.status,"draft")
        self.assertTrue(period_is_locked(e.date))
    def test_first_day_allowed(self):
        self.assertEqual(ledger_start(),date(2027,1,1))
        self.assertEqual(post_entry(self.draft(ledger_start()).pk).status,"posted")
    def test_closed_period_blocked(self):
        PeriodControl.objects.update_or_create(pk=1,defaults={"closed_through":date(2027,1,31)})
        with self.assertRaises(ValidationError):post_entry(self.draft(date(2027,1,15)).pk)
        self.assertEqual(post_entry(self.draft(date(2027,2,1)).pk).status,"posted")
    def test_other_subtotal_parent_blocked(self):
        parent=Account.objects.create(number="4000",name="Income subtotal",account_type="income")
        self.income.parent=parent
        self.income.save(update_fields=["parent"])
        with self.assertRaises(ValidationError):post_entry(self.draft(ledger_start(),parent).pk)
