from datetime import date
from decimal import Decimal
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from accounting_contacts.models import Vendor,TransactionParty
from .models import Account,JournalEntry,JournalLine
from .activity_reports import activity
from .services import post_entry

class ActivityReportsTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="activity_staff",is_staff=True)
        self.client.force_login(self.user)
        self.expense=Account.objects.create(number="6001",name="Supplies",account_type="expense")
        self.bank=Account.objects.create(number="1002",name="Bank",account_type="asset")
        self.vendor=Vendor.objects.create(name="Art supplies")
    def entry(self,day,amount,linked=True,posted=True):
        e=JournalEntry.objects.create(date=day,description="Supplies")
        JournalLine.objects.create(entry=e,account=self.expense,debit=amount)
        JournalLine.objects.create(entry=e,account=self.bank,credit=amount)
        if linked:TransactionParty.objects.create(journal_entry_id=e.pk,vendor=self.vendor)
        if posted:post_entry(e.pk,actor=self.user)
        return e
    def test_vendor_reports_keep_unassigned_and_exclude_drafts(self):
        self.entry(date(2026,10,1),Decimal("25"))
        self.entry(date(2026,10,2),Decimal("5"),False)
        self.entry(date(2026,10,3),Decimal("50"),posted=False)
        self.entry(date(2026,9,1),Decimal("99"))
        report=activity("vendor",date(2026,10,1),date(2026,10,31))
        self.assertEqual(report["total"],Decimal("30"))
        self.assertEqual(len(report["groups"]),2)
        self.assertEqual(activity("vendor",date(2026,10,1),date(2026,10,31),self.vendor)["total"],Decimal("25"))
    def test_ledger_and_exports(self):
        self.entry(date(2026,10,1),Decimal("25"))
        report=activity("ledger",date(2026,10,1),date(2026,10,31))
        self.assertEqual(report["debits"],report["credits"])
        self.assertEqual(report["total"],0)
        url=reverse("accounting:activity_report",args=["vendor"])
        for fmt,signature in (("xlsx",b"PK"),("pdf",b"%PDF")):
            response=self.client.get(url,{"start":"2026-10-01","end":"2026-10-31","format":fmt})
            self.assertEqual(response.status_code,200)
            self.assertTrue(response.content.startswith(signature))
