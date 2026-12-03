"""Scheduled backup history tests: no real database or Spaces requests."""
import json
from datetime import datetime, timezone
from unittest.mock import patch, Mock
from django.test import SimpleTestCase
from django.core.management import call_command
from django.core.management.base import CommandError
from accounting.backup_run_history import record_run, list_runs

class BackupRunHistoryTests(SimpleTestCase):
    @patch("accounting.backup_run_history.storage")
    def test_verified_run_is_private_and_sanitized(self, storage):
        started = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
        self.assertTrue(record_run(started, "verified", "accounting-backups/example.backup"))
        kwargs = storage.return_value.put_object.call_args.kwargs
        self.assertEqual(kwargs["ACL"], "private")
        self.assertTrue(kwargs["Key"].startswith("accounting-backup-runs/"))
        event = json.loads(kwargs["Body"])
        self.assertEqual(set(event), {"started", "finished", "status", "archive"})
        self.assertEqual(event["status"], "verified")
        self.assertEqual(event["archive"], "accounting-backups/example.backup")

    @patch("accounting.backup_run_history.storage", side_effect=RuntimeError("unavailable"))
    def test_storage_failure_reports_unsaved_history(self, storage):
        with self.assertLogs("accounting.backup_run_history", level="ERROR"):
            self.assertFalse(record_run(datetime.now(timezone.utc), "failed"))

    @patch("accounting.backup_run_history.storage")
    def test_failed_run_has_no_archive(self, storage):
        self.assertTrue(record_run(datetime.now(timezone.utc), "failed", "do-not-record"))
        event = json.loads(storage.return_value.put_object.call_args.kwargs["Body"])
        self.assertEqual(event["archive"], "")

    @patch("accounting.backup_run_history.storage")
    def test_list_runs_closes_stream(self, storage):
        client = storage.return_value
        client.get_paginator.return_value.paginate.return_value = [{"Contents": [
            {"Key": "accounting-backup-runs/test.json", "Size": 100, "LastModified": datetime.now(timezone.utc)}
        ]}]
        body = Mock()
        body.read.return_value = b'{"status":"verified","archive":"example"}'
        client.get_object.return_value = {"Body": body}
        self.assertEqual(list_runs()[0]["status"], "verified")
        body.close.assert_called_once()

class ScheduledBackupHistoryCommandTests(SimpleTestCase):
    @patch("accounting.management.commands.backup_accounting_database.record_run", return_value=True)
    @patch("accounting.management.commands.backup_accounting_database.create_backup", return_value=None)
    def test_skipped_run_is_recorded(self, create, record):
        call_command("backup_accounting_database", daily=True)
        self.assertEqual(record.call_args.args[1:], ("skipped", ""))

    @patch("accounting.management.commands.backup_accounting_database.record_run", return_value=True)
    @patch("accounting.management.commands.backup_accounting_database.create_backup", side_effect=RuntimeError("test failure"))
    def test_failed_run_is_recorded_without_suppressing_command_failure(self, create, record):
        with self.assertRaises(CommandError):
            call_command("backup_accounting_database", daily=True)
        self.assertEqual(record.call_args.args[1:], ("failed",))

    @patch("accounting.management.commands.backup_accounting_database.record_run", return_value=True)
    @patch("accounting.management.commands.backup_accounting_database.create_backup", return_value="example.backup")
    def test_verified_run_is_recorded(self, create, record):
        call_command("backup_accounting_database", daily=True)
        self.assertEqual(record.call_args.args[1:], ("verified", "example.backup"))
