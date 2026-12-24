"""Read-only live sale check; prints no customer contact details."""
from django.core.management.base import BaseCommand, CommandError
from accounting_imports.stripe_sales_preview import preview_charge
from accounting_imports.stripe_api_client import StripeReadError


class Command(BaseCommand):
    help = "Preview one Stripe charge without saving or posting anything."

    def add_arguments(self, parser):
        parser.add_argument("charge_id")

    def handle(self, *args, **options):
        try:
            result = preview_charge(options["charge_id"])
        except StripeReadError as exc:
            raise CommandError(str(exc)) from None
        for key in ("gross", "fee", "net", "refunded", "tax", "method", "checkout", "payment_link"):
            self.stdout.write(f"{key}: {result[key]}")
        self.stdout.write(f"Checkout line items: {len(result['items'])}")
        self.stdout.write("No records imported. Sales channel and WooCommerce duplicate status not yet determined.")
