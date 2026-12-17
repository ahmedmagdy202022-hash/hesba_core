"""``provision_tenant`` (customer server, step 2).

The first group runs on any database (the command refuses before it touches one). The PostgreSQL group runs the
command as an ADMIN that is NOT a superuser (CREATEROLE + CREATEDB only, as on Render, PostgreSQL 16): the CI user is
a superuser and would hide every privilege problem, so it is used here only to set up and tear down.
"""

import contextlib
import io
import json
import os
import uuid
from unittest import mock, skipUnless

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from config import client_tenancy as tenancy
from config.client_tenancy import ClientTenantMiddleware, current_tenant


def entry(slug, hosts):
    return {"hosts": hosts, "db": f"t_{slug}", "user": f"t_{slug}"}


def _postgres():
    return connections["default"].vendor == "postgresql"


class RefusalTests(SimpleTestCase):
    """No database is needed: the command refuses before connecting."""

    def run_command(self, *args):
        return call_command("provision_tenant", *args, stdout=io.StringIO(), stderr=io.StringIO())

    def test_refuses_when_tenancy_is_off(self):
        with override_settings(CLIENT_TENANCY=False):
            with self.assertRaisesMessage(CommandError, "CLIENT_TENANCY is off"):
                self.run_command("alpha")

    def test_unknown_slug_is_refused_and_known_ones_are_listed(self):
        raw = json.dumps({"alpha": entry("alpha", ["alpha.example"])})
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=raw), mock.patch.dict(
            os.environ, {"TENANT_ALPHA_DB_PASSWORD": "pw", "TENANT_ALPHA_SECRET_KEY": "k" * 60}
        ):
            with self.assertRaises(CommandError) as caught:
                self.run_command("nosuchclient")
        self.assertIn("Unknown client 'nosuchclient'", str(caught.exception))
        self.assertIn("alpha", str(caught.exception))

    def test_an_invalid_registry_is_a_command_error(self):
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS="{not json"):
            with self.assertRaisesMessage(CommandError, "CLIENT_TENANTS is invalid"):
                self.run_command("alpha")

    def test_a_missing_password_is_a_command_error_naming_the_variable_only(self):
        raw = json.dumps({"alpha": entry("alpha", ["alpha.example"])})
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=raw), mock.patch.dict(os.environ):
            os.environ.pop("TENANT_ALPHA_DB_PASSWORD", None)
            os.environ["TENANT_ALPHA_SECRET_KEY"] = "k" * 60
            with self.assertRaisesMessage(CommandError, "TENANT_ALPHA_DB_PASSWORD"):
                self.run_command("alpha")


@skipUnless(_postgres(), "needs PostgreSQL")
class PostgresProvisionTests(SimpleTestCase):
    databases = {"default"}

    @classmethod
    def _super(cls):
        import psycopg

        settings = connections["default"].settings_dict
        return psycopg.connect(
            host=settings.get("HOST") or None, port=settings.get("PORT") or None, user=settings["USER"],
            password=settings.get("PASSWORD") or None, dbname="postgres", autocommit=True,
        )

    @classmethod
    def _connect(cls, user, password, dbname):
        import psycopg

        settings = connections["default"].settings_dict
        return psycopg.connect(
            host=settings.get("HOST") or None, port=settings.get("PORT") or None, user=user, password=password,
            dbname=dbname, autocommit=True,
        )

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from psycopg import sql

        cls.unique = f"{os.getpid()}x{uuid.uuid4().hex[:6]}"
        cls.admin = f"citest_adm_{cls.unique}"
        cls.admin_password = f"pw-{uuid.uuid4().hex}"
        cls.weak_admin = f"citest_weak_{cls.unique}"  # CREATEROLE but not CREATEDB
        cls.slugs = []
        cls.counter = 0
        try:
            with cls._super() as superuser:
                for name, attributes in ((cls.admin, "CREATEROLE CREATEDB"), (cls.weak_admin, "CREATEROLE")):
                    superuser.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))
                    superuser.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER {} PASSWORD {}").format(
                        sql.Identifier(name), sql.SQL(attributes), sql.Literal(cls.admin_password)))
        except BaseException:
            cls._cleanup()
            raise

    @classmethod
    def _cleanup(cls):
        from psycopg import sql

        with cls._super() as superuser:
            for slug in cls.slugs:
                name = sql.Identifier(f"t_{slug}")
                superuser.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
                superuser.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(name))
            for name in (cls.admin, cls.weak_admin):
                superuser.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))

    @classmethod
    def tearDownClass(cls):
        try:
            cls._cleanup()
        finally:
            super().tearDownClass()

    # -- helpers ---------------------------------------------------------------------------------

    def new_slug(self):
        type(self).counter += 1
        slug = f"citest_p{self.unique}n{self.counter}"
        self.slugs.append(slug)
        self.passwords = getattr(self, "passwords", {})
        self.passwords[slug] = f"pw-{uuid.uuid4().hex}"
        return slug

    @contextlib.contextmanager
    def configured(self, slug):
        raw = json.dumps({slug: entry(slug, [slug.replace("_", "-") + ".citest.example"])})
        env = {tenancy.password_variable(slug): self.passwords[slug], tenancy.secret_key_variable(slug): "k" * 60}
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=raw), mock.patch.dict(os.environ, env):
            yield

    def provision(self, slug, *args, admin=None, password=None):
        """Run the command with ``connections["default"]`` pointed at a non-superuser admin, as the middleware swaps."""

        connection = connections["default"]
        original = connection.settings_dict
        out, err = io.StringIO(), io.StringIO()
        connection.close()
        connection.settings_dict = {**original, "USER": admin or self.admin, "PASSWORD": password or self.admin_password}
        try:
            with self.configured(slug):
                call_command("provision_tenant", slug, *args, stdout=out, stderr=err)
        finally:
            connection.close()
            connection.settings_dict = original
        self.assertIs(connection.settings_dict, original)
        self.assertIsNone(current_tenant())
        for text in (out.getvalue(), err.getvalue()):
            self.assertNotIn(self.passwords[slug], text)
        return out.getvalue()

    def as_tenant(self, slug):
        return self._connect(f"t_{slug}", self.passwords[slug], f"t_{slug}")

    def assertProvisioned(self, slug):
        import psycopg

        name = f"t_{slug}"
        with self._super() as superuser:
            role = superuser.execute(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolcanlogin FROM pg_roles WHERE rolname = %s", (name,)
            ).fetchone()
            self.assertEqual(role, (False, False, False, True))
            owner, comment, acl = superuser.execute(
                "SELECT pg_get_userbyid(d.datdba), shobj_description(d.oid, 'pg_database'), d.datacl "
                "FROM pg_database d WHERE d.datname = %s", (name,)
            ).fetchone()
            self.assertEqual(owner, name)
            self.assertEqual(comment, f"hesba-tenant:{slug}")
            self.assertIsNotNone(acl)  # a non-default ACL: PUBLIC's implicit CONNECT is gone
            public_connect = superuser.execute(
                "SELECT count(*) FROM pg_database d, aclexplode(d.datacl) a "
                "WHERE d.datname = %s AND a.grantee = 0 AND a.privilege_type = 'CONNECT'", (name,)
            ).fetchone()[0]
            self.assertEqual(public_connect, 0)
            grantees = {
                row[0] for row in superuser.execute(
                    "SELECT a.grantee::regrole::text FROM pg_database d, aclexplode(d.datacl) a "
                    "WHERE d.datname = %s AND a.privilege_type = 'CONNECT'", (name,)
                )
            }
            self.assertEqual(grantees, {name})
        # The admin that provisioned it can no longer connect: INHERIT FALSE means it did not inherit CONNECT.
        with self.assertRaises(psycopg.OperationalError):
            self._connect(self.admin, self.admin_password, name)
        # The tenant can.
        with self.as_tenant(slug) as own:
            self.assertEqual(own.execute("SELECT current_database(), current_user").fetchone(), (name, name))

    def assertMarkerPasses(self, slug):
        def view(request):
            with connections["default"].cursor() as cursor:
                cursor.execute("SELECT current_database(), current_user")
                return HttpResponse("|".join(cursor.fetchone()))

        with self.configured(slug):
            middleware = ClientTenantMiddleware(view)
            host = slug.replace("_", "-") + ".citest.example"
            response = middleware(RequestFactory().get("/probe/", HTTP_HOST=host))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode(), f"t_{slug}|t_{slug}")

    # -- tests -----------------------------------------------------------------------------------

    def test_provisions_everything_as_a_non_superuser_admin(self):
        slug = self.new_slug()
        with self._super() as superuser:
            admin_row = superuser.execute(
                "SELECT rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = %s", (self.admin,)
            ).fetchone()
        self.assertEqual(admin_row, (False, True, True))  # the premise of this whole class
        output = self.provision(slug, "--skip-migrate")
        self.assertEqual(output.strip(), f"Provisioned client {slug}.")
        self.assertProvisioned(slug)
        self.assertMarkerPasses(slug)

    def test_the_admin_may_set_role_but_does_not_inherit(self):
        slug = self.new_slug()
        self.provision(slug, "--skip-migrate")
        with self._super() as superuser:
            row = superuser.execute(
                "SELECT inherit_option, set_option FROM pg_auth_members "
                "WHERE roleid = %s::regrole AND member = %s::regrole AND set_option",
                (f"t_{slug}", self.admin),
            ).fetchone()
        self.assertEqual(row, (False, True))

    def test_running_it_twice_changes_nothing_and_does_not_fail(self):
        slug = self.new_slug()
        self.provision(slug, "--skip-migrate")
        self.provision(slug, "--skip-migrate")
        self.assertProvisioned(slug)
        with self._super() as superuser:
            grants = superuser.execute(
                "SELECT count(*) FROM pg_auth_members WHERE roleid = %s::regrole AND member = %s::regrole AND set_option",
                (f"t_{slug}", self.admin),
            ).fetchone()[0]
        self.assertEqual(grants, 1)

    def test_a_rerun_repairs_drift_and_keeps_the_password_in_sync(self):
        from psycopg import sql

        slug = self.new_slug()
        name = sql.Identifier(f"t_{slug}")
        self.provision(slug, "--skip-migrate")
        old_password = self.passwords[slug]
        with self._super() as superuser:
            superuser.execute(sql.SQL("ALTER ROLE {} PASSWORD 'something-else' CREATEDB").format(name))
            superuser.execute(sql.SQL("COMMENT ON DATABASE {} IS NULL").format(name))
            superuser.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO PUBLIC").format(name))
            superuser.execute(sql.SQL("ALTER DATABASE {} OWNER TO {}").format(name, sql.Identifier(self.admin)))
        # The environment now holds a rotated password; the rerun must make the role match it.
        self.passwords[slug] = f"pw-{uuid.uuid4().hex}"
        self.assertNotEqual(old_password, self.passwords[slug])
        self.provision(slug, "--skip-migrate")
        self.assertProvisioned(slug)

    def test_migrate_runs_as_the_tenant_so_it_owns_the_tables(self):
        slug = self.new_slug()
        self.provision(slug)
        self.assertProvisioned(slug)
        with self.as_tenant(slug) as own:
            self.assertIsNotNone(own.execute("SELECT to_regclass('public.django_migrations')").fetchone()[0])
            owners = {row[0] for row in own.execute("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")}
            self.assertEqual(owners, {f"t_{slug}"})
            applied = own.execute("SELECT count(*) FROM django_migrations").fetchone()[0]
            self.assertGreater(applied, 0)
        self.assertMarkerPasses(slug)
        # A second full run (migrate with nothing to do) is fine and still leaves everything the tenant's.
        self.provision(slug)
        self.assertProvisioned(slug)
        with self.as_tenant(slug) as own:
            self.assertEqual(
                {row[0] for row in own.execute("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")},
                {f"t_{slug}"},
            )
            self.assertEqual(own.execute("SELECT count(*) FROM django_migrations").fetchone()[0], applied)

    def test_an_admin_without_createdb_is_told_exactly_what_is_missing(self):
        slug = self.new_slug()
        with self.assertRaises(CommandError) as caught:
            self.provision(slug, "--skip-migrate", admin=self.weak_admin)
        message = str(caught.exception)
        self.assertIn(self.weak_admin, message)
        self.assertIn("lacks CREATEDB", message)
        self.assertNotIn("CREATEROLE and", message)
        with self._super() as superuser:  # nothing was created
            self.assertIsNone(superuser.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (f"t_{slug}",)).fetchone())
            self.assertIsNone(superuser.execute("SELECT 1 FROM pg_database WHERE datname = %s", (f"t_{slug}",)).fetchone())

    def test_a_client_role_that_became_a_superuser_is_refused_for_a_non_superuser_admin(self):
        from psycopg import sql

        slug = self.new_slug()
        self.provision(slug, "--skip-migrate")
        with self._super() as superuser:
            superuser.execute(sql.SQL("ALTER ROLE {} SUPERUSER").format(sql.Identifier(f"t_{slug}")))
        try:
            with self.assertRaisesMessage(CommandError, "is a superuser"):
                self.provision(slug, "--skip-migrate")
        finally:
            with self._super() as superuser:
                superuser.execute(sql.SQL("ALTER ROLE {} NOSUPERUSER").format(sql.Identifier(f"t_{slug}")))
