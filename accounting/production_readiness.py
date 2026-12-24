"""Read-only conversion inventory. Never deletes records or changes configuration."""
from datetime import date
from django.conf import settings
from django.db import connection
from accounting.models import Account,JournalEntry
from accounting_profile.models import AccountingSettings,StatementReview
from accounting_contacts.models import Receipt
from accounting_imports.models import ImportRow,ImportBatch,WooOrderImport,StripePaymentImport,PlaidProductionAccount,PlaidProductionItem,PlaidProductionDecision,StripeAPIRehearsalMatch,StripeAdjustment
from .period_controls import ledger_start

CUTOVER=date(2027,1,1)
REQUIRED={"1002":"asset","1003":"asset","1030":"asset","2003":"liability","2004":"liability","2007":"liability","4011":"income","4012":"income","4013":"income","4014":"income","4015":"income","6047":"expense"}

def readiness():
    checks=[]
    def add(label,ok,detail):checks.append(dict(label=label,ok=bool(ok),detail=str(detail)))
    db=connection.settings_dict
    add("Dedicated database",db["ENGINE"]=="django.db.backends.postgresql" and db["NAME"]==db["USER"]=="pforbes_accounting_rehearsal","Database and role identity")
    add("Rehearsal posting protection",getattr(settings,"ACCOUNTING_HOSTED_READ_ONLY",False),"Must remain enabled until authorized cutover")
    add("Conversion date",ledger_start()==CUTOVER,ledger_start())
    cfg=AccountingSettings.objects.filter(pk=1).first()
    add("Working year and cash basis",cfg and cfg.working_year==2027 and cfg.accounting_method=="cash","2027 / cash required")
    accounts={a.number:a for a in Account.objects.filter(is_active=True)}
    missing=[n for n,t in REQUIRED.items() if n not in accounts or accounts[n].account_type!=t or accounts[n].children.exists()]
    add("Required posting accounts",not missing,"Missing or invalid: "+", ".join(missing) if missing else "All required accounts present")
    from accounting_imports.posting_views import default_mapping
    mapping=default_mapping()
    clearing=accounts.get("1030")
    add("Stripe and Woo clearing",clearing and mapping.get("stripe_clearing")==mapping.get("woo_clearing")==clearing.pk,"Both must use 1030")
    add("Bank authorization",PlaidProductionItem.objects.count()==1,"Expected one retained bank connection")
    mapped=list(PlaidProductionAccount.objects.exclude(ledger_account_id=None))
    expected={accounts[n].pk for n in ("1002","1003","2003","2004") if n in accounts}
    add("Bank account mappings",len(expected)==4 and {a.ledger_account_id for a in mapped}==expected,f"{len(mapped)} mapped accounts")
    add("Bank transition dates",len(mapped)==4 and all(a.start_date==CUTOVER for a in mapped),"All four accounts must begin January 1, 2027")
    counts=[
        ("Posted journals before conversion",JournalEntry.objects.filter(status="posted",date__lt=CUTOVER).count()),
        ("Draft journals before conversion",JournalEntry.objects.filter(status="draft",date__lt=CUTOVER).count()),
        ("Historical staged bank rows",ImportRow.objects.filter(transaction_date__lt=CUTOVER).count()),
        ("Historical WooCommerce orders",WooOrderImport.objects.filter(order_date__lt=CUTOVER).count()),
        ("Historical Stripe payments",StripePaymentImport.objects.filter(created_utc__date__lt=CUTOVER).count()),
        ("Historical receipts",Receipt.objects.filter(date__lt=CUTOVER).count()),
        ("Saved statement reviews",StatementReview.objects.count()),
        ("Plaid review decisions",PlaidProductionDecision.objects.count()),
        ("Stripe payout matches",StripeAPIRehearsalMatch.objects.count()),
        ("Stripe adjustments",StripeAdjustment.objects.count()),
    ]
    add("No pre-conversion posted ledger history",counts[0][1]==0,counts[0][1])
    return dict(checks=checks,counts=counts,ready=all(c["ok"] for c in checks))
