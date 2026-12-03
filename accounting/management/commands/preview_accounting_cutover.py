"""Preview-only cutover manifest; never deletes or modifies records."""
from datetime import date
from django.core.management.base import BaseCommand
from accounting.models import Account,JournalEntry
from accounting_contacts.models import Receipt,Customer,Vendor
from accounting_profile.models import AccountingSettings,BusinessProfile,StatementReview
from accounting_imports.models import ImportRow,ImportBatch,PlaidProductionItem,PlaidProductionAccount,PlaidProductionTransaction,PlaidProductionDecision,WooOrderImport,StripePaymentImport,StripeRetrievedSource,StripeRetrievalRun,StripeAPIRehearsalMatch,StripeAdjustment
from accounting.period_controls import ledger_start

class Command(BaseCommand):
    help="Preview conversion inventory and preservation checks. No database writes."
    def handle(self,*args,**options):
        cutoff=date(2027,1,1)
        self.stdout.write("PREVIEW ONLY — no records changed")
        self.stdout.write("Configured ledger start: "+str(ledger_start()))
        for name,qs in [
            ("Preserve account definitions",Account.objects.all()),
            ("Preserve business profiles",BusinessProfile.objects.all()),
            ("Preserve accounting settings",AccountingSettings.objects.all()),
            ("Preserve customers pending review",Customer.objects.all()),
            ("Preserve vendors pending review",Vendor.objects.all()),
            ("Preserve Plaid authorization",PlaidProductionItem.objects.all()),
            ("Preserve Plaid account mappings",PlaidProductionAccount.objects.all()),
            ("Preserve Plaid source history and cursor continuity",PlaidProductionTransaction.objects.all()),
            ("Review historical bank imports",ImportRow.objects.filter(transaction_date__lt=cutoff)),
            ("Review historical Woo orders",WooOrderImport.objects.filter(order_date__lt=cutoff)),
            ("Review historical Stripe payments",StripePaymentImport.objects.filter(created_utc__date__lt=cutoff)),
            ("Review historical receipts",Receipt.objects.filter(date__lt=cutoff)),
            ("Review historical journals",JournalEntry.objects.filter(date__lt=cutoff)),
            ("Review saved statement history",StatementReview.objects.all()),
            ("Review recorded Plaid decisions",PlaidProductionDecision.objects.all()),
            ("Review API payout matches",StripeAPIRehearsalMatch.objects.all()),
            ("Review Stripe adjustments",StripeAdjustment.objects.all()),
            ("Review saved Stripe retrieval records",StripeRetrievedSource.objects.all()),
            ("Review Stripe retrieval history",StripeRetrievalRun.objects.all()),
        ]:
            self.stdout.write(f"{name}: {qs.count()}")
        if JournalEntry.objects.filter(status="posted",date__lt=cutoff).exists():
            self.stdout.write(self.style.WARNING("Historical posted journals exist. Stop and investigate; no automatic cleanup."))
        self.stdout.write("No apply or delete option is implemented. Review manifest, verified backup and recovery test before authorizing any cleanup.")
