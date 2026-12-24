"""Staff-only consolidated journal, period and statement audit history."""
from django.contrib.admin.views.decorators import staff_member_required
from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from accounting_profile.models import PeriodControlEvent,StatementReview
from .models import AuditEvent

@never_cache
@staff_member_required(login_url="/admin/login/")
def audit_history(request):
    kind=request.GET.get("kind","all")
    if kind not in ("all","journal","period","statement"):kind="all"
    rows=[]
    if kind in ("all","journal"):
        for e in AuditEvent.objects.select_related("entry","actor").order_by("-created_at","-pk")[:1000]:
            rows.append(dict(at=e.created_at,actor=e.actor,category="Journal",action=e.action,reference=f"Journal #{e.entry_id}",note=e.note))
    if kind in ("all","period"):
        for e in PeriodControlEvent.objects.select_related("actor").order_by("-created_at","-pk")[:1000]:
            rows.append(dict(at=e.created_at,actor=e.actor,category="Period",action="Posting cutoff changed",reference=f"{e.previous or 'Open'} → {e.current or 'Open'}",note=e.reason))
    if kind in ("all","statement"):
        for e in StatementReview.objects.select_related("actor").order_by("-created_at","-pk")[:1000]:
            action={"ledger_reconciliation_v1":"Ledger reconciled","ledger_reconciliation_reopen_v1":"Reconciliation reopened"}.get(e.snapshot.get("kind"),"Statement verified")
            rows.append(dict(at=e.created_at,actor=e.actor,category="Statement",action=action,reference=f"Account ID {e.account_id} | {e.start} – {e.end}",note=e.evidence))
    rows.sort(key=lambda r:r["at"],reverse=True)
    page=Paginator(rows,50).get_page(request.GET.get("page"))
    return render(request,"accounting/audit_history.html",dict(page=page,kind=kind))
