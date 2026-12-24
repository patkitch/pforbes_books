"""Simple accounting posting lock independent of database schema.

ACCOUNTING_LOCK_THROUGH_DATE may be an ISO date string (YYYY-MM-DD) or
a datetime.date in Django settings. Later the admin interface can manage this
through a secured and audited workflow.
"""
from datetime import date

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError

# Local accounting foundation accepts 2026 activity for import testing.
# Deployment is not authorized by this branch-only change.
LEDGER_START = date(2026, 1, 1)


def ledger_start():
    """Explicit conversion boundary; working/report year does not change it."""
    value=getattr(settings,"ACCOUNTING_LEDGER_START",LEDGER_START)
    try:
        return value if isinstance(value,date) else date.fromisoformat(value)
    except (ValueError,TypeError) as exc:
        raise ImproperlyConfigured("ACCOUNTING_LEDGER_START must be an ISO date.") from exc


def ledger_start_message():
    day=ledger_start()
    return f"This ledger begins {day.strftime('%B')} {day.day}, {day.year}. Earlier activity is reference only."


def configured_cutoff():
    configured = getattr(settings, "ACCOUNTING_LOCK_THROUGH_DATE", None)
    if not configured: return None
    if isinstance(configured,date): return configured
    try: return date.fromisoformat(configured)
    except (ValueError,TypeError):
        raise ImproperlyConfigured("ACCOUNTING_LOCK_THROUGH_DATE must be YYYY-MM-DD or a date.")

def locked_through(*,lock=False):
    from django.apps import apps
    saved=None
    if apps.is_installed("accounting_profile"):
        from accounting_profile.models import PeriodControl
        qs=PeriodControl.objects
        if lock:
            obj,_=qs.select_for_update().get_or_create(pk=1)
        else:
            obj=qs.filter(pk=1).first()
        saved=obj.closed_through if obj else None
    return max((d for d in (configured_cutoff(),saved) if d),default=None)

def period_is_locked(transaction_date):
    cutoff=locked_through()
    return transaction_date<ledger_start() or (cutoff is not None and transaction_date<=cutoff)

def ensure_open_period(transaction_date,*,lock=False):
    if transaction_date<ledger_start():
        raise ValidationError(ledger_start_message())
    cutoff=locked_through(lock=lock)
    if cutoff is not None and transaction_date<=cutoff:
        raise ValidationError(f"Accounting period through {cutoff.isoformat()} is locked.")
