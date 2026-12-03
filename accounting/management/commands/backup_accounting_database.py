"""Run through a dedicated scheduler using hosted accounting settings."""
from django.core.management.base import BaseCommand,CommandError
from accounting.database_backup import create_backup,BackupError

class Command(BaseCommand):
    help="Create and verify a private accounting database backup; --daily skips an already verified backup today."

    def add_arguments(self,parser):
        parser.add_argument("--daily",action="store_true")

    def handle(self,*args,**options):
        try:
            key=create_backup("scheduled backup",daily=options["daily"])
        except BackupError as exc:
            raise CommandError(str(exc)) from None
        except Exception:
            raise CommandError("Backup failed; no verified archive is claimed.") from None
        if key is None:
            self.stdout.write("Verified daily backup already exists.")
        else:
            self.stdout.write(self.style.SUCCESS("Verified backup: "+key))
