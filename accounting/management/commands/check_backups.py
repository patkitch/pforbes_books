"""Short hosted-console verification command; tests never use the rehearsal database."""
import os
import subprocess
import sys
from django.core.management.base import BaseCommand, CommandError

class Command(BaseCommand):
    help = "Run isolated backup safety tests without accessing live storage or the ledger."

    def handle(self, *args, **options):
        env = os.environ.copy()
        # Remove hosted database and integration secrets from the test subprocess.
        for key in list(env):
            if any(term in key.upper() for term in ("DATABASE", "SPACES", "PLAID", "STRIPE", "WOO", "SMTP", "EMAIL", "SECRET", "TOKEN", "API_KEY", "PASSWORD")):
                env.pop(key, None)
        env["DJANGO_SETTINGS_MODULE"] = "config.settings_accounting_test"
        env["ACCOUNTING_BACKUP_ENABLED"] = "no"
        env["ACCOUNTING_BACKUP_RETENTION_ENABLED"] = "no"
        result = subprocess.run([sys.executable, "manage.py", "test",
            "accounting.test_backup_retention",
            "accounting.test_hosted_retention_safety",
            "accounting.test_backup_run_history",
            "--settings=config.settings_accounting_test", "--noinput"], env=env)
        if result.returncode:
            raise CommandError("Isolated backup safety tests failed.")
        self.stdout.write(self.style.SUCCESS("Backup safety verification passed."))
