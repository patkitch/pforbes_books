"""Regression tests for hosted backup retention; no live database or Spaces access."""
from datetime import date, datetime, timezone
from unittest.mock import patch
from django.test import SimpleTestCase
from accounting.backup_retention import retention_plan
from accounting.database_backup import apply_retention, BackupError, PREFIX, DATABASE

def row(day, suffix, kind="scheduled", verified=True):
    stamp = datetime.fromisoformat(day + "T12:00:00+00:00")
    key = PREFIX + DATABASE + "-" + stamp.strftime("%Y%m%dT%H%M%SZ") + "-" + suffix.zfill(12) + ".backup"
    return dict(key=key, created=stamp, kind=kind, verified=verified)

class HostedRetentionSafetyTests(SimpleTestCase):
    def setUp(self):
        self.today = date(2026, 12, 3)
        self.new = row("2026-12-03", "1")
        self.old = row("2024-01-01", "2")

    def test_protected_archives(self):
        protected = [row("2024-01-01", "3", "manual"),
                     row("2024-01-01", "4", "unknown"),
                     row("2024-01-01", "5", verified=False),
                     row("2027-01-01", "6")]
        self.assertEqual(retention_plan([self.new, self.old] + protected, self.today), [self.old["key"]])

    def test_newest_survives_long_outage(self):
        self.assertEqual(retention_plan([self.old], self.today), [])

    def test_calendar_tiers(self):
        daily = row("2026-11-27", "3")
        weekly = row("2026-11-18", "4")
        monthly = row("2026-06-20", "5")
        redundant = row("2026-06-19", "6")
        self.assertEqual(retention_plan([self.new, daily, weekly, monthly, redundant], self.today), [redundant["key"]])

    @patch("accounting.database_backup.storage")
    @patch("accounting.database_backup.list_backups")
    @patch("accounting.database_backup.timezone.now")
    def test_preview_never_deletes(self, now, listing, storage):
        now.return_value = self.new["created"]
        listing.return_value = [self.new, self.old]
        with patch.dict("os.environ", {"ACCOUNTING_BACKUP_RETENTION_ENABLED": "no"}):
            apply_retention(self.new["key"])
        listing.assert_called_once_with(limit=None)
        storage.assert_not_called()

    @patch("accounting.database_backup.storage")
    @patch("accounting.database_backup.list_backups")
    def test_unverified_new_backup_blocks_cleanup(self, listing, storage):
        listing.return_value = [dict(self.new, verified=False), self.old]
        with patch.dict("os.environ", {"ACCOUNTING_BACKUP_RETENTION_ENABLED": "yes"}):
            with self.assertRaises(BackupError):
                apply_retention(self.new["key"])
        storage.assert_not_called()

    @patch("accounting.database_backup.storage")
    @patch("accounting.database_backup.list_backups")
    @patch("accounting.database_backup.timezone.now")
    def test_changed_classification_blocks_deletion(self, now, listing, storage):
        now.return_value = self.new["created"]
        listing.return_value = [self.new, self.old]
        client = storage.return_value
        client.head_object.return_value = {"Metadata": {"database": DATABASE, "kind": "manual"}}
        with patch.dict("os.environ", {"ACCOUNTING_BACKUP_RETENTION_ENABLED": "yes"}):
            with self.assertRaises(BackupError):
                apply_retention(self.new["key"])
        client.delete_object.assert_not_called()
