"""Two-step import from Connections & Imports; preview never stages rows."""
import base64
from collections import Counter
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from accounting.import_preview import ImportPreviewForm,parse_csv_preview,validate_statement_account,eligible_import_accounts
from .models import ImportRow
from .views import _fingerprint,stage_rows

SALT="bank-import-preview-v1"

def inspect(account,filename,raw):
    rows=parse_csv_preview(raw)
    validate_statement_account(account,filename,rows)
    counts=Counter()
    existing=set(ImportRow.objects.filter(account_id=account.pk,fingerprint__in={_fingerprint(r) for r in rows}).values_list("fingerprint","occurrence"))
    other=ImportRow.objects.filter(fingerprint__in={_fingerprint(r) for r in rows}).exclude(account_id=account.pk).exists()
    new=0
    for row in rows:
        fp=_fingerprint(row)
        counts[fp]+=1
        row["duplicate"]=(fp,counts[fp]) in existing
        new+=not row["duplicate"]
    return rows,new,other

def preview(request,form):
    upload=form.cleaned_data["file"]
    raw=upload.read()
    account=form.cleaned_data["account"]
    rows,new,other=inspect(account,upload.name,raw)
    token=signing.dumps({"user":request.user.pk,"account":account.pk,"filename":upload.name,"raw":base64.b64encode(raw).decode("ascii")},salt=SALT,compress=True)
    return dict(account=account,filename=upload.name,rows=rows[:50],count=len(rows),new=new,duplicates=len(rows)-new,summary=getattr(rows,"summary",{}),other=other,token=token)

@transaction.atomic
def confirm(request):
    if request.POST.get("confirm")!="yes":
        raise ValidationError("Confirm the statement and financial account.")
    data=signing.loads(request.POST.get("token",""),salt=SALT,max_age=900)
    if data["user"]!=request.user.pk:
        raise ValidationError("Preview belongs to another user.")
    account=eligible_import_accounts().filter(pk=data["account"]).first()
    if not account: raise ValidationError("Financial account no longer eligible.")
    rows,_,other=inspect(account,data["filename"],base64.b64decode(data["raw"]))
    _,added,skipped=stage_rows(account,data["filename"],rows,request.user)
    return dict(added=added,skipped=skipped,summary=getattr(rows,"summary",{}),cross_account_warning="another financial account" if other else "")
