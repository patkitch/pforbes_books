"""Conservative calendar retention for verified scheduled accounting archives."""
from datetime import timedelta
from zoneinfo import ZoneInfo

LOCAL = ZoneInfo("America/Chicago")

def retention_plan(rows, today):
    """Return scheduled keys eligible for deletion; preserve manual/unknown/unverified."""
    eligible = [r for r in rows if r.get("kind") == "scheduled" and r["verified"]
                and r["created"].astimezone(LOCAL).date() <= today]
    eligible.sort(key=lambda r: (r["created"], r["key"]), reverse=True)
    keep = set()
    weeks = set()
    months = set()
    monday = today - timedelta(days=today.weekday())
    month_index = today.year * 12 + today.month
    for row in eligible:
        day = row["created"].astimezone(LOCAL).date()
        week = day - timedelta(days=day.weekday())
        month = day.year * 12 + day.month
        if (today-day).days < 7:
            keep.add(row["key"])
        if 0 <= (monday-week).days < 28 and week not in weeks:
            weeks.add(week)
            keep.add(row["key"])
        if 0 <= month_index-month < 12 and month not in months:
            months.add(month)
            keep.add(row["key"])
    # Always retain newest verified scheduled copy even after a long outage.
    if eligible:
        keep.add(eligible[0]["key"])
    return [r["key"] for r in eligible if r["key"] not in keep]
