"""Migrate every client of the customer server (docs/CUSTOMER_SERVER.md, steps 3 and 4).

``python manage.py migrate_tenants [--tenant <slug>] [--provision-missing]`` runs ``migrate`` for each client in
CLIENT_TENANTS, in slug order, as that client's own database user (``config.client_tenancy.as_tenant``), so new tables
belong to the client. Before each one it makes the same marker check every request makes, so a wrong registry entry can
never put a schema in a database that is not that client's.

``--provision-missing`` is what the deploy runs (``render.clients.yaml``: ``preDeployCommand``). A client whose role or
database does not exist yet is provisioned instead (``provision_tenant``: role, database, marker, then migrate), so adding
a client is "add it to the registry and redeploy". The existence check runs on the admin ``default`` connection, which is
the only one that can see it; a client that exists is just migrated, exactly as without the flag. Without the flag an
unprovisioned client fails here, as before.

One client failing does not stop the others: each gets an ``OK <slug>`` or ``FAILED <slug> (<error class>)`` line
(never a password, a host or an error message; the details go to the server log), and the command ends with a
CommandError, so the deploy stops, if any failed.

``build.sh`` does NOT run this: in tenancy mode it runs no migration at all, and the pre-deploy command does.
"""

import logging

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from config import client_tenancy as tenancy

logger = logging.getLogger(__name__)


def provisioned_slugs(tenants):
    """The slugs, among ``tenants``, whose role AND database both exist (read on the admin connection)."""

    admin = connections["default"]
    if admin.vendor != "postgresql":
        raise CommandError("--provision-missing needs PostgreSQL.")
    names = [tenant.user for tenant in tenants] + [tenant.db for tenant in tenants]
    with admin.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)", [names])
        roles = {row[0] for row in cursor.fetchall()}
        cursor.execute("SELECT datname FROM pg_database WHERE datname = ANY(%s)", [names])
        databases = {row[0] for row in cursor.fetchall()}
    return {tenant.slug for tenant in tenants if tenant.user in roles and tenant.db in databases}


class Command(BaseCommand):
    help = "Run migrate for every client on the customer server (or one with --tenant), each as that client's user."

    def add_arguments(self, parser):
        parser.add_argument("--tenant", default=None, metavar="SLUG", help="Only this client (default: all of them).")
        parser.add_argument(
            "--provision-missing", action="store_true",
            help="Provision (role, database, marker, migrate) a client that does not exist yet instead of failing.",
        )

    def handle(self, *args, **options):
        tenants = tenancy.select_tenants(tenancy.command_registry(), options["tenant"])
        verbosity = options["verbosity"]
        existing = None
        if options["provision_missing"]:
            try:
                existing = provisioned_slugs(tenants)
            except CommandError:
                raise
            except Exception as error:  # noqa: BLE001 - never the connection settings
                logger.exception("Could not check which clients exist")
                raise CommandError(
                    f"Could not check which clients already exist ({tenancy._describe_failure(error)})."
                ) from None

        def migrate(tenant):
            call_command("migrate", interactive=False, verbosity=verbosity, stdout=self.stdout)

        failed = []
        for tenant in tenants:
            if existing is not None and tenant.slug not in existing:
                try:
                    call_command("provision_tenant", tenant.slug, verbosity=verbosity, stdout=self.stdout)
                except Exception as error:  # noqa: BLE001 - reported per client; the loop must go on
                    logger.exception("Provisioning tenant %r failed", tenant.slug)
                    failed.append(tenant.slug)
                    self.stdout.write(f"FAILED {tenant.slug} ({tenancy._describe_failure(error)})\n")
                else:
                    self.stdout.write(f"OK {tenant.slug} (provisioned)\n")
            else:
                failed += tenancy.run_for_each_tenant([tenant], migrate, self.stdout)
        if failed:
            raise CommandError(f"migrate failed for {len(failed)} of {len(tenants)} clients: {', '.join(failed)}.")
