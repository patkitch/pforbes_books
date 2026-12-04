"""Existing journal match and undo: synthetic data, no live ledger."""
from datetime import date
from decimal import Decimal
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from accounting.models import Account, JournalEntry, JournalLine, AuditEvent
from .models import ImportBatch, ImportRow


@override_settings(ACCOUNTING_HOSTED_READ_ONLY=False,ACCOUNTING_LOCK_THROUGH_DATE=None)
class ExistingMatchUndoTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="match-staff",is_staff=True)
        self.client.force_login(self.user)
        self.bank=Account.objects.create(number="1002",name="Checking",account_type="asset",detail_type="Checking")
        expense=Account.objects.create(number="6001",name="Supplies",account_type="expense")
        day=date(2026,12,2)
        self.entry=JournalEntry.objects.create(date=day,description="Supplies",status="posted",source="manual")
        JournalLine.objects.create(entry=self.entry,account=expense,debit=Decimal("25"))
        JournalLine.objects.create(entry=self.entry,account=self.bank,credit=Decimal("25"))
        batch=ImportBatch.objects.create(account_id=self.bank.pk,filename="synthetic.csv",created_by=self.user)
        self.row=ImportRow.objects.create(batch=batch,account_id=self.bank.pk,transaction_date=day,
            description="Supplies",amount=Decimal("-25"),fingerprint="synthetic-match")
        self.match=reverse("accounting:match_existing",args=[self.row.pk])
        self.undo=reverse("accounting:undo_existing",args=[self.row.pk])

    def link(self):
        response=self.client.post(self.match,{"entry":self.entry.pk,"confirm":"yes"})
        self.assertEqual(response.status_code,302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status,ImportRow.POSTED)

    def test_match_undo_and_rematch_without_new_journal(self):
        self.link()
        response=self.client.get(self.undo)
        self.assertContains(response,"original journal")
        response=self.client.post(self.undo,{"reason":"Wrong bank row","confirm":"yes"})
        self.assertEqual(response.status_code,302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status,ImportRow.PENDING)
        self.assertNotIn("matched_journal",self.row.review_data)
        self.assertEqual(JournalEntry.objects.count(),1)
        self.assertEqual(JournalLine.objects.count(),2)
        self.assertTrue(AuditEvent.objects.filter(entry=self.entry,action="bank_source_unmatched",actor=self.user).exists())
        self.link()

    def test_missing_confirmation_and_reason(self):
        self.link()
        for payload in ({"reason":"Wrong row"},{"confirm":"yes"}):
            self.assertEqual(self.client.post(self.undo,payload).status_code,400)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status,ImportRow.POSTED)

    def test_restores_reviewed_classification(self):
        self.row.status=ImportRow.REVIEWED
        self.row.review_data={"classification":"expense","memo":"Keep this"}
        self.row.save(update_fields=["status","review_data"])
        self.link()
        self.client.post(self.undo,{"confirm":"yes","reason":"Correct matching"})
        self.row.refresh_from_db()
        self.assertEqual(self.row.status,ImportRow.REVIEWED)
        self.assertEqual(self.row.review_data,{"classification":"expense","memo":"Keep this"})

    def test_locked_period_blocks_undo(self):
        self.link()
        with override_settings(ACCOUNTING_LOCK_THROUGH_DATE="2026-12-31"):
            self.assertEqual(self.client.post(self.undo,{"confirm":"yes","reason":"Correction"}).status_code,400)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status,ImportRow.POSTED)

    def test_read_only_blocks_undo(self):
        self.link()
        with override_settings(ACCOUNTING_HOSTED_READ_ONLY=True):
            self.assertEqual(self.client.post(self.undo,{"confirm":"yes","reason":"Correction"}).status_code,400)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status,ImportRow.POSTED)

    def test_repeated_undo_cannot_change_entry(self):
        self.link()
        self.client.post(self.undo,{"confirm":"yes","reason":"Correction"})
        self.assertEqual(self.client.post(self.undo,{"confirm":"yes","reason":"Again"}).status_code,404)
        self.assertEqual(AuditEvent.objects.filter(action="bank_source_unmatched").count(),1)
