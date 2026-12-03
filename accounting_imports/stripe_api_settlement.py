"""Post a confirmed API payout only after each constituent sale is in the ledger."""
from decimal import Decimal
from datetime import datetime
from zoneinfo import ZoneInfo
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from .models import StripeAPIRehearsalMatch, StripePaymentImport, WooOrderImport
from .stripe_api_rehearsal_match import payout_snapshot, bank_snapshot
from .stripe_payout_preview import preview_payout
from .stripe_api_client import StripeReadError
from .stripe_api_staging import associated_payments
from .plaid_posting_guard import assert_current

ZERO=Decimal("0")


def settlement_plan(pk,cfg,locked=False):
    from .posting import Plan, account, clearing, existing, row_posted, fail
    from .stripe_api_staging import REHEARSAL_START
    from accounting.period_controls import ensure_open_period
    from .models import ImportRow
    from accounting.import_preview import eligible_import_accounts
    from .payment_matching import active_match, has_documents
    from .woo_payouts import active_payout
    from .stripe_payouts import active_stripe_payout
    from .stripe_groups import active_group
    if not getattr(settings,"STRIPE_API_SETTLEMENT_ENABLED",False):
        fail("API payout posting is locked.")
    match=StripeAPIRehearsalMatch.objects.filter(pk=pk,undone_at__isnull=True).first()
    if not match: fail("Confirmed payout match unavailable.")
    rows=ImportRow.objects.select_for_update() if locked else ImportRow.objects
    row=rows.get(pk=match.bank_row_id)
    if locked: match=StripeAPIRehearsalMatch.objects.select_for_update().get(pk=pk)
    if match.undone_at or row.status!=ImportRow.PENDING or row.batch.undone_at or row_posted(row.pk):
        fail("Deposit already consumed or match undone.")
    assert_current(row,lock=locked)
    if active_match(row.pk).exists() or active_payout(row.pk) or active_stripe_payout(row.pk) or active_group(row.pk) or has_documents(row):
        fail("Deposit belongs to another workflow.")
    if row.batch.account_id!=row.account_id or not eligible_import_accounts().filter(pk=row.account_id,account_type="asset",children__isnull=True).exists():
        fail("Select a valid bank account.")
    try:
        payout=preview_payout(match.payout_id)
        payout["arrival"]=datetime.fromtimestamp(payout["arrival_date"],ZoneInfo("America/Chicago")).date()
    except (StripeReadError,ValueError,TypeError,KeyError,OverflowError,OSError) as exc:
        raise ValidationError("Unable to verify current payout evidence.") from exc
    if match.snapshot!={"payout":payout_snapshot(payout),"bank":bank_snapshot(row)}:
        fail("Payout or bank evidence changed; review again.")
    if row.transaction_date<REHEARSAL_START or payout["arrival"]<REHEARSAL_START:
        fail("Historical payouts are preview only.")
    ensure_open_period(row.transaction_date,lock=locked)
    adjustments_enabled=getattr(settings,"STRIPE_API_ADJUSTMENTS_ENABLED",False)
    if (payout["has_other"] and not adjustments_enabled) or row.amount!=payout["amount"]:
        fail("Other adjustments require separate accounting.")
    from .stripe_api_reserve import validate_reserve
    reserve_change=validate_reserve(payout,match,row,locked=locked)
    clear=clearing(cfg,"Stripe")
    seen=set()
    total=ZERO
    for item in payout["items"]:
        if item["category"]=="adjustment":
            from .models import StripeAdjustment
            from .stripe_api_adjustments import verify_adjustment
            a=StripeAdjustment.objects.filter(balance_id=item["id"],payout_id=match.payout_id,voided_at__isnull=True).first()
            if not a or (a.amount,a.fee,a.net)!=(item["gross"],item["fee"],item["net"]): fail("Review each payout adjustment first.")
            verify_adjustment(a)
            entry=existing("adjustment:"+str(a.pk))
            if not entry or entry.status!="posted" or entry.reversed_by_entry_id or entry.date>row.transaction_date or entry.pk in seen: fail("Post each verified adjustment first.")
            if sum((l.debit-l.credit for l in entry.lines.filter(account=clear)),ZERO)!=item["net"]: fail("Adjustment clearing amount differs.")
            seen.add(entry.pk)
            total+=item["net"]
            continue
        if not item["charge"]: continue
        payments=StripePaymentImport.objects.select_for_update() if locked else StripePaymentImport.objects
        payment=payments.filter(charge_id=item["source"]).first()
        if not payment or payment.gross!=item["gross"] or payment.fee!=item["fee"] or payment.refunded:
            fail("Stage and verify every constituent payment first.")
        from django.db.models import Q
        refs=Q(payment_reference=payment.charge_id)
        if payment.source_details.get("payment_intent"):
            refs|=Q(payment_reference=payment.source_details["payment_intent"])
        if payment.woo_order_number:
            refs|=Q(source_order_id=payment.woo_order_number)
        orders=list(WooOrderImport.objects.filter(refs)[:2])
        if len(orders)>1: fail("Ambiguous WooCommerce association.")
        direct=existing("stripe:"+str(payment.pk))
        if orders:
            if direct or associated_payments(orders[0]).count()!=1:
                fail("Conflicting direct and website sale evidence.")
            entry=existing("woo:"+str(orders[0].pk))
        else:
            entry=direct
        if entry and locked:
            from accounting.models import JournalEntry
            entry=JournalEntry.objects.select_for_update().get(pk=entry.pk)
        if not entry or entry.status!="posted" or entry.reversed_by_entry_id or entry.date>row.transaction_date or entry.pk in seen:
            fail("Post each unique constituent sale before settling the deposit.")
        if sum((l.debit-l.credit for l in entry.lines.filter(account=clear)),ZERO)!=item["net"]:
            fail("Sale clearing amount differs from payout component.")
        seen.add(entry.pk)
        total+=item["net"]
        # A charge cannot be settled twice through two confirmed API payouts.
        for prior in StripeAPIRehearsalMatch.objects.filter(undone_at__isnull=True).exclude(pk=match.pk):
            if row_posted(prior.bank_row_id) and any(x.get("source")==item["source"] for x in prior.snapshot.get("payout",{}).get("components",[])):
                fail("Charge already settled in another API payout.")
        if payment.payout_id and payment.payout_id!=match.payout_id:
            fail("Payment belongs to a different payout.")
        if payment.payout_matches.filter(undone_at__isnull=True).exists() or payment.group_memberships.filter(group__undone_at__isnull=True).exists():
            fail("Payment already belongs to a legacy payout match.")
        if orders and (orders[0].payout_matches.filter(undone_at__isnull=True).exists() or orders[0].stripe_group_memberships.filter(group__undone_at__isnull=True).exists()):
            fail("Website order already belongs to a legacy payout match.")
    if (not seen and not reserve_change<ZERO) or total-reserve_change!=row.amount: fail("Constituent sales and retained funds do not balance to bank deposit.")
    plan=Plan("bank:"+str(row.pk),row.transaction_date,"Stripe API payout "+match.payout_id,rows=[row],memo="Confirmed Stripe payout membership "+match.payout_id)
    plan.line(account(row.account_id,("asset",)),row.amount)
    plan.line(clear,-row.amount)
    return plan.check()
