from django.test import TestCase
from django.core.management.base import CommandError
from accounting.models import Account,JournalEntry
from accounting.management.commands.transfer_rehearsal_coa import export_rows,seed

def row(number,name,parent=None):
    return dict(number=number,name=name,account_type="income",normal_balance="credit",detail_type="",is_active=True,memo="",parent=parent)

class RehearsalCOATests(TestCase):
    def test_seed_parent_and_child_only(self):
        self.assertEqual(seed([row("4013","Gallery Commission","4010"),row("4010","Sales Income")]),2)
        self.assertEqual(Account.objects.get(number="4013").parent.number,"4010")
        self.assertFalse(JournalEntry.objects.exists())
        self.assertEqual(len(export_rows()),2)
        with self.assertRaises(CommandError):seed([row("4013","Gallery Commission")])
    def test_invalid_parent_rolls_back(self):
        with self.assertRaises(CommandError):seed([row("4013","Gallery Commission"),row("4011","Other","9999")])
        self.assertFalse(Account.objects.exists())
    def test_wrong_gallery_account_rejected(self):
        with self.assertRaises(CommandError):seed([row("4013","Wrong")])
