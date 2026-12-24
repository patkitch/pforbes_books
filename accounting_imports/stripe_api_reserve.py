"""Track verified retained Stripe funds within the 1030 clearing balance.

Holds and releases are not additional revenue or expense. No unverified
opening reserve is assumed; release of earlier funds requires reconciliation.
"""
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError
from .models import StripeAPIRehearsalMatch

ZERO=Decimal("0")


def movement(items):
    total=ZERO
    for i in items:
        category=i.get("category")
        if category not in ("hold","release"):
            continue
        gross,fee,net=(Decimal(str(i[k])) for k in ("gross","fee","net"))
        if not all(x.is_finite() for x in (gross,fee,net)) or fee!=ZERO or gross!=net or (category=="hold" and net>=ZERO) or (category=="release" and net<=ZERO):
            raise ValidationError("Invalid Stripe reserve movement.")
        total-=net
    return total


def reserve_enabled():
    return getattr(settings,"STRIPE_API_RESERVE_ENABLED",False)


def validate_reserve(payout,match,row,*,locked=False):
    change=movement(payout["items"])
    if change!=payout["held_change"]:
        raise ValidationError("Reserve movement does not agree with Stripe summary.")
    if not change:
        return change
    if not reserve_enabled():
        raise ValidationError("Non-offsetting reserves require separate accounting approval.")
    # The clearing account continues to hold the retained asset. Use only
    # already settled payout evidence, never a guessed opening reserve.
    from .posting import existing
    prior=StripeAPIRehearsalMatch.objects.filter(undone_at__isnull=True,bank_row__status="posted").exclude(pk=match.pk).select_related("bank_row").order_by("bank_row__transaction_date","pk")
    balance=ZERO
    for p in prior:
        delta=movement(p.snapshot.get("payout",{}).get("components",[]))
        if not delta: continue
        entry=existing("bank:"+str(p.bank_row_id))
        if not entry or entry.status!="posted" or entry.reversed_by_entry_id:
            raise ValidationError("Prior reserve settlement needs reconciliation.")
        if p.bank_row.transaction_date>row.transaction_date:
            raise ValidationError("Post reserve movements in chronological order.")
        balance+=delta
    if balance+change<ZERO:
        raise ValidationError("Reserve release exceeds verified retained funds; reconcile opening Stripe balance first.")
    return change
