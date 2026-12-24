from django.contrib.admin.views.decorators import staff_member_required
from django.views.decorators.cache import never_cache
from django.shortcuts import render
from django.http import HttpResponseForbidden
from .production_readiness import readiness

@never_cache
@staff_member_required(login_url="/admin/login/")
def production_readiness(request):
    if not request.user.is_superuser:
        return HttpResponseForbidden("Administrator access required.")
    return render(request,"accounting/production_readiness.html",readiness())
