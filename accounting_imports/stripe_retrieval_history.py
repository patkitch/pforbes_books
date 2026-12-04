"""Durable, non-posting Stripe source summaries and retrieval history."""
from datetime import date
from decimal import Decimal
from django.db import transaction
from .models import StripeRetrievedSource, StripeRetrievalRun
from .stripe_api_client import StripeReadError
from .stripe_api_staging import REHEARSAL_START


@transaction.atomic
def save_retrieval(kind, rows, dates, more, actor):
    if kind not in ("sale","payout"):
        raise StripeReadError("Unknown retrieval type.")
    seen=set()
    prepared=[]
    prefix="ch_" if kind=="sale" else "po_"
    for row in rows:
        ref=row["id"]
        day=row["date" if kind=="sale" else "created"]
        if not isinstance(ref,str) or not ref.startswith(prefix) or len(ref)>180 or ref in seen:
            raise StripeReadError("Invalid or duplicate Stripe source ID.")
        if not isinstance(day,date):
            raise StripeReadError("Invalid source date.")
        seen.add(ref)
        summary={k:(str(v) if isinstance(v,Decimal) else v.isoformat() if isinstance(v,date) else v)
                 for k,v in row.items()}
        prepared.append((ref,day,summary))
    new=0
    for ref,day,summary in prepared:
        _,created=StripeRetrievedSource.objects.update_or_create(kind=kind,external_id=ref,
            defaults={"created_day":day,"summary":summary})
        new+=int(created)
    return StripeRetrievalRun.objects.create(kind=kind,start_day=dates.get("start"),end_day=dates.get("end"),
        retrieved_count=len(prepared),new_count=new,has_more=more,actor=actor)


def saved_rows(kind, start=None, end=None):
    qs=StripeRetrievedSource.objects.filter(kind=kind)
    if start:qs=qs.filter(created_day__gte=start)
    if end:qs=qs.filter(created_day__lte=end)
    result=[]
    for source in qs:
        row=dict(source.summary)
        for key in (("date",) if kind=="sale" else ("created","arrival")):
            row[key]=date.fromisoformat(row[key])
        row["amount"]=Decimal(row["amount"])
        row["historical"]=source.created_day<REHEARSAL_START
        row["retrieved_at"]=source.last_retrieved_at
        result.append(row)
    return result


def latest_run(kind):
    return StripeRetrievalRun.objects.filter(kind=kind).order_by("-completed_at","-pk").first()
