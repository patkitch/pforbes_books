"""Exports preserve verification status and separate statement and ledger amounts."""
from decimal import Decimal
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse,HttpResponseBadRequest
from django.shortcuts import get_object_or_404
from accounting_profile.models import StatementReview
from .models import Account
from .report_exports import make_pdf,make_xlsx
from .sales_tax import quarter_dates,tax_authorities,quarterly_summary
from .tax_allocations import quarter_review
from .reconciliation import snapshot
from .reporting import account_balances

def export(rows,name,fmt):
    if fmt not in ("pdf","xlsx"):return HttpResponseBadRequest("Unknown export format.")
    response=HttpResponse(make_pdf(rows) if fmt=="pdf" else make_xlsx(rows),content_type="application/pdf" if fmt=="pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"]=f'attachment; filename="{name}.{fmt}"'
    response["Cache-Control"]="no-store"
    return response

@staff_member_required(login_url="/admin/login/")
def tax_export(request,fmt):
    try:
        year=int(request.GET.get("year",""));quarter=int(request.GET.get("quarter",""))
        if not 2026<=year<=9998 or quarter not in (1,2,3,4):raise ValueError
    except ValueError:return HttpResponseBadRequest("Invalid year or quarter.")
    start,end=quarter_dates(year,quarter)
    report=quarter_review(start,end)
    rows=[("P. Forbes Art",None),("Sales Tax Jurisdiction Workpaper",None),(f"Q{quarter} {year} | {start} through {end}",None),("Preparation workpaper only — not a completed return",None)]
    for g in report["groups"]:
        rows.append((str(g["rate"]),None))
        for key in ("gross","deductions","taxable","state_tax","county_tax","city_tax","district_tax","tax"):
            rows.append((key.replace("_"," ").title(),g[key]))
        for reason,amount in g["deduction_categories"].items():rows.append(("Deduction: "+reason,amount))
    rows.append(("Entries needing review",Decimal(len(report["pending"]))))
    for x in report["pending"]:
        rows.extend([(f'Journal #{x["entry"].pk} | {x["source"]} | sales',x["gross"]),("Posted tax",x["tax"])])
    for x in report["excluded"]:rows.append((f'Journal #{x["entry"].pk} | {x["treatment"]} | {x["reason"]}',x["gross"]))
    raw=account_balances(end=end)
    for a in tax_authorities():
        q=quarterly_summary(year=year,quarter=quarter,authority=a)
        from .tax_liability import liability_review
        liability=liability_review(a,start,end,report)
        rows.append((str(a),None))
        rows.append(("Payments assigned to filing quarter",q["paid"]))
        for k in ("opening","net_sales_tax","payments","other","closing","verified","unclassified","difference"):
            rows.append((k.replace("_"," ").title(),liability[k]))
        for line in liability["details"]:
            rows.append((f"{line['day']} | Journal #{line['journal']} | {line['category']}",line["amount"]))
    return export(rows,f"sales_tax_workpaper_{year}_Q{quarter}",fmt)

@staff_member_required(login_url="/admin/login/")
def statement_export(request,pk,fmt):
    review=get_object_or_404(StatementReview,pk=pk)
    a=Account.objects.filter(pk=review.account_id).first()
    s=review.snapshot
    if s.get("kind")=="ledger_reconciliation_v1":
        from .ledger_reconciliation import lines_at
        reopened=StatementReview.objects.filter(snapshot__kind="ledger_reconciliation_reopen_v1",snapshot__review=review.pk).first()
        current=bool(a and lines_at(a,review.end)==s["ledger_lines"])
        rows=[("P. Forbes Art",None),("Monthly Ledger Reconciliation",None),(str(a) if a else "Unavailable account",None),(f"{review.start} through {review.end}",None),("REOPENED" if reopened else "Unchanged" if current else "CHANGED — REVIEW AGAIN",None),(f"Verified by {review.actor} on {review.created_at}",None),(review.evidence,None)]
        if reopened: rows.append((f"Reopened by {reopened.actor}: {reopened.evidence}",None))
        for k in ("target","cleared_balance","ledger_balance","outstanding","difference"): rows.append((k.replace("_"," ").title(),Decimal(s[k])))
        cleared=set(s["cleared_ids"])
        for r in s["ledger_lines"]: rows.append((f"{r['day']} | #{r['journal']} | "+("Cleared" if r["id"] in cleared else "Outstanding")+" | "+r["description"],Decimal(r["amount"])))
        return export(rows,f"ledger_reconciliation_{pk}",fmt)
    if s.get("kind"): return HttpResponseBadRequest("This audit event is not a statement report.")
    current=bool(a and snapshot(a,review.start,review.end,Decimal(s["opening"]),Decimal(s["closing"]),s["expected_count"])==s)
    rows=[("P. Forbes Art",None),("Saved Statement Verification",None),(str(a) if a else f"Account #{review.account_id}",None),(f"{review.start} through {review.end}",None),("Unchanged since verification" if current else "CHANGED — REVIEW AGAIN",None),(f"Verified by {review.actor} on {review.created_at}",None),(review.evidence,None)]
    for k in ("opening","movement","closing","difference","count","expected_count","posted","excluded","pending","ledger_opening","ledger_closing"):rows.append((k.replace("_"," ").title(),Decimal(s[k])))
    rows.append(("Actual statement balances are separate from business ledger balances.",None))
    for row in s["rows"]:rows.append((f"Imported row #{row[0]} | {row[1]}",Decimal(row[2])))
    return export(rows,f"statement_verification_{pk}",fmt)
