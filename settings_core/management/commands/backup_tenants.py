"""Back up each client of the customer server on its own (docs/CUSTOMER_SERVER.md, step 3).

``python manage.py backup_tenants [--tenant <slug>] [--dir D] [--keep N]`` runs the existing ``backup_data`` for each
client, as that client, so one client can be backed up (and restored) without touching another. Each client's files go
to ``<BACKUP_DIR or --dir>/<slug>/``: ``backup_data`` keeps only the newest N files in a folder, so a shared folder would
delete other clients' backups. The format is exactly ``backup_data``'s (fixtures, encrypted to that client's own key if
the client created one: the key lives in the client's own database).

``--drive`` does what ``nightly_backup`` does, for each client instead: the encrypted backup to that client's own Google
Drive (skipped if today's is already up; ``--force`` sends another). Nothing readable is ever uploaded.

Restore one client:  ``python manage.py tenant_command <slug> loaddata <file>.json.gz`` (after ``decrypt_backup`` if it
is encrypted; ``migrate_tenants --tenant <slug>`` first if the database is empty).
"""

from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from config import client_tenancy as tenancy


class Command(BaseCommand):
    help = "Back up each client on its own (backup_data per client, or --drive for the nightly Drive upload)."

    def add_arguments(self, parser):
        parser.add_argument("--tenant", default=None, metavar="SLUG", help="Only this client (default: all of them).")
        parser.add_argument("--dir", default=None, help="Parent of the per-client folders (default: BACKUP_DIR).")
        parser.add_argument("--keep", type=int, default=None, help="Override BACKUP_KEEP (per client).")
        parser.add_argument("--drive", action="store_true", help="Send the encrypted backup to each client's Google Drive.")
        parser.add_argument("--force", action="store_true", help="With --drive: upload even if today's is already there.")

    def handle(self, *args, **options):
        tenants = tenancy.select_tenants(tenancy.command_registry(), options["tenant"])
        if options["force"] and not options["drive"]:
            raise CommandError("--force only goes with --drive.")
        parent = Path(options["dir"] or settings.BACKUP_DIR)

        def backup(tenant):
            if options["drive"]:
                from settings_core.drive_backup import run_nightly

                report = run_nightly(force=options["force"])
                self.stdout.write(f"  {tenant.slug}: " + ", ".join(f"{key}: {value}" for key, value in report.items()))
            else:
                call_command("backup_data", dir=str(parent / tenant.slug), keep=options["keep"], stdout=self.stdout)

        failed = tenancy.run_for_each_tenant(tenants, backup, self.stdout)
        if failed:
            raise CommandError(f"Backup failed for {len(failed)} of {len(tenants)} clients: {', '.join(failed)}.")
