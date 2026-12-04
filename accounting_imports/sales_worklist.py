"""Read-only sales worklist. Approval still uses the shared posting engine."""
from django.core.exceptions import ValidationError
from .models import WooOrderImport,StripePaymentImport,StripeAdjustment,ImportRow
from .posting import existing,row_posted
from .woo_payouts import eligible_order
from .stripe_imports import classify
from .tax_review import verified_account

def worklist():
    from .posting_views import candidates
    ready={key for key,day,label,amount in candidates()}
    rows=[]
    for o in WooOrderImport.objects.all():
        if not eligible_order(o) or existing("woo:"+str(o.pk)): continue
        key="woo:"+str(o.pk)
        payout=o.payout_matches.filter(undone_at__isnull=True).first()
        member=o.stripe_group_memberships.filter(group__undone_at__isnull=True).first()
        bank=payout.bank_row if payout else member.group.bank_row if member else None
        status="Awaiting payout"
        allowed=False
        if o.tax_total:
            try: verified_account(o)
            except ValidationError: status="Verify sales tax"
        if bank and status!="Verify sales tax":
            from .existing_settlement import candidate_entries
            if payout and candidate_entries(o,payout): status="Match existing journal"
            else:
                status="Payout matched — review and approve"
                allowed=key in ready
        rows.append(dict(key=key,day=o.order_date,label=f"Woo #{o.source_order_id} {o.customer_name}",amount=o.total,status=status,allowed=allowed,woo=o.pk,bank=bank.pk if bank else None))
    from .stripe_api_staging import approved_direct_sale, eligible_direct_draft
    for p in StripePaymentImport.objects.all():
        api=bool(p.source_details.get("api_preview_only"))
        if (not eligible_direct_draft(p) if api else classify(p)[0]!="Possible direct sale — review required") or p.review_data.get("state")=="excluded" or existing("stripe:"+str(p.pk)): continue
        key="stripe:"+str(p.pk)
        reviewed=approved_direct_sale(p) if api else p.review_data.get("state")=="reviewed"
        match=p.payout_matches.filter(undone_at__isnull=True).first()
        member=p.group_memberships.filter(group__undone_at__isnull=True).first()
        bank=match.bank_row if match else member.group.bank_row if member else None
        allowed=reviewed and (api or bool(bank)) and key in ready
        status="Review direct sale" if not reviewed else "Payout matched — review and approve" if bank else "Awaiting payout"
        if api: status="Approved receipt — ready for sale posting" if allowed else "API sale — review / approve receipt" if not p.review_data.get("receipt_id") else "API sale posting locked"
        rows.append(dict(key=key,day=p.created_utc.date(),label=p.customer_name or p.charge_id,amount=p.gross,status=status,allowed=allowed,stripe=p.pk,group=member.group.payout_id if member else ""))
    for a in StripeAdjustment.objects.filter(voided_at__isnull=True):
        key="adjustment:"+str(a.pk)
        if key in ready: rows.append(dict(key=key,day=a.day,label=a.get_kind_display()+" "+a.balance_id,amount=a.net,status="Review adjustment evidence",allowed=True,adjustment=True))
    return sorted(rows,key=lambda x:(x["day"],x["key"]),reverse=True)
