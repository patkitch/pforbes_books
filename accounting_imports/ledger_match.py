"""Link an existing posted manual journal without posting again."""
from datetime import timedelta
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.contrib import messages
from django.conf import settings
from accounting.models import JournalEntry, AuditEvent
from .models import ImportRow
from .posting import row_posted, bank_account
from .payment_matching import active_match, has_documents
from .woo_payouts import active_payout
from .stripe_payouts import active_stripe_payout
from .stripe_groups import active_group

def eligible(row):
    from accounting.period_controls import period_is_locked
    from .plaid_posting_guard import current
    from django.conf import settings
    return (not getattr(settings,"ACCOUNTING_HOSTED_READ_ONLY",False) and current(row) and not period_is_locked(row.transaction_date) and row.status in (ImportRow.PENDING, ImportRow.REVIEWED)
        and not row.batch.undone_at and not row_posted(row.pk)
        and not row.stripe_api_rehearsal_matches.filter(undone_at__isnull=True).exists()
        and not active_match(row.pk).exists() and not active_payout(row.pk)
        and not active_stripe_payout(row.pk) and not active_group(row.pk)
        and not has_documents(row)
        and not row.review_data.get("receipt")
        and row.review_data.get("classification") not in ("split","card_payment","transfer")
        and not row.batch.undone_at)

def candidates(row):
    a = bank_account(row)
    used_ids = {d.get("matched_journal") for d in ImportRow.objects.filter(status=ImportRow.POSTED).values_list("review_data",flat=True)}
    qs = JournalEntry.objects.filter(status="posted", reversed_by_entry__isnull=True,
        date__range=(row.transaction_date-timedelta(days=14),row.transaction_date+timedelta(days=14)),
        lines__account=a, source__in=("manual","manual_journal","manual_split","manual_owner","manual_movement","manual_sales_tax","sales_tax_sale","sales_tax"))
    from accounting.period_controls import period_is_locked
    result=[]
    for e in qs.distinct().prefetch_related("lines__account"):
        if period_is_locked(e.date) or e.pk in used_ids or hasattr(e,"reverses_entry"):
            continue
        lines=[l for l in e.lines.all() if l.account_id==a.pk]
        if len(lines)==1 and lines[0].debit-lines[0].credit==row.amount:
            if any(l.account.account_type in ("asset","liability") and l.account.number not in ("2007","2010") for l in e.lines.all() if l.account_id!=a.pk):
                continue
            result.append(e)
    return result

@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def match_existing(request, pk):
    row=get_object_or_404(ImportRow.objects.select_for_update(),pk=pk)
    if not eligible(row):
        return render(request,"accounting_imports/ledger_match.html",{"row":row,"error":"This source is not eligible for a single existing-entry match."},status=400)
    error=""
    try:
        options=candidates(row)
        if request.method=="POST":
            entry_id=int(request.POST.get("entry",""))
            if request.POST.get("confirm")!="yes":
                raise ValidationError("Explicit confirmation required.")
            entry=JournalEntry.objects.select_for_update().get(pk=entry_id)
            if not eligible(row) or entry.pk not in {e.pk for e in candidates(row)}:
                raise ValidationError("Entry no longer matches or has already been consumed.")
            from .plaid_posting_guard import assert_current
            assert_current(row,lock=True)
            row.review_data={**row.review_data,"matched_journal":entry.pk,"matched_by":request.user.pk,"matched_prior_status":row.status}
            row.status=ImportRow.POSTED
            row.save(update_fields=["review_data","status"])
            AuditEvent.objects.create(entry=entry,action="bank_source_matched",actor=request.user,note=f"Matched imported bank row #{row.pk}; no new journal.")
            return redirect("accounting:import_inbox")
    except (ValueError,JournalEntry.DoesNotExist,ValidationError) as exc:
        error="; ".join(exc.messages) if isinstance(exc,ValidationError) else "Select a valid existing journal entry."
        options=[]
        if eligible(row):
            try:
                options=candidates(row)
            except ValidationError:
                pass
    return render(request,"accounting_imports/ledger_match.html",{"row":row,"options":options,"error":error})


def undo_eligible(row, entry):
    from accounting.period_controls import period_is_locked
    from .posting import existing
    return (not getattr(settings,"ACCOUNTING_HOSTED_READ_ONLY",False)
        and row.status==ImportRow.POSTED and row.review_data.get("matched_journal")==entry.pk
        and not row.batch.undone_at and entry.status=="posted" and not entry.reversed_by_entry_id
        and not period_is_locked(row.transaction_date) and not period_is_locked(entry.date)
        and not existing("bank:"+str(row.pk))
        and not row.stripe_api_rehearsal_matches.filter(undone_at__isnull=True).exists()
        and not active_match(row.pk).exists() and not active_payout(row.pk)
        and not active_stripe_payout(row.pk) and not active_group(row.pk))


@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def undo_existing(request, pk):
    row=get_object_or_404(ImportRow.objects.select_for_update(),pk=pk)
    entry=get_object_or_404(JournalEntry.objects.select_for_update(),pk=row.review_data.get("matched_journal"))
    allowed=undo_eligible(row,entry)
    error=""
    if request.method=="POST":
        reason=request.POST.get("reason","").strip()
        if not allowed or request.POST.get("confirm")!="yes" or not reason or len(reason)>500:
            error="Undo requires an eligible match, explicit confirmation and a reason of up to 500 characters."
        else:
            data=dict(row.review_data)
            prior=data.pop("matched_prior_status",None)
            data.pop("matched_journal",None)
            data.pop("matched_by",None)
            # Legacy links lack a prior-status marker: return to pending for re-review.
            row.status=prior if prior in (ImportRow.PENDING,ImportRow.REVIEWED) else ImportRow.PENDING
            row.review_data=data
            row.save(update_fields=["status","review_data"])
            AuditEvent.objects.create(entry=entry,action="bank_source_unmatched",actor=request.user,
                note=f"Unmatched imported bank row #{row.pk}; original journal unchanged. Reason: {reason}")
            messages.success(request,"Bank match removed. Original journal unchanged.")
            return redirect("accounting:import_inbox")
    return render(request,"accounting_imports/ledger_unmatch.html",dict(row=row,entry=entry,allowed=allowed,error=error),status=400 if error else 200)
