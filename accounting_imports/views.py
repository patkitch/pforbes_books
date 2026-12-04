"""Staff-only staged CSV inbox. No approval or journal posting yet."""
from collections import Counter
from hashlib import sha256

from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.db.models import Count, Q
from django.core.paginator import Paginator
from django.urls import reverse
from urllib.parse import urlencode
from accounting_contacts.models import Vendor, Receipt
from django.utils import timezone
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounting.import_preview import ImportPreviewForm, parse_csv_preview, validate_statement_account
from accounting.models import Account
from .models import ImportBatch, ImportRow, CardPaymentMatch, WooPayoutMatch
from .payment_matching import active_match
from .woo_payouts import active_payout
from .stripe_payouts import active_stripe_payout
from .models import StripePayoutMatch


def _fingerprint(row):
    value = "|".join((
        row["date"].isoformat(),
        row["description"].strip().casefold(),
        f'{row["amount"]:.2f}',
    ))
    if row.get("source_format") == "boa_card" and row.get("reference"):
        value += "|boa_card|" + row["reference"]
    return sha256(value.encode("utf-8")).hexdigest()


@transaction.atomic
def stage_rows(account, filename, rows, actor=None):
    """Deduplicate per account while retaining legitimate identical rows in one statement."""
    Account.objects.select_for_update().get(pk=account.pk)
    from .models import PlaidProductionDecision
    if PlaidProductionDecision.objects.filter(source__account__ledger_account_id=account.pk,action="accept").exists():
        raise ValueError("Plaid imports already exist for this account. CSV overlap must be reviewed before further CSV uploads.")
    summary=dict(getattr(rows,"summary",{}))
    if summary and getattr(rows,"statement_period",None):
        summary.update(rows.statement_period)
    batch = ImportBatch.objects.create(
        account_id=account.pk, filename=filename[:255], created_by=actor,
        statement_summary=summary,
    )
    occurrences = Counter()
    added = skipped = 0
    for row in rows:
        fingerprint = _fingerprint(row)
        occurrences[fingerprint] += 1
        _, created = ImportRow.objects.get_or_create(
            account_id=account.pk,
            fingerprint=fingerprint,
            occurrence=occurrences[fingerprint],
            defaults={
                "batch": batch,
                "transaction_date": row["date"],
                "description": row["description"],
                "amount": row["amount"],
                "source_details": {k: row[k] for k in ("reference", "merchant_address", "running_balance", "source_format") if k in row},
            },
        )
        if created:
            added += 1
        else:
            skipped += 1
    if summary and getattr(rows,"statement_period",None):
        summary["row_keys"]=[[fp,i] for fp,n in sorted(occurrences.items()) for i in range(1,n+1)]
        batch.statement_summary=summary
        batch.save(update_fields=["statement_summary"])
    return batch, added, skipped


def bank_upload(request):
    form = ImportPreviewForm(request.POST or None, request.FILES or None)
    result = None
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        try:
            rows = parse_csv_preview(upload.read())
            validate_statement_account(form.cleaned_data["account"], upload.name, rows)
        except ValueError as exc:
            form.add_error("file", str(exc))
        else:
            selected = form.cleaned_data["account"]
            other_ids = set(ImportRow.objects.filter(
                fingerprint__in={_fingerprint(row) for row in rows}
            ).exclude(account_id=selected.pk).values_list("account_id", flat=True))
            warning = ", ".join(str(a) for a in Account.objects.filter(pk__in=other_ids))
            if other_ids and not warning:
                warning = "another financial account"
            try:
                _, added, skipped = stage_rows(
                    form.cleaned_data["account"], upload.name, rows, request.user
                )
            except ValueError as exc:
                form.add_error("file",str(exc))
                return form,None
            result = {"added": added, "skipped": skipped, "summary": getattr(rows, "summary", {}), "cross_account_warning": warning}
            form = ImportPreviewForm()
    return form, result


@staff_member_required(login_url="/admin/login/")
def inbox(request):
    form, result = bank_upload(request)
    from accounting.import_preview import eligible_import_accounts
    accounts = (eligible_import_accounts() | Account.objects.filter(pk__in=ImportRow.objects.values("account_id"))).distinct().order_by("number")
    names = {account.pk: str(account) for account in accounts}
    queryset = ImportRow.objects.select_related("batch")
    account_filter = request.GET.get("account_filter", "")
    status_filter = request.GET.get("status_filter", "")
    if account_filter.isdecimal() and len(account_filter) <= 18:
        queryset = queryset.filter(account_id=int(account_filter))
    search = request.GET.get("search","").strip()[:200]
    if search:
        queryset = queryset.filter(Q(description__icontains=search)|Q(review_data__memo__icontains=search))
    from django.utils.dateparse import parse_date
    date_from=request.GET.get("date_from","")[:10]
    date_to=request.GET.get("date_to","")[:10]
    try:
        start=parse_date(date_from) if date_from else None
        end=parse_date(date_to) if date_to else None
    except ValueError:
        start=end=None
    if start: queryset=queryset.filter(transaction_date__gte=start)
    if end: queryset=queryset.filter(transaction_date__lte=end)
    tab = request.GET.get("tab", "review")
    if tab not in ("review", "excluded", "posted", "sales"):
        tab = "review"
    if request.method == "POST":
        tab = "review"
    counts = dict(queryset.values("status").annotate(total=Count("pk")).values_list("status", "total"))
    from .sales_worklist import worklist
    sales=worklist()
    tabs = [
        {"key": "review", "label": "To Review", "count": counts.get("pending", 0) + counts.get("reviewed", 0)},
        {"key":"sales","label":"Sales & Payouts","count":len(sales)},
        {"key": "excluded", "label": "Excluded", "count": counts.get("excluded", 0)},
        {"key": "posted", "label": "Posted", "count": counts.get("posted", 0)},
    ]
    if tab == "review":
        queryset = queryset.filter(status__in=(ImportRow.PENDING, ImportRow.REVIEWED))
        if status_filter in (ImportRow.PENDING, ImportRow.REVIEWED):
            queryset = queryset.filter(status=status_filter)
    elif tab == "sales":
        queryset=queryset.none()
    elif tab == "excluded":
        queryset = queryset.filter(status=ImportRow.EXCLUDED)
        status_filter = ""
    else:
        queryset = queryset.filter(status=ImportRow.POSTED)
        status_filter = ""
    page = Paginator(queryset.order_by("-transaction_date", "-pk"), 50).get_page(request.GET.get("page"))
    items = list(page.object_list)
    vendors = Vendor.objects.in_bulk({i.review_data["vendor"] for i in items if i.review_data.get("vendor")})
    categories = Account.objects.in_bulk({i.review_data["category"] for i in items if i.review_data.get("category")})
    document_counts = Counter()
    for reference in Receipt.objects.filter(source="bank_document").values_list("source_reference", flat=True):
        prefix = reference.split(":", 1)[0]
        if prefix.isdecimal():
            document_counts[int(prefix)] += 1
    matched_ids = set()
    for bank_id, card_id in CardPaymentMatch.objects.filter(undone_at__isnull=True).values_list('bank_row_id','card_row_id'):
        matched_ids.update((bank_id,card_id))
    payouts = dict(WooPayoutMatch.objects.filter(undone_at__isnull=True, bank_row_id__in=[i.pk for i in items]).values_list('bank_row_id','order_id'))
    stripe_payouts = dict(StripePayoutMatch.objects.filter(undone_at__isnull=True, bank_row_id__in=[i.pk for i in items]).values_list('bank_row_id','payment_id'))
    from .models import StripeGroupMatch
    groups=dict(StripeGroupMatch.objects.filter(undone_at__isnull=True,bank_row_id__in=[i.pk for i in items]).values_list('bank_row_id','payout_id'))
    from .posting_views import candidates
    post_sources = candidates()
    ready_keys = {key for key,day,label,amount in post_sources}
    from .merchant_recognition import suggest,payment_warning
    from .inline_views import quick_allowed
    from .ledger_match import eligible as match_eligible
    for item in items:
        item.payment_warning=payment_warning(item)
        item.can_exclude=exclusion_allowed(item)
        item.quick_expense = tab=="review" and quick_allowed(item)
        item.can_match_existing = tab=="review" and match_eligible(item)
        item.quick_initial,item.suggestion = (item.review_data,"") if item.review_data else suggest(item) if item.quick_expense else ({}, "")
        item.post_key = next((key for key in ("bank:"+str(item.pk), "payout:"+str(item.pk)) if key in ready_keys), "")
        api_match = item.stripe_api_rehearsal_matches.filter(undone_at__isnull=True).first()
        item.api_rehearsal_matched = bool(api_match)
        if api_match and "api_payout:"+str(api_match.pk) in ready_keys:
            item.post_key = "api_payout:"+str(api_match.pk)
        item.stripe_group_id=groups.get(item.pk)
        item.stripe_payment_id = stripe_payouts.get(item.pk)
        item.payout_order_id = payouts.get(item.pk)
        item.is_matched = item.pk in matched_ids
        item.account_label = names.get(item.account_id, f"Account #{item.account_id}")
        item.vendor_label = vendors.get(item.review_data.get("vendor"))
        item.category_label = categories.get(item.review_data.get("category"))
        if item.review_data.get("classification") == "split":
            item.category_label = "Split — business ${}, personal ${}".format(
                item.review_data.get("business_amount"), item.review_data.get("personal_amount"))
        if item.review_data.get("classification") == "card_payment":
            item.category_label = "Card payment — business ${}, {}".format(item.review_data.get("payment_business"), "Owner Investment" if item.review_data.get("payment_funding") == "personal" else "bank funded")
        if item.review_data.get("classification") == "personal_card_payment":
            item.category_label = "Card payment — Owner Investment ${}".format(item.review_data.get("payment_business"))
        if item.review_data.get("classification") == "gallery":
            item.vendor_label = item.review_data.get("gallery_name")
            item.category_label = "Gallery — gross ${}, commission ${}".format(item.review_data.get("gallery_gross"), item.review_data.get("gallery_commission"))
        item.document_count = document_counts[item.pk] + int(bool(item.review_data.get("receipt")))
        item.amount_label = ("−" if item.amount < 0 else "") + f"${abs(item.amount):,.2f}"
    for entry in tabs:
        entry["url"] = "?" + urlencode({"tab": entry["key"], "account_filter": account_filter if entry["key"]!="sales" else "", "search": search if entry["key"]!="sales" else "", "date_from":date_from,"date_to":date_to})
    page_query = urlencode({"tab": tab, "account_filter": account_filter, "status_filter": status_filter, "search": search,"date_from":date_from,"date_to":date_to})
    from .models import PlaidProductionTransaction
    plaid_sources=PlaidProductionTransaction.objects.count()
    return render(request, "accounting_imports/inbox.html", {
        "plaid_sources":plaid_sources,
        "form": form, "result": result, "items": items,
        "filter_accounts": accounts.order_by("number"), "filter_statuses": ImportRow.STATUSES,
        "account_filter": account_filter, "status_filter": status_filter,
        "tab": tab, "tabs": tabs, "page": page, "page_query": page_query,
        "quick_vendors": list(Vendor.objects.filter(is_active=True).order_by("name")), "quick_categories": list(Account.objects.filter(is_active=True,account_type__in=("expense","cogs","other_expense"),children__isnull=True).order_by("number")),
        "sales_worklist":[x for x in sales if (not start or x["day"]>=start) and (not end or x["day"]<=end)], "date_from":date_from,"date_to":date_to,
        "search": search, "sale_sources": [x for x in post_sources if x[0].split(":")[0] in ("woo","stripe","adjustment")],
    })


@require_POST
@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def change_status(request, pk):
    row = get_object_or_404(ImportRow.objects.select_for_update(), pk=pk)
    from accounting.period_controls import period_is_locked
    if period_is_locked(row.transaction_date):return HttpResponseBadRequest("Accounting period is locked; reopen before changing source status.")
    from .posting import row_posted
    if row_posted(row.pk):
        return HttpResponseBadRequest("Posted source is locked; use journal correction.")
    from .stripe_groups import active_group
    if active_payout(row.pk) or active_stripe_payout(row.pk) or active_group(row.pk) or row.stripe_api_rehearsal_matches.filter(undone_at__isnull=True).exists():
        return HttpResponseBadRequest("Undo the payout match before changing status.")
    if active_match(row.pk).exists():
        return HttpResponseBadRequest("Undo the payment match before changing status.")
    target = request.POST.get("status")
    if target not in (ImportRow.PENDING, ImportRow.EXCLUDED):
        return HttpResponseBadRequest("Invalid status.")
    if row.status == ImportRow.REVIEWED:
        return HttpResponseBadRequest("Use transaction review to change a reviewed classification.")
    row.status = target
    row.review_data = {}
    row.save(update_fields=["status", "review_data"])
    params = {"tab": "review" if target == ImportRow.PENDING else request.POST.get("tab", "review")}
    if params["tab"] not in ("review", "excluded"):
        params["tab"] = "review"
    account_filter = request.POST.get("account_filter", "")
    if account_filter.isdecimal() and len(account_filter) <= 18:
        params["account_filter"] = account_filter
    return redirect(reverse("accounting:import_inbox") + "?" + urlencode(params))


def _undo_allowed(batch, rows):
    return not batch.undone_at and bool(rows) and all(
        row.status == ImportRow.PENDING and not row.review_data and not row.note
        and row.account_id == batch.account_id and not (row.bank_payment_matches.exists() or row.card_payment_matches.exists() or row.woo_payout_matches.exists() or row.stripe_payout_matches.exists() or row.stripe_group_matches.exists() or row.stripe_api_rehearsal_matches.exists()) for row in rows
    )


@staff_member_required(login_url="/admin/login/")
def batch_history(request):
    batches = list(ImportBatch.objects.annotate(row_count=Count("rows")).order_by("-pk"))
    names = dict((a.pk, str(a)) for a in Account.objects.filter(
        pk__in=[b.account_id for b in batches]))
    for batch in batches:
        batch.account_label = names.get(batch.account_id, f"Account #{batch.account_id}")
    return render(request, "accounting_imports/batches.html", {"batches": batches})


@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def undo_batch(request, pk):
    batch = get_object_or_404(ImportBatch.objects.select_for_update(), pk=pk)
    rows = list(batch.rows.select_for_update().order_by("pk"))
    from .models import PlaidProductionDecision
    allowed = _undo_allowed(batch, rows) and not PlaidProductionDecision.objects.filter(import_row__batch=batch).exists()
    if request.method == "POST":
        if not allowed or request.POST.get("confirm") != "yes":
            return HttpResponseBadRequest("Undo not permitted. Only untouched pending imports can be undone.")
        count = len(rows)
        batch.rows.all().delete()
        batch.undone_at = timezone.now()
        batch.undone_by = request.user
        batch.undone_count = count
        batch.save(update_fields=["undone_at", "undone_by", "undone_count"])
        return redirect("accounting:batch_history")
    return render(request, "accounting_imports/undo_batch.html", {
        "batch": batch, "rows": rows, "allowed": allowed,
        "account": Account.objects.filter(pk=batch.account_id).first(),
    })


def exclusion_allowed(row):
    from .posting import row_posted
    from .stripe_groups import active_group
    from .payment_matching import has_documents
    from accounting.period_controls import period_is_locked
    return (not period_is_locked(row.transaction_date) and row.status==ImportRow.PENDING and not row.batch.undone_at
        and not row.review_data and not row_posted(row.pk)
        and not active_match(row.pk).exists() and not active_payout(row.pk)
        and not active_stripe_payout(row.pk) and not active_group(row.pk)
        and not row.stripe_api_rehearsal_matches.filter(undone_at__isnull=True).exists()
        and not has_documents(row))

@require_POST
@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def exclude_selected(request):
    from django.contrib import messages
    raw=list(dict.fromkeys(request.POST.getlist("exclude_ids")))
    if request.POST.get("confirm")!="yes" or not 1<=len(raw)<=100 or any(not x.isascii() or not x.isdecimal() or len(x)>18 for x in raw):
        return HttpResponseBadRequest("Select up to 100 personal transactions and explicitly confirm exclusion.")
    rows=list(ImportRow.objects.select_for_update().filter(pk__in=[int(x) for x in raw]).order_by("pk"))
    if len(rows)!=len(raw) or not all(exclusion_allowed(row) for row in rows):
        return HttpResponseBadRequest("One or more rows are no longer eligible. Nothing excluded.")
    for row in rows:
        row.status=ImportRow.EXCLUDED
        row.review_data={"excluded_by":request.user.pk,"excluded_at":timezone.now().isoformat(),"reason":"Confirmed personal transaction — batch exclusion"}
        row.save(update_fields=["status","review_data"])
    messages.success(request,f"Excluded {len(rows)} personal transactions. Nothing posted.")
    filters={k:request.POST.get(k,"")[:200] for k in ("account_filter","search","date_from","date_to","status_filter") if request.POST.get(k)}
    return redirect(reverse("accounting:import_inbox")+"?"+urlencode({"tab":"review",**filters}))
