from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from datetime import date
from decimal import Decimal
from .models import Account,JournalEntry
from .reporting import profit_and_loss,balance_sheet

class OpeningBalanceTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="opening",is_staff=True)
        self.client.force_login(self.user)
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.card=Account.objects.create(number="2004",name="Credit card",account_type="liability")
        self.equity=Account.objects.create(number="3004",name="Owner equity",account_type="equity")
        self.url=reverse("accounting:opening_balances")
    def preview(self,bank="100",card="25",equity="75"):
        return self.client.post(self.url,{"action":"preview","evidence":"Verified business conversion",f"balance_{self.bank.pk}":bank,f"balance_{self.card.pk}":card,f"balance_{self.equity.pk}":equity})
    def test_balanced_conversion_and_duplicate_guard(self):
        response=self.preview()
        token=response.context["token"]
        self.assertTrue(token)
        self.assertFalse(JournalEntry.objects.exists())
        self.assertEqual(self.client.post(self.url,{"action":"post","confirm":"yes","token":token}).status_code,302)
        entry=JournalEntry.objects.get()
        self.assertEqual(entry.status,"posted")
        self.assertEqual(profit_and_loss(date(2027,1,1),date(2027,12,31))["net_profit"],Decimal("0"))
        self.assertTrue(balance_sheet(date(2027,1,1))["balanced"])
        self.client.post(self.url,{"action":"post","confirm":"yes","token":token})
        self.assertEqual(JournalEntry.objects.count(),1)
    def test_unbalanced_preview_rejected(self):
        response=self.preview(equity="70")
        self.assertFalse(response.context["token"])
        self.assertFalse(JournalEntry.objects.exists())
    def test_existing_posted_history_blocks_conversion(self):
        JournalEntry.objects.create(date=date(2026,12,31),status="posted")
        self.assertFalse(self.preview().context["token"])
    def test_zero_opening_declaration(self):
        token=self.preview("0","0","0").context["token"]
        self.client.post(self.url,{"action":"post","confirm":"yes","token":token})
        entry=JournalEntry.objects.get()
        self.assertFalse(entry.lines.exists())
        self.assertEqual(entry.audit_events.get().action,"zero_opening_confirmed")
