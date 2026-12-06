"""Provision one client of the customer server: role, database, ownership, marker, schema.

``python manage.py provision_tenant <slug>`` (docs/CUSTOMER_SERVER.md, step 2). It runs as the ADMIN user, the
ordinary ``default`` connection from DATABASE_URL. On Render that admin is not a superuser: it has CREATEROLE and
CREATEDB only (PostgreSQL 16), and the command is written, and tested, for exactly that.

Every step is idempotent, so running it again repairs drift and never breaks a provisioned client:

1. Role ``t_<slug>``: ``LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE``; created if missing, and its password and
   attributes re-applied if it exists (so the environment variable stays the source of truth).
2. PostgreSQL 16: the creator of a role gets ADMIN OPTION on it but not the right to SET ROLE to it, and both
   ``CREATE DATABASE ... OWNER`` and ``ALTER DATABASE ... OWNER TO`` need that right. So the admin grants
   itself ``t_<slug> WITH SET TRUE, INHERIT FALSE``. INHERIT FALSE keeps the admin from picking up the tenant's
   privileges (notably CONNECT) just by being a member: it can become the tenant, but is not the tenant.
3. Database ``t_<slug>`` owned by the role, then (as the tenant, via SET ROLE, because only the owner may do
   these) the marker comment ``hesba-tenant:<slug>``, ``REVOKE CONNECT ... FROM PUBLIC`` and
   ``GRANT CONNECT ... TO t_<slug>``.
4. ``migrate`` on that database as the tenant user, so its tables belong to the tenant.
5. The same marker check the middleware makes on every request.

The password comes from the registry (``TENANT_<SLUG>_DB_PASSWORD``) and is never printed or logged.
"""

import contextlib

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from config import client_tenancy as tenancy


@contextlib.contextmanager
def as_tenant(tenant):
    """Point ``connections["default"]`` at the tenant's database and user, exactly as the middleware does.

    The connection is closed before and after (so neither side ever reuses the other's session) and the original
    settings and the current-tenant marker are always restored."""

    connection = connections["default"]
    original = connection.settings_dict
    token = tenancy._current.set(tenant.slug)
    try:
        connection.close()
        connection.settings_dict = {**original, "NAME": tenant.db, "USER": tenant.user, "PASSWORD": tenant.password}
        yield connection
    finally:
        try:
            connection.close()
        finally:
            connection.settings_dict = original
            tenancy._current.reset(token)


class Command(BaseCommand):
    help = (
        "Create (or repair) one client's PostgreSQL role and database on the customer server, "
        "migrate it as the client's own user, and verify its marker. Safe to run again."
    )

    def add_arguments(self, parser):
        parser.add_argument("slug", help="Client slug, as in CLIENT_TENANTS.")
        parser.add_argument(
            "--skip-migrate", action="store_true",
            help="Only create/repair the role, database, ownership and marker; do not run migrate.",
        )

    # -- entry point ---------------------------------------------------------------------------------

    def handle(self, *args, **options):
        slug = options["slug"]
        tenant = self._tenant(slug)
        admin = connections["default"]
        if admin.vendor != "postgresql":
            raise CommandError("provision_tenant needs PostgreSQL.")
        if admin.in_atomic_block:
            raise CommandError("provision_tenant cannot run inside a transaction (CREATE DATABASE needs autocommit).")

        import psycopg

        try:
            with admin.cursor():  # opens the connection (Django puts it in autocommit)
                pass
            raw = admin.connection
            if not raw.autocommit:
                raise CommandError("The admin connection is not in autocommit mode.")
            self._check_admin(raw)
            self._role(raw, tenant)
            self._membership(raw, tenant)
            self._database(raw, tenant)
        except psycopg.Error as error:
            raise CommandError(f"Provisioning {slug!r} failed: {self._describe(error)}") from None

        if not options["skip_migrate"]:
            self._migrate(tenant, options["verbosity"])
        self._verify(tenant)
        self.stdout.write(self.style.SUCCESS(f"Provisioned client {slug}."))

    # -- checks --------------------------------------------------------------------------------------

    @staticmethod
    def _tenant(slug):
        if not getattr(settings, "CLIENT_TENANCY", False):
            raise CommandError("CLIENT_TENANCY is off; there is no customer-server registry to provision from.")
        try:
            registry = tenancy.build_registry(settings.CLIENT_TENANTS)
        except ImproperlyConfigured as error:
            raise CommandError(f"CLIENT_TENANTS is invalid: {error}") from None
        if slug not in registry:
            raise CommandError(f"Unknown client {slug!r}; known clients: {', '.join(sorted(registry))}.")
        return registry[slug]

    @staticmethod
    def _describe(error):
        diag = getattr(error, "diag", None)
        message = getattr(diag, "message_primary", None) or str(error).splitlines()[0]
        return f"{message} (SQLSTATE {getattr(error, 'sqlstate', None) or '?'})"

    @staticmethod
    def _check_admin(raw):
        row = raw.execute(
            "SELECT rolname, rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        if row is None:
            raise CommandError("Cannot read the admin role from pg_roles.")
        name, superuser, createrole, createdb = row
        if superuser:
            return
        missing = [label for label, held in (("CREATEROLE", createrole), ("CREATEDB", createdb)) if not held]
        if missing:
            raise CommandError(
                f"The admin database user {name!r} lacks {' and '.join(missing)}; "
                f"it needs both (or SUPERUSER) to provision clients."
            )

    # -- steps ---------------------------------------------------------------------------------------

    @staticmethod
    def _role(raw, tenant):
        from psycopg import sql

        role = sql.Identifier(tenant.user)
        existing = raw.execute("SELECT rolsuper FROM pg_roles WHERE rolname = %s", (tenant.user,)).fetchone()
        if existing is None:
            attributes = sql.SQL("LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE")
            verb = sql.SQL("CREATE")
        else:
            # PostgreSQL refuses ANY mention of the SUPERUSER attribute (even NOSUPERUSER) from a non-superuser,
            # so it is only named when the role really is one, and then only a superuser admin can fix it.
            if existing[0]:
                is_super = raw.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()[0]
                if not is_super:
                    raise CommandError(
                        f"The role {tenant.user!r} is a superuser, which a client role must never be, "
                        f"and only a superuser can change that."
                    )
                attributes = sql.SQL("LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE")
            else:
                attributes = sql.SQL("LOGIN NOCREATEDB NOCREATEROLE")
            verb = sql.SQL("ALTER")
        # A password cannot be a bind parameter in DDL, hence sql.Literal. It is never printed or logged, and only its
        # SCRAM verifier (computed here by libpq) is sent, so a server logging DDL never sees the plain password.
        verifier = raw.pgconn.encrypt_password(
            tenant.password.encode(), tenant.user.encode(), b"scram-sha-256"
        ).decode()
        raw.execute(sql.SQL("{verb} ROLE {role} {attributes} PASSWORD {password}").format(
            verb=verb, role=role, attributes=attributes, password=sql.Literal(verifier)))

    @staticmethod
    def _membership(raw, tenant):
        from psycopg import sql

        has_set = raw.execute(
            "SELECT 1 FROM pg_auth_members WHERE roleid = %s::regrole AND member = (SELECT oid FROM pg_roles "
            "WHERE rolname = current_user) AND set_option",
            (tenant.user,),
        ).fetchone()
        if not has_set:
            raw.execute(sql.SQL("GRANT {role} TO CURRENT_USER WITH SET TRUE, INHERIT FALSE").format(
                role=sql.Identifier(tenant.user)))

    @staticmethod
    def _database(raw, tenant):
        from psycopg import sql

        database = sql.Identifier(tenant.db)
        role = sql.Identifier(tenant.user)
        owner = raw.execute(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (tenant.db,)
        ).fetchone()
        if owner is None:
            raw.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(database, role))
        elif owner[0] != tenant.user:
            raw.execute(sql.SQL("ALTER DATABASE {} OWNER TO {}").format(database, role))
        # Only the owner may comment on a database or change its CONNECT privileges, and the admin is not the owner
        # (and, with INHERIT FALSE, does not inherit ownership): become the tenant for these statements.
        raw.execute(sql.SQL("SET ROLE {}").format(role))
        try:
            raw.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(database, sql.Literal(tenant.marker)))
            raw.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(database))
            raw.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, role))
        finally:
            raw.execute("RESET ROLE")

    def _migrate(self, tenant, verbosity):
        try:
            with as_tenant(tenant):
                call_command("migrate", interactive=False, verbosity=verbosity)
        except CommandError:
            raise
        except Exception as error:  # noqa: BLE001 - one clear message, and never the connection settings
            raise CommandError(f"migrate failed for client {tenant.slug!r}: {type(error).__name__}: {error}") from None

    @staticmethod
    def _verify(tenant):
        try:
            with as_tenant(tenant) as connection:
                tenancy.ClientTenantMiddleware._verify(connection, tenant)
        except Exception as error:  # noqa: BLE001
            raise CommandError(f"Marker check failed for client {tenant.slug!r}: {error}") from None
