"""Read-only CSV preview for bank and credit-card imports.

No transactions, contacts or journal lines are written by this module.
Import acceptance, vendor matching, and owner-funded card payments are
separate future workflows requiring explicit user review.
"""
import csv
import io
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django import forms
from django.db.models import Q
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render

from .models import Account


MAX_BYTES = 1_000_000
MAX_ROWS = 1000
REQUIRED = {"date", "description"}
AMOUNT_SCHEMAS = ({"amount"}, {"debit", "credit"})


def eligible_import_accounts():
    # QuickBooks detail types are retained in the approved COA.
    # For legacy accounts without a detail type, use a narrow name fallback.
    bank = Q(account_type="asset") & (
        Q(detail_type__iexact="Checking") | Q(detail_type__iexact="Savings")
        | Q(detail_type__iexact="Money Market")
        | (Q(detail_type="") & (Q(name__icontains="checking") | Q(name__icontains="savings")
                                | Q(name__icontains="banking")))
    )
    card = Q(account_type="liability") & (
        Q(detail_type__iexact="Credit Card")
        | (Q(detail_type="") & (Q(name__icontains="credit card") | Q(name__icontains="visa")
                                | Q(name__icontains="mastercard") | Q(name__icontains="discover")
                                | Q(name__icontains="american express")))
    )
    return Account.objects.filter(bank | card, is_active=True).order_by("number")


def validate_statement_account(account, filename, rows):
    source_format = rows[0].get("source_format")
    if source_format == "boa_card":
        if account.account_type != "liability":
            raise ValueError("This is a credit card CSV. Select its credit card account, not a bank account.")
        match = re.fullmatch(r"currentTransaction_(\d{4})(?: \(\d+\))?\.csv", filename, re.I)
        account_digits = re.search(r"\((\d{4})\)\s*$", account.name)
        if match and account_digits and match.group(1) != account_digits.group(1):
            raise ValueError(f"Credit card file ends in {match.group(1)} but selected account ends in {account_digits.group(1)}.")
    elif source_format == "boa_bank" and account.account_type != "asset":
        raise ValueError("This is a bank statement CSV. Select its checking or savings account, not a credit card.")


class ImportPreviewForm(forms.Form):
    account = forms.ModelChoiceField(
        queryset=Account.objects.none(),
        label="Account whose statement you are previewing",
        help_text="Select a business bank or credit card account. Nothing will be posted.",
    )
    file = forms.FileField(
        label="Bank or credit card CSV file",
        help_text="Accepts original Bank of America checking, savings and credit card CSV files, or standard Date, Description, Amount CSV. Up to 1 MB and 1,000 transactions.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = eligible_import_accounts()

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if not upload.name.lower().endswith(".csv"):
            raise forms.ValidationError("Choose a CSV file.")
        if upload.size > MAX_BYTES:
            raise forms.ValidationError("CSV file must be no more than 1 MB.")
        return upload


def _parse_amount(raw, row_number):
    clean = str(raw or "").strip().replace(",", "")
    if clean.startswith("$"):
        clean = clean[1:]
    if clean.startswith("(") and clean.endswith(")"):
        clean = "-" + clean[1:-1]
    try:
        value = Decimal(clean)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError(f"Row {row_number}: invalid amount.") from exc
    if not value.is_finite() or value.as_tuple().exponent < -2:
        raise ValueError(f"Row {row_number}: amount must be a finite number with no more than two decimal places.")
    return value


def parse_csv_preview(raw):
    """Parse CSV into rows, without touching the database."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV must be saved as UTF-8.") from exc
    source = list(csv.reader(io.StringIO(text)))
    if not source:
        raise ValueError("CSV is missing column headers.")
    header = [c.strip().casefold() for c in source[0]]
    if header == ["posted date", "reference number", "payee", "address", "amount"]:
        return _parse_boa_card(source)
    if header == ["description", "", "summary amt."]:
        return _parse_boa_bank(source)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV is missing column headers.")
    normalized = [str(name or "").strip().casefold() for name in reader.fieldnames]
    if len(normalized) != len(set(normalized)):
        raise ValueError("CSV has duplicate column names.")
    headers = set(normalized)
    if not REQUIRED.issubset(headers) or not any(schema.issubset(headers) for schema in AMOUNT_SCHEMAS):
        raise ValueError("CSV needs Date and Description, plus Amount or Debit and Credit columns.")
    if "amount" in headers and ("debit" in headers or "credit" in headers):
        raise ValueError("Use Amount OR Debit and Credit columns, not both.")
    parsed = []
    for line, row in enumerate(reader, start=2):
        if len(parsed) >= MAX_ROWS:
            raise ValueError(f"CSV exceeds {MAX_ROWS} transactions.")
        if None in row:
            raise ValueError(f"Row {line} has too many columns.")
        record = {str(key).strip().casefold(): str(value or "").strip() for key, value in row.items()}
        when = None
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
            try:
                when = datetime.strptime(record["date"], fmt).date()
                break
            except ValueError:
                continue
        if when is None:
            raise ValueError(f"Row {line}: date must be YYYY-MM-DD or MM/DD/YYYY.")
        description = record["description"]
        if not description:
            raise ValueError(f"Row {line}: description cannot be blank.")
        if "amount" in headers:
            amount = _parse_amount(record.get("amount"), line)
        else:
            debit = _parse_amount(record.get("debit") or "0", line)
            credit = _parse_amount(record.get("credit") or "0", line)
            if debit < 0 or credit < 0:
                raise ValueError(f"Row {line}: Debit and Credit columns must be nonnegative.")
            if debit and credit:
                raise ValueError(f"Row {line}: choose either a debit or a credit.")
            # This is a raw source-file display convention, NOT a statement
            # about accounting journal debit/credit orientation.
            amount = credit - debit
        parsed.append({
            "date": when, "description": description[:255],
            "amount": amount, "raw": record,
        })
    if not parsed:
        raise ValueError("CSV contains no transactions.")
    return parsed


@staff_member_required(login_url="/admin/login/")
def preview(request):
    form = ImportPreviewForm(request.POST or None, request.FILES or None)
    rows = None
    if request.method == "POST" and form.is_valid():
        try:
            upload = form.cleaned_data["file"]
            rows = parse_csv_preview(upload.read())
            validate_statement_account(form.cleaned_data["account"], upload.name, rows)
        except ValueError as exc:
            rows = None
            form.add_error("file", str(exc))
    return render(request, "accounting/import_preview.html", {
        "form": form, "rows": rows,
    })


class ParsedRows(list):
    """List-compatible result with optional source statement summary."""
    def __init__(self, rows, summary=None, statement_period=None):
        super().__init__(rows)
        self.summary = summary or {}
        self.statement_period = statement_period or {}


def _boa_date(value, line):
    try:
        return datetime.strptime(value.strip(), "%m/%d/%Y").date()
    except ValueError as exc:
        raise ValueError(f"Row {line}: invalid Bank of America date.") from exc


def _boa_row(date, description, amount, line, **extra):
    if not description.strip() or len(description.strip()) > 255:
        raise ValueError(f"Row {line}: invalid merchant description.")
    value = _parse_amount(amount, line)
    if abs(value) >= Decimal("1000000000000"):
        raise ValueError(f"Row {line}: amount exceeds supported range.")
    return {"date": _boa_date(date, line), "description": description.strip(),
            "amount": value, **extra}


def _parse_boa_card(source):
    rows = []
    for line, cells in enumerate(source[1:], 2):
        if not cells or not any(c.strip() for c in cells):
            continue
        if len(cells) != 5 or len(rows) >= MAX_ROWS:
            raise ValueError(f"Row {line}: invalid credit card CSV row or row limit exceeded.")
        date, reference, payee, address, amount = cells
        rows.append(_boa_row(date, payee, amount, line,
                             reference=reference.strip(), merchant_address=address.strip(),
                             source_format="boa_card"))
    if not rows:
        raise ValueError("CSV contains no transactions.")
    return ParsedRows(rows)


def _parse_boa_bank(source):
    import re
    if len(source) < 7:
        raise ValueError("Incomplete Bank of America statement.")
    labels = ("Beginning balance as of ", "Total credits", "Total debits", "Ending balance as of ")
    totals = []
    for i, label in enumerate(labels, 1):
        cells = source[i]
        if len(cells) != 3 or not cells[0].startswith(label) or cells[1].strip():
            raise ValueError("Invalid Bank of America statement summary.")
        totals.append(_parse_amount(cells[2], i + 1))
    start = _boa_date(source[1][0][len(labels[0]):], 2)
    end = _boa_date(source[4][0][len(labels[3]):], 5)
    if start > end:
        raise ValueError("Invalid bank statement period.")
    beginning, credits, debits, ending = totals
    if credits < 0 or debits > 0 or beginning + credits + debits != ending:
        raise ValueError("Bank statement summary does not balance.")
    index = 5
    while index < len(source) and not any(c.strip() for c in source[index]):
        index += 1
    if index >= len(source) or [c.strip().casefold() for c in source[index]] != ["date", "description", "amount", "running bal."]:
        raise ValueError("Bank transaction header not found.")
    rows = []
    running = beginning
    opening_seen = False
    for line, cells in enumerate(source[index+1:], index+2):
        if not cells or not any(c.strip() for c in cells):
            continue
        if len(cells) != 4 or len(rows) >= MAX_ROWS:
            raise ValueError(f"Row {line}: invalid bank CSV row or row limit exceeded.")
        date, desc, amount, balance = cells
        reported = _parse_amount(balance, line)
        if not rows and not opening_seen and desc.startswith("Beginning balance as of ") and not amount.strip():
            if reported != beginning:
                raise ValueError("Opening balance row does not match summary.")
            opening_seen = True
            continue
        match = re.search(r"(?:Confirmation#|Conf#|(?<![A-Za-z ])ID:)\s*([A-Za-z0-9-]+)", desc, re.I)
        row = _boa_row(date, desc, amount, line, reference=match.group(1) if match else "",
                       running_balance=str(reported), source_format="boa_bank")
        running += row["amount"]
        if running != reported:
            raise ValueError(f"Row {line}: running balance does not match.")
        rows.append(row)
    if not rows:
        raise ValueError("CSV contains no transactions.")
    if any(not start <= r["date"] <= end for r in rows):
        raise ValueError("Bank transaction date outside statement period.")
    if (sum((r["amount"] for r in rows if r["amount"] > 0), Decimal("0")) != credits
        or sum((r["amount"] for r in rows if r["amount"] < 0), Decimal("0")) != debits
        or running != ending):
        raise ValueError("Bank transactions do not match statement totals.")
    return ParsedRows(rows, {"beginning": str(beginning), "credits": str(credits),
                             "debits": str(debits), "ending": str(ending)}, statement_period={"start":start.isoformat(),"end":end.isoformat(),"count":len(rows)})
