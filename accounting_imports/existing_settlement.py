"""Explicit association of an already-recorded combined Woo sale/deposit."""
from collections import defaultdict
from decimal import Decimal
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.db import transaction
from accounting.models import JournalEntry, AuditEvent
from accounting_contacts.models import Receipt, TransactionParty
from accounting_contacts.services import link_contact
from .models import ExistingWooSettlement, ImportRow, WooOrderImport, WooPayoutMatch
from .woo_payouts import eligible_order, paid_date
from .woo_orders import create_reviewed_receipt

ZERO=Decimal("0")

def effective_lines(entry):
    amounts=defaultdict(lambda:ZERO)
    corrections=JournalEntry.objects.filter(source="category_correction",status="posted",reversed_by_entry__isnull=True,source_reference__in=[str(l.pk) for l in entry.lines.all()])
    for e in [entry,*corrections]:
        for l in e.lines.select_related("account"):
            amounts[l.account_id]+=l.debit-l.credit
    return {k:v for k,v in amounts.items() if v}

def candidate_entries(order,match):
    from .posting import existing, woo_revenue, account, INCOME, EXPENSE
    from .posting_views import default_mapping
    row=match.bank_row
    if not eligible_order(order) or match.undone_at or row.status!=ImportRow.PENDING or row.batch.undone_at or existing("woo:"+str(order.pk)) or existing("bank:"+str(row.pk)):
        return []
    if order.stripe_group_memberships.filter(group__undone_at__isnull=True).exists(): return []
    from .models import StripePayoutMatch,StripeGroupMatch
    if StripePayoutMatch.objects.filter(bank_row=row,undone_at__isnull=True).exists() or StripeGroupMatch.objects.filter(bank_row=row,undone_at__isnull=True).exists(): return []
    if match.gross!=order.total or match.net!=row.amount or match.gross-match.fee!=match.net or match.net<=0 or match.fee<0:
        return []
    receipt=Receipt.objects.filter(pk=order.receipt_id,source="woocommerce",source_reference="order:"+str(order.source_order_id)).first()
    cfg=default_mapping()
    # In-person classification requires verified receipt items.
    if "woocommerce in-person payments" in order.payment_method.casefold() and not receipt:
        return []
    try:
        rev=woo_revenue(order,receipt,cfg)
        fee=account(cfg.get("processor_fee"),EXPENSE) if match.fee else None
        ship=account(cfg.get("shipping_income"),INCOME) if order.shipping_total else None
        from .tax_review import verified_account
        tax=verified_account(order) if order.tax_total else None
    except ValidationError:
        return []
    expected=defaultdict(lambda:ZERO)
    expected[row.account_id]+=match.net
    expected[rev.pk]-=order.total-order.shipping_total-order.tax_total
    for a,value in ((fee,match.fee),(ship,-order.shipping_total),(tax,-order.tax_total)):
        if a: expected[a.pk]+=value
    expected={k:v for k,v in expected.items() if v}
    used={d.get("matched_journal") for d in ImportRow.objects.filter(status=ImportRow.POSTED).values_list("review_data",flat=True)}
    used.update(ExistingWooSettlement.objects.values_list("journal_entry_id",flat=True))
    qs=JournalEntry.objects.filter(status="posted",reversed_by_entry__isnull=True,
        source__in=("manual","manual_journal","manual_split","manual_sales_tax","sales_tax_sale"),
        date__range=(paid_date(order)-timedelta(days=1),row.transaction_date),
        lines__account_id=row.account_id).distinct().exclude(pk__in=[x for x in used if x])
    result=[]
    for e in qs:
        if effective_lines(e)!=expected: continue
        party=TransactionParty.objects.filter(journal_entry_id=e.pk).first()
        if party and (party.vendor_id or (receipt and party.customer_id!=receipt.customer_id)): continue
        if receipt and receipt.journal_entry_id and receipt.journal_entry_id!=e.pk: continue
        if Receipt.objects.filter(journal_entry_id=e.pk,receipt_type="sale").exclude(pk=order.receipt_id).exists(): continue
        result.append(e)
    return result

@transaction.atomic
def associate(order,match,entry_id,actor):
    order=WooOrderImport.objects.select_for_update().get(pk=order.pk)
    match=WooPayoutMatch.objects.select_for_update().get(pk=match.pk,order=order)
    row=ImportRow.objects.select_for_update().get(pk=match.bank_row_id)
    match.bank_row=row
    entry=JournalEntry.objects.select_for_update().get(pk=entry_id)
    if entry.pk not in {e.pk for e in candidate_entries(order,match)}:
        raise ValidationError("Journal no longer matches every sale, tax, fee and bank amount. Nothing linked.")
    if order.review_status==WooOrderImport.PENDING:
        create_reviewed_receipt(order)
        order.refresh_from_db()
    receipt=Receipt.objects.select_for_update().filter(pk=order.receipt_id,source="woocommerce",source_reference="order:"+str(order.source_order_id)).first()
    if not receipt: raise ValidationError("Verified order receipt is unavailable.")
    if receipt.amount!=order.total or not receipt.customer or not receipt.customer.is_active or receipt.journal_entry_id not in (None,entry.pk):
        raise ValidationError("Receipt or customer conflict.")
    party=TransactionParty.objects.filter(journal_entry_id=entry.pk).first()
    if party and party.customer_id!=receipt.customer_id:
        raise ValidationError("Existing customer differs; resolve the contact link first.")
    if not party: link_contact(entry,customer=receipt.customer,actor=actor)
    ExistingWooSettlement.objects.create(order=order,payout=match,bank_row=row,journal_entry_id=entry.pk,created_by=actor)
    receipt.journal_entry_id=entry.pk
    receipt.save(update_fields=["journal_entry_id"])
    row.review_data={**row.review_data,"matched_journal":entry.pk,"matched_by":actor.pk}
    row.status=ImportRow.POSTED
    row.save(update_fields=["review_data","status"])
    AuditEvent.objects.create(entry=entry,actor=actor,action="bank_source_matched",note=f"Woo order #{order.source_order_id} and bank row #{row.pk} linked to existing combined sale/deposit; no new journal.")
    return entry
