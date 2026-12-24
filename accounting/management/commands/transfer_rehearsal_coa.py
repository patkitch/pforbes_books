"""Transfer account definitions only, not financial history or IDs."""
import json
from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand,CommandError
from django.db import connection,transaction
from django.core.exceptions import ValidationError
from accounting.models import Account,JournalEntry
from accounting_imports.models import ImportRow,PlaidProductionItem

FIELDS=("number","name","account_type","normal_balance","detail_type","is_active","memo")
def export_rows():
    return [{**{k:getattr(a,k) for k in FIELDS},"parent":a.parent.number if a.parent_id else None} for a in Account.objects.select_related("parent").order_by("number")]

@transaction.atomic
def seed(rows):
    if Account.objects.exists() or JournalEntry.objects.exists() or ImportRow.objects.exists() or PlaidProductionItem.objects.exists():
        raise CommandError("Refusing to seed a nonempty accounting database.")
    if not isinstance(rows,list) or not rows or len(rows)>1000:raise CommandError("Invalid COA list.")
    by_number={}
    for row in rows:
        if not isinstance(row,dict) or set(row)!=set(FIELDS)|{"parent"}:raise CommandError("Unexpected COA fields.")
        if not all(isinstance(row[k],str) for k in FIELDS if k!="is_active") or type(row["is_active"]) is not bool:raise CommandError("Invalid COA field type.")
        if row["parent"] is not None and not isinstance(row["parent"],str):raise CommandError("Invalid parent.")
        if row["number"] in by_number:raise CommandError("Duplicate number.")
        by_number[row["number"]]=row
    if by_number.get("4013",{}).get("name")!="Gallery Commission":raise CommandError("Expected approved 4013 Gallery Commission.")
    created={}
    remaining=dict(by_number)
    while remaining:
        ready=[n for n,r in remaining.items() if r["parent"] is None or r["parent"] in created]
        if not ready:raise CommandError("Missing parent or cycle.")
        for n in ready:
            r=remaining.pop(n)
            a=Account(**{k:r[k] for k in FIELDS},parent=created.get(r["parent"]))
            a.full_clean()
            a.save()
            created[n]=a
    return len(created)

class Command(BaseCommand):
    help="Export local account definitions or seed an empty dedicated hosted rehearsal."
    def add_arguments(self,p):
        p.add_argument("mode",choices=["export","preview","apply"])
        p.add_argument("file",type=Path)
        p.add_argument("--confirm-hosted",action="store_true")
    def handle(self,*args,**o):
        path=o["file"]
        if o["mode"]=="export":
            if connection.vendor!="postgresql" or connection.settings_dict["NAME"]!="pforbes_books_accounting_test" or connection.settings_dict["HOST"] not in ("localhost","127.0.0.1","::1"):
                raise CommandError("Export is restricted to the local accounting test database.")
            rows=export_rows()
            with path.open("x",encoding="utf-8") as out:json.dump(rows,out,indent=2)
            self.stdout.write(f"Exported {len(rows)} account definitions only.")
            return
        if path.stat().st_size>2_000_000:raise CommandError("COA file too large.")
        rows=json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows,list):raise CommandError("Invalid COA file.")
        if o["mode"]=="preview":
            self.stdout.write(f"{len(rows)} account definitions; no records written. Inspect file before applying.")
            return
        if not o["confirm_hosted"] or not getattr(settings,"ACCOUNTING_HOSTED_READ_ONLY",False) or connection.vendor!="postgresql" or connection.settings_dict["NAME"]!="pforbes_accounting_rehearsal" or connection.settings_dict["USER"]!="pforbes_accounting_rehearsal":
            raise CommandError("Explicit dedicated hosted rehearsal confirmation required.")
        try:n=seed(rows)
        except ValidationError as exc:raise CommandError(str(exc)) from exc
        self.stdout.write(f"Created {n} accounts. No transaction history copied.")
