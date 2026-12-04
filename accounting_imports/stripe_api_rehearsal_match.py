"""Reversible rehearsal evidence only. Disabled until cross-workflow guards are verified."""
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction, IntegrityError
from django.utils import timezone
from .models import ImportRow, StripeAPIRehearsalMatch
from .stripe_api_staging import import_start
from .stripe_payout_preview import preview_payout
from .stripe_bank_candidates import bank_candidates
from .plaid_posting_guard import assert_current
from .posting import row_posted

LOCAL = ZoneInfo("America/Chicago")


def payout_snapshot(payout):
    return {
        "payout_id": payout["id"], "arrival": payout["arrival"].isoformat(),
        "amount": str(payout["amount"]),
        "components": sorted([
            {k: str(i[k]) for k in ("id","source","kind","category","gross","fee","net")}
            for i in payout["items"]
        ], key=lambda i:i["id"]),
    }


def bank_snapshot(row):
    return {"id":row.pk,"account_id":row.account_id,"date":row.transaction_date.isoformat(),
            "amount":format(Decimal(row.amount),".2f"),"description":row.description,"fingerprint":row.fingerprint,
            "source_format":row.source_details.get("source_format","")}


def require_enabled(actor):
    if not actor.is_authenticated or not actor.is_active or not actor.is_staff:
        raise ValidationError("Staff authorization required.")
    if not getattr(settings,"STRIPE_API_REHEARSAL_MATCH_ENABLED",False):
        raise ValidationError("Rehearsal matching is disabled.")


def confirm_match(payout_id, bank_id, expected, actor, *, confirmed=False):
    require_enabled(actor)
    if not confirmed:
        raise ValidationError("Confirm the payout and destination bank account.")
    # Network retrieval before acquiring database locks.
    payout = preview_payout(payout_id)
    payout["arrival"] = datetime.fromtimestamp(payout["arrival_date"],LOCAL).date()
    snapshot = payout_snapshot(payout)
    if payout["arrival"] < import_start():
        raise ValidationError("Historical payouts are preview only.")
    from .stripe_api_reserve import reserve_enabled, movement
    if (payout["has_other"] and not getattr(settings,"STRIPE_API_ADJUSTMENTS_ENABLED",False)) or (payout["held_change"] != 0 and not reserve_enabled()):
        raise ValidationError("Non-offsetting reserve movements or other adjustments require separate review.")
    if movement(payout["items"])!=payout["held_change"]:
        raise ValidationError("Reserve summary disagrees with components.")
    if not any(i["charge"] for i in payout["items"]) and not (reserve_enabled() and payout["held_change"]<0):
        raise ValidationError("No eligible sale components.")
    try:
        with transaction.atomic():
            row = ImportRow.objects.select_for_update().get(pk=bank_id)
            if row.transaction_date < import_start():
                raise ValidationError("Historical deposits are preview only.")
            assert_current(row,lock=True)
            evidence = {"payout":snapshot,"bank":bank_snapshot(row)}
            if evidence != expected:
                raise ValidationError("Evidence changed. Refresh the preview.")
            if StripeAPIRehearsalMatch.objects.filter(undone_at__isnull=True,payout_id=payout_id).exists() or StripeAPIRehearsalMatch.objects.filter(undone_at__isnull=True,bank_row=row).exists():
                raise ValidationError("Payout or deposit already matched.")
            if row.pk not in {c["id"] for c in bank_candidates(payout)}:
                raise ValidationError("Bank deposit is no longer eligible.")
            return StripeAPIRehearsalMatch.objects.create(payout_id=payout_id,bank_row=row,snapshot=evidence,created_by=actor)
    except ImportRow.DoesNotExist as exc:
        raise ValidationError("Bank deposit not found.") from exc
    except IntegrityError as exc:
        raise ValidationError("A competing match exists. Refresh the preview.") from exc


@transaction.atomic
def undo_match(match_id, actor, reason, *, confirmed=False):
    require_enabled(actor)
    reason = reason.strip()
    if not confirmed or not reason or len(reason)>500:
        raise ValidationError("Confirm undo and enter a reason.")
    match = StripeAPIRehearsalMatch.objects.filter(pk=match_id).first()
    if not match:
        raise ValidationError("Match not found.")
    row = ImportRow.objects.select_for_update().get(pk=match.bank_row_id)
    match = StripeAPIRehearsalMatch.objects.select_for_update().get(pk=match_id)
    if match.undone_at or row_posted(row.pk):
        raise ValidationError("Match already undone or deposit posted.")
    match.undone_at = timezone.now()
    match.undone_by = actor
    match.undo_reason = reason
    match.save(update_fields=["undone_at","undone_by","undo_reason"])
    return match
