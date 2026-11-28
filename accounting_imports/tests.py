from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounting.models import Account, JournalEntry
from .models import ImportBatch, ImportRow


class InboxTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="inbox", password="testing", is_staff=True,
        )
        self.client.force_login(self.user)
        self.account = Account.objects.create(
            number="2003", name="Credit card", account_type="liability",
        )

    def upload(self, data):
        return self.client.post(reverse("accounting:import_inbox"), {
            "account": str(self.account.pk),
            "file": SimpleUploadedFile("statement.csv", data, content_type="text/csv"),
        })

    def test_import_stages_without_posting_and_repeat_skips(self):
        data = b"Date,Description,Amount\n2026-10-04,MPix,-45.50\n2026-10-05,Payment,45.50\n"
        self.assertEqual(self.upload(data).status_code, 200)
        self.assertEqual(ImportRow.objects.count(), 2)
        self.assertTrue(all(x.status == "pending" for x in ImportRow.objects.all()))
        self.assertFalse(JournalEntry.objects.exists())
        response = self.upload(data)
        self.assertContains(response, "2 already imported rows skipped")
        self.assertEqual(ImportRow.objects.count(), 2)
        self.assertEqual(ImportBatch.objects.count(), 2)
        self.assertFalse(JournalEntry.objects.exists())

    def test_duplicate_identical_lines_in_same_file_preserved_once(self):
        data = b"Date,Description,Amount\n2026-10-04,Coffee,-5.00\n2026-10-04,Coffee,-5.00\n"
        self.upload(data)
        self.assertEqual(ImportRow.objects.count(), 2)
        self.upload(data)
        self.assertEqual(ImportRow.objects.count(), 2)

    def test_exclude_and_restore_are_not_ledger_entries(self):
        self.upload(b"Date,Description,Amount\n2026-10-04,Groceries,-50.00\n")
        row = ImportRow.objects.get()
        url = reverse("accounting:import_status", args=[row.pk])
        self.assertEqual(self.client.post(url, {"status": "excluded"}).status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, "excluded")
        self.client.post(url, {"status": "pending"})
        row.refresh_from_db()
        self.assertEqual(row.status, "pending")
        self.assertFalse(JournalEntry.objects.exists())

    def test_rejects_bad_csv_without_staging(self):
        self.upload(b"Date,Description,Amount\n2026-10-04,MPix,NaN\n")
        self.assertFalse(ImportRow.objects.exists())
        self.assertFalse(ImportBatch.objects.exists())

    def test_requires_staff_and_post_for_status_changes(self):
        self.upload(b"Date,Description,Amount\n2026-10-04,MPix,-10.00\n")
        row = ImportRow.objects.get()
        self.assertEqual(self.client.get(reverse("accounting:import_status", args=[row.pk])).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("accounting:import_inbox")).status_code, 302)
        self.assertEqual(self.client.post(reverse("accounting:import_status", args=[row.pk]), {"status": "excluded"}).status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, "pending")


class ConsolidatedWorkflowTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username="consolidation",is_staff=True)
        self.client.force_login(self.user)
        self.account=Account.objects.create(number="1002",name="Checking",account_type="asset")
        self.data=b"Date,Description,Amount\n2026-10-04,Groceries,-10.00\n2026-10-05,CAPITAL ONE CRCARDPMT,-25.00\n"

    def preview(self):
        return self.client.post(reverse("accounting:connections"),{"source":"bank","account":self.account.pk,"file":SimpleUploadedFile("statement.csv",self.data)})

    def test_preview_then_confirm_stages_no_journal(self):
        response=self.preview()
        self.assertEqual(response.status_code,200)
        token=response.context["preview"]["token"]
        self.assertFalse(ImportRow.objects.exists())
        self.assertFalse(ImportBatch.objects.exists())
        response=self.client.post(reverse("accounting:connections"),{"source":"bank","action":"confirm","confirm":"yes","token":token})
        self.assertEqual(response.status_code,200)
        self.assertEqual(ImportRow.objects.count(),2)
        self.assertFalse(JournalEntry.objects.exists())
        self.assertEqual(self.preview().context["preview"]["duplicates"],2)

    def test_preview_requires_untampered_token_and_confirmation(self):
        token=self.preview().context["preview"]["token"]
        for data in ({"token":token+"x","confirm":"yes"},{"token":token}):
            response=self.client.post(reverse("accounting:connections"),{"source":"bank","action":"confirm",**data})
            self.assertEqual(response.status_code,200)
            self.assertFalse(ImportRow.objects.exists())

    def stage(self):
        from .views import stage_rows
        from accounting.import_preview import parse_csv_preview
        stage_rows(self.account,"statement.csv",parse_csv_preview(self.data),self.user)
        return list(ImportRow.objects.order_by("pk"))

    def test_batch_exclusion_is_atomic_and_reversible(self):
        first,second=self.stage()
        url=reverse("accounting:exclude_selected")
        second.status=ImportRow.REVIEWED
        second.save(update_fields=["status"])
        self.assertEqual(self.client.post(url,{"confirm":"yes","exclude_ids":[first.pk,second.pk]}).status_code,400)
        first.refresh_from_db()
        self.assertEqual(first.status,ImportRow.PENDING)
        self.assertEqual(self.client.post(url,{"confirm":"yes","exclude_ids":[first.pk]}).status_code,302)
        first.refresh_from_db()
        self.assertEqual(first.status,ImportRow.EXCLUDED)
        self.assertEqual(first.review_data["excluded_by"],self.user.pk)
        self.assertFalse(JournalEntry.objects.exists())
        self.client.post(reverse("accounting:import_status",args=[first.pk]),{"status":"pending"})
        first.refresh_from_db()
        self.assertEqual(first.status,ImportRow.PENDING)

    def test_payment_recognition_and_date_filter(self):
        first,second=self.stage()
        from .inline_views import quick_allowed
        self.assertFalse(quick_allowed(second))
        response=self.client.get(reverse("accounting:import_inbox"),{"date_from":"2026-10-05"})
        self.assertEqual([r.pk for r in response.context["items"]],[second.pk])

    def test_navigation_and_sales_tab(self):
        for name in ("connections","manual_transactions"):
            self.assertEqual(self.client.get(reverse("accounting:"+name)).status_code,200)
        response=self.client.get(reverse("accounting:import_inbox"),{"tab":"sales"})
        self.assertContains(response,"Sales &amp; Payouts")
        self.assertEqual(response.context["tab"],"sales")
        self.assertEqual(self.client.get(reverse("accounting:posting_center")).status_code,302)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("accounting:connections")).status_code,302)
