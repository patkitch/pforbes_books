"""Check live read permissions without printing customer data or writing records."""
from django.core.management.base import BaseCommand, CommandError
from accounting_imports.stripe_api_client import get, StripeReadError


class Command(BaseCommand):
    help = "Check restricted Stripe read access; no database writes."

    def handle(self, *args, **options):
        paths = ("charges", "payment_intents", "customers", "products",
                 "balance_transactions", "payouts", "refunds", "checkout/sessions")
        failures = 0
        for path in paths:
            try:
                result = get("/v1/" + path, limit=1)
                if not isinstance(result.get("data"), list):
                    raise StripeReadError("Unexpected list response.")
                self.stdout.write(self.style.SUCCESS(path + ": OK"))
            except StripeReadError as exc:
                failures += 1
                self.stdout.write(path + ": " + str(exc))
        if failures:
            raise CommandError("Some Stripe access checks failed.")
        self.stdout.write(self.style.SUCCESS("All list access checks passed. No records imported."))
