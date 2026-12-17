"""Run any management command as one client of the customer server (docs/CUSTOMER_SERVER.md, step 3).

``python manage.py tenant_command <slug> <command> [args...]``, for example ``tenant_command acme loaddata backup.json.gz``
(restore one client), ``tenant_command acme nightly_backup`` or ``tenant_command acme createsuperuser``. The command runs
with ``connections["default"]`` on that client's database and user, after the same marker check every request makes, and
touches no other client.
"""

import argparse

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from config import client_tenancy as tenancy


class Command(BaseCommand):
    help = "Run a management command as one client: tenant_command <slug> <command> [args...]."

    def add_arguments(self, parser):
        parser.add_argument("words", nargs=argparse.REMAINDER, metavar="slug command [args...]")

    def handle(self, *args, **options):
        words = options["words"]
        if len(words) < 2:
            raise CommandError("Usage: tenant_command <slug> <command> [args...]")
        slug, name, rest = words[0], words[1], words[2:]
        tenants = tenancy.select_tenants(tenancy.command_registry(), slug)
        failed = tenancy.run_for_each_tenant(tenants, lambda tenant: call_command(name, *rest, stdout=self.stdout), self.stdout)
        if failed:
            raise CommandError(f"{name} failed for client {slug!r}.")
