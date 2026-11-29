from datetime import date
from decimal import Decimal
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.core.exceptions import ValidationError
from accounting_profile.models import PeriodControl,PeriodControlEvent,AccountingSettings,StatementReview
from accounting_imports.models import ImportBatch,ImportRow
from .models import Account,JournalEntry,JournalLine
from .services import post_entry
from .reconciliation import snapshot,complete

class Release2ControlsTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="r2_controls",is_staff=True)
        self.client.force_login(self.user)
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.sales=Account.objects.create(number="4014",name="Website",account_type="income")
        self.day=date(2026,1,15)
    def journal(self,day,amount,posted=True):
        e=JournalEntry.objects.create(date=day)
        JournalLine.objects.create(entry=e,account=self.bank,debit=amount)
        JournalLine.objects.create(entry=e,account=self.sales,credit=amount)
        if posted:post_entry(e.pk,actor=self.user)
        return e
    def test_saved_period_lock_and_reopen(self):
        url=reverse("accounting:period_controls")
        self.assertEqual(self.client.post(url,dict(cutoff="2026-01-31",reason="Month reviewed",confirm="on")).status_code,302)
        e=self.journal(self.day,Decimal("25"),False)
        with self.assertRaises(ValidationError):post_entry(e.pk,actor=self.user)
        self.assertEqual(self.client.post(url,dict(cutoff="",reason="Correction needed",confirm="on")).status_code,302)
        post_entry(e.pk,actor=self.user)
        self.assertEqual(PeriodControlEvent.objects.count(),2)
    def test_pending_blocks_close(self):
        self.journal(self.day,Decimal("25"),False)
        response=self.client.post(reverse("accounting:period_controls"),dict(cutoff="2026-01-31",reason="Review",confirm="on"))
        self.assertContains(response,"Resolve outstanding drafts")
        self.assertIsNone(PeriodControl.objects.get(pk=1).closed_through)
    def test_dashboard_dates_do_not_follow_future_journal(self):
        AccountingSettings.objects.update_or_create(pk=1,defaults={"working_year":2026})
        self.journal(self.day,Decimal("25"))
        self.journal(date(2027,2,1),Decimal("50"))
        response=self.client.get(reverse("accounting:dashboard"),dict(year=2026,preset="year"))
        self.assertEqual(response.context["income_total"],Decimal("25"))
        self.assertEqual(response.context["as_of"],date(2026,12,31))
    def test_statement_verification_includes_personal_and_detects_pending(self):
        batch=ImportBatch.objects.create(account_id=self.bank.pk,filename="test.csv")
        row=ImportRow.objects.create(batch=batch,account_id=self.bank.pk,transaction_date=self.day,description="Personal",amount=Decimal("-10"),fingerprint="a"*64,status="pending")
        args=(self.bank,date(2026,1,1),date(2026,1,31),Decimal("100"),Decimal("90"),1)
        self.assertFalse(complete(snapshot(*args)))
        row.status="excluded";row.save(update_fields=["status"])
        s=snapshot(*args)
        self.assertTrue(complete(s))
        self.assertEqual(Decimal(s["ledger_closing"]),0)
        self.journal(self.day,Decimal("25"))
        self.assertNotEqual(snapshot(*args),s)
    def test_account_drilldown_dates_and_opening(self):
        self.journal(date(2026,1,15),Decimal("25"))
        self.journal(date(2026,2,15),Decimal("50"))
        response=self.client.get(reverse("accounting:account_ledger",args=[self.bank.pk]),dict(start="2026-02-01",end="2026-02-28"))
        self.assertEqual(response.context["opening"],Decimal("25"))
        self.assertEqual(response.context["balance"],Decimal("75"))
        self.assertEqual(len(response.context["rows"]),1)
