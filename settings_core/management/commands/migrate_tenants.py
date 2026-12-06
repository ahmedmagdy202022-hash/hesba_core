"""Migrate every client of the customer server (docs/CUSTOMER_SERVER.md, step 3).

``python manage.py migrate_tenants [--tenant <slug>]`` runs ``migrate`` for each client in CLIENT_TENANTS, in slug
order, as that client's own database user (``config.client_tenancy.as_tenant``), so new tables belong to the client.
Before each one it makes the same marker check every request makes, so a wrong registry entry can never put a schema
in a database that is not that client's.

One client failing does not stop the others: each gets an ``OK <slug>`` or ``FAILED <slug> (<error class>)`` line
(never a password, a host or an error message; the details go to the server log), and the command ends with a
CommandError, so ``build.sh`` stops the deploy, if any failed.

``build.sh`` runs this INSTEAD of the plain ``migrate`` when CLIENT_TENANCY is on: the admin ``default`` database holds
no application schema. A client must be provisioned first (``provision_tenant <slug>``); an unprovisioned one fails here.
"""

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from config import client_tenancy as tenancy


class Command(BaseCommand):
    help = "Run migrate for every client on the customer server (or one with --tenant), each as that client's user."

    def add_arguments(self, parser):
        parser.add_argument("--tenant", default=None, metavar="SLUG", help="Only this client (default: all of them).")

    def handle(self, *args, **options):
        tenants = tenancy.select_tenants(tenancy.command_registry(), options["tenant"])
        verbosity = options["verbosity"]

        def migrate(tenant):
            call_command("migrate", interactive=False, verbosity=verbosity, stdout=self.stdout)

        failed = tenancy.run_for_each_tenant(tenants, migrate, self.stdout)
        if failed:
            raise CommandError(f"migrate failed for {len(failed)} of {len(tenants)} clients: {', '.join(failed)}.")
