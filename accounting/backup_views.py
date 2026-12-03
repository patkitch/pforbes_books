"""Staff-only backup screen. Never restore or delete a database from the web."""
from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.cache import never_cache
from django.shortcuts import render,redirect
from django.http import HttpResponseBadRequest
from django.contrib import messages
from .database_backup import create_backup,list_backups,storage,valid_key,BUCKET,BackupError

from .backup_run_history import list_runs

@never_cache
@staff_member_required(login_url="/admin/login/")
def backups(request):
    error=""
    rows=[]
    runs=[]
    history_error=''
    try:
        if request.method=="POST":
            if not request.user.is_superuser or request.POST.get("confirm")!="yes":
                return HttpResponseBadRequest("Administrator approval required.")
            action=request.POST.get("action")
            if action=="create":
                create_backup(request.user.get_username())
                messages.success(request,"Backup archive and remote checksum verified.")
                return redirect("accounting:database_backups")
            if action=="download":
                key=request.POST.get("key","")
                if not valid_key(key) or not any(r["key"]==key and r["verified"] for r in list_backups()):
                    return HttpResponseBadRequest("Verified backup unavailable.")
                url=storage().generate_presigned_url("get_object",Params={"Bucket":BUCKET,"Key":key,"ResponseContentDisposition":'attachment; filename="'+key.rsplit("/",1)[-1]+'"'},ExpiresIn=60)
                return redirect(url)
            return HttpResponseBadRequest("Unknown backup action.")
        if request.user.is_superuser:
            rows=list_backups()
    except BackupError as exc:
        error=str(exc)
    except Exception:
        error="Backup storage or database verification failed. No successful backup is claimed."
    if request.user.is_superuser:
        try:
            runs=list_runs()
        except Exception:
            history_error="Scheduled run history unavailable. Check scheduler logs."
    return render(request,"accounting/database_backups.html",dict(rows=rows,error=error,runs=runs,history_error=history_error))
