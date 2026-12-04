from datetime import date, datetime, timedelta, timezone
from django.test import SimpleTestCase
from .backup_retention import retention_plan

class BackupRetentionTests(SimpleTestCase):
    def row(self, day, kind="scheduled", verified=True, suffix=""):
        return dict(key=day.isoformat()+suffix, created=datetime(day.year,day.month,day.day,12,tzinfo=timezone.utc),kind=kind,verified=verified)

    def test_calendar_tiers(self):
        today=date(2026,12,3)
        rows=[self.row(today-timedelta(days=i)) for i in range(400)]
        deleted=set(retention_plan(rows,today))
        kept={r["key"] for r in rows}-deleted
        for i in range(7):
            self.assertIn((today-timedelta(days=i)).isoformat(),kept)
        self.assertIn("2026-11-22",kept)
        self.assertIn("2026-11-15",kept)
        self.assertIn("2026-10-31",kept)
        self.assertIn("2026-01-31",kept)
        self.assertIn("2025-12-31",deleted)
        self.assertLessEqual(len(kept),23)

    def test_manual_unknown_unverified_and_future_preserved(self):
        today=date(2026,12,3)
        rows=[self.row(today),self.row(date(2020,1,1),"manual"),
              self.row(date(2020,1,2),"unknown"),self.row(date(2020,1,3),verified=False),
              self.row(date(2027,1,1))]
        self.assertEqual(retention_plan(rows,today),[])

    def test_outage_keeps_newest(self):
        rows=[self.row(date(2020,1,1)),self.row(date(2020,1,2))]
        self.assertEqual(retention_plan(rows,date(2026,12,3)),["2020-01-01"])

    def test_empty(self):
        self.assertEqual(retention_plan([],date(2026,12,3)),[])
