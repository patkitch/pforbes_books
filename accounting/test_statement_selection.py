from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from accounting_imports.test_bank_safeguards import BANK
from accounting_imports.views import stage_rows
from accounting_imports.models import ImportRow
from .models import Account,JournalEntry
from .import_preview import parse_csv_preview
from accounting_profile.models import StatementReview

class StatementSelectionTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="statement",is_staff=True)
        self.client.force_login(self.user)
        self.account=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.batch,_,_=stage_rows(self.account,"stmt.csv",parse_csv_preview(BANK),self.user)
        self.url=reverse("accounting:statement_reconciliation")
    def test_duplicate_import_has_original_count_and_exact_rows(self):
        batch,added,skipped=stage_rows(self.account,"repeat.csv",parse_csv_preview(BANK),self.user)
        self.assertEqual((added,skipped),(0,2))
        form=self.client.get(self.url,{"batch":batch.pk}).context["form"]
        self.assertEqual(form.initial["count"],2)
        self.assertEqual(form.initial["start"],"2026-11-01")
        ImportRow.objects.update(status="excluded")
        response=self.client.post(self.url,{"action":"preview","batch":batch.pk,"evidence":"Original file"})
        self.assertEqual(response.context["result"]["difference"],"0.00")
        token=response.context["token"]
        self.assertTrue(token)
        self.assertEqual(self.client.post(self.url,{"action":"save","token":token,"confirm":"yes"}).status_code,302)
        self.assertEqual(StatementReview.objects.count(),1)
        self.assertFalse(JournalEntry.objects.exists())
    def test_pending_blocks_verification(self):
        response=self.client.post(self.url,{"action":"preview","batch":self.batch.pk,"evidence":"Original file"})
        self.assertEqual(response.context["result"]["pending"],2)
        self.assertFalse(response.context["token"])
    def test_legacy_summary_requires_dates_and_count(self):
        self.batch.statement_summary={"beginning":"100.00","ending":"117.00","credits":"35.00","debits":"-18.00"}
        self.batch.save(update_fields=["statement_summary"])
        form=self.client.get(self.url,{"batch":self.batch.pk}).context["form"]
        self.assertIsNone(form.initial["count"])
        self.assertIsNone(form.initial["start"])
        self.assertEqual(form.initial["opening"],"100.00")
