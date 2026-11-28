"""Staff-only contact creation for inline transaction forms."""
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.http import JsonResponse, Http404
from django.shortcuts import render
from .forms import CustomerForm, VendorForm
from .models import Customer, Vendor

@staff_member_required(login_url="/admin/login/")
@transaction.atomic
def quick_contact(request, kind):
    if kind not in ("customer","vendor"):
        raise Http404
    model,form_class=(Customer,CustomerForm) if kind=="customer" else (Vendor,VendorForm)
    form=form_class(request.POST if request.method=="POST" else None,initial={"is_active":True})
    if kind=="vendor":
        from django import forms
        from accounting.models import Account
        accounts=Account.objects.filter(is_active=True,children__isnull=True,account_type__in=("expense","cogs","other_expense")).order_by("number")
        form.fields["default_account_number"]=forms.ChoiceField(required=False,label="Default expense account",choices=[("","No suggestion")]+[(a.number,str(a)) for a in accounts],help_text="Suggestion only; never posts automatically.")
    if request.method=="POST" and form.is_valid():
        name=form.cleaned_data["name"].strip()
        email=form.cleaned_data.get("email","").strip()
        matches=model.objects.filter(name__iexact=name)
        if email:
            from django.db.models import Q
            matches=model.objects.filter(Q(name__iexact=name)|Q(email__iexact=email))
        if matches.exists():
            form.add_error(None,"A contact with this name or email already exists. Select the existing record or resolve the duplicate in the directory.")
        elif not form.cleaned_data.get("is_active"):
            form.add_error("is_active","New transaction contacts must be active.")
        else:
            obj=form.save()
            return JsonResponse({"id":obj.pk,"name":obj.name,"email":obj.email,
                **({k:getattr(obj,k) for k in ("billing_address1","billing_city","billing_state","billing_postal_code","billing_country")} if kind=="customer" else {})})
    return render(request,"accounting_contacts/quick_form.html",{"form":form,"kind":kind},status=422 if request.method=="POST" else 200)
