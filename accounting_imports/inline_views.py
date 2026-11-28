"""Routine negative purchases, explicitly approved from the bank list."""
from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.http import require_POST
from django.db import transaction, IntegrityError
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.contrib import messages
from django.urls import reverse
from .models import ImportRow
from .bank_review import BankReviewForm
from .posting import build, write
from .posting_views import default_mapping
from .ledger_match import eligible
from accounting_contacts.models import Vendor

def quick_allowed(row):
    from .merchant_recognition import payment_warning
    return (row.amount<0 and not payment_warning(row) and eligible(row) and row.review_data.get("classification") in (None,"expense","deferred")
        and not any(x in row.description.casefold() for x in ("stripe","woopayments","payment","transfer","pymt","autopay")))

@require_POST
@staff_member_required(login_url="/admin/login/")
def quick_expense(request,pk):
    try:
        with transaction.atomic():
            row=get_object_or_404(ImportRow.objects.select_for_update(),pk=pk)
            if not quick_allowed(row):
                raise ValidationError("Use detailed review for this transaction.")
            if request.POST.get("action") not in ("save","post"):
                raise ValidationError("Choose Save or Post expense.")
            data=request.POST.copy()
            data["classification"]="expense"
            form=BankReviewForm(data,row=row)
            if not form.is_valid():
                raise ValidationError("; ".join(str(e) for es in form.errors.values() for e in es))
            v=form.cleaned_data.get("vendor")
            if not v:
                v=Vendor.objects.create(name=form.cleaned_data["new_vendor"])
            row.review_data={**row.review_data,"classification":"expense","vendor":v.pk,
                "category":form.cleaned_data["category"].pk,"memo":form.cleaned_data.get("memo",""),
                "remember":form.cleaned_data.get("remember",False),
                "remember_scope":"merchant" if form.cleaned_data.get("remember") else "",
                "reviewed_by":request.user.pk}
            row.status=ImportRow.REVIEWED
            row.save(update_fields=["review_data","status"])
            plan=build("bank:"+str(row.pk),default_mapping(),True)
            if request.POST.get("action")=="post":
                e=write(plan,request.user)
                messages.success(request,f"Posted expense — journal #{e.pk}.")
            else:
                messages.success(request,"Expense review saved.")
    except (ValidationError,IntegrityError) as exc:
        messages.error(request,"; ".join(exc.messages) if isinstance(exc,ValidationError) else "Concurrent change or duplicate. Nothing posted.")
    account_filter=request.POST.get("account_filter","")
    url=reverse("accounting:import_inbox")+"?tab=review"
    if account_filter.isdecimal() and len(account_filter)<=18:
        url+="&account_filter="+account_filter
    from urllib.parse import urlencode
    filters={k:request.POST.get(k,"")[:200] for k in ("search","date_from","date_to","status_filter") if request.POST.get(k)}
    return redirect(url+("&"+urlencode(filters) if filters else ""))
