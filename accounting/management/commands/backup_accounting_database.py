"""Run through a dedicated scheduler using hosted accounting settings."""
from django.core.management.base import BaseCommand,CommandError
from accounting.database_backup import create_backup,BackupError
from accounting.backup_run_history import record_run
from django.utils import timezone

class Command(BaseCommand):
    help="Create and verify a private accounting database backup; --daily skips an already verified backup today."

    def add_arguments(self,parser):
        parser.add_argument("--daily",action="store_true")
        parser.add_argument("--retention",action="store_true",help="Preview scheduled cleanup; delete only if explicitly enabled in environment.")

    def handle(self,*args,**options):
        started = timezone.now()
        try:
            key=create_backup("scheduled backup",daily=options["daily"],retention=options["retention"])
        except BackupError as exc:
            if options['daily']:
                record_run(started, 'failed')
            raise CommandError(str(exc)) from None
        except Exception:
            if options['daily']:
                record_run(started, 'failed')
            raise CommandError("Backup failed; no verified archive is claimed.") from None
        if options['daily']:
            if not record_run(started, 'skipped' if key is None else 'verified', key or ''):
                self.stderr.write('Backup outcome recorded in scheduler output only; history storage unavailable.')
        if key is None:
            self.stdout.write("Verified daily backup already exists.")
        else:
            self.stdout.write(self.style.SUCCESS("Verified backup: "+key))
