"""Customer server, step 3: ``migrate_tenants``, ``build.sh``, nightly jobs per client, per-client backup and restore.

The first groups run on any database: they patch ``as_tenant`` (closing the SQLite test connection would destroy it).
The PostgreSQL group provisions real client databases with ``provision_tenant --skip-migrate`` as a NON-superuser admin
(the CI user is a superuser and is used only to set up and tear down) and runs ONE real migrate for the whole file.
"""

import contextlib
import gzip
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path
from unittest import mock, skipUnless

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.http import Http404, HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from config import client_tenancy as tenancy
from config.client_tenancy import ClientTenantMiddleware, current_tenant
from config.nightly import nightly

REPO = Path(__file__).resolve().parent.parent


def entry(slug, hosts):
    return {"hosts": hosts, "db": f"t_{slug}", "user": f"t_{slug}"}


def host_of(slug):
    return slug.replace("_", "-") + ".citest.example"  # host names have no underscores


def run(name, *args):
    out, err = io.StringIO(), io.StringIO()
    try:
        call_command(name, *args, stdout=out, stderr=err)
    finally:
        run.output = out.getvalue() + err.getvalue()
    return out.getvalue()


SLUGS = ("alpha", "bravo", "charlie")
PASSWORDS = {tenancy.password_variable(slug): f"pw-{slug}-secret" for slug in SLUGS}
PASSWORDS.update({tenancy.secret_key_variable(slug): f"key-{slug}-".ljust(64, "x") for slug in SLUGS})


@contextlib.contextmanager
def registry(slugs=SLUGS):
    raw = json.dumps({slug: entry(slug, [host_of(slug)]) for slug in slugs})
    with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=raw), mock.patch.dict(os.environ, PASSWORDS):
        yield


@contextlib.contextmanager
def fake_tenants(seen):
    """No database: ``as_tenant`` just records which client is current, the marker check passes."""

    @contextlib.contextmanager
    def fake(tenant):
        seen.append(tenant.slug)
        yield mock.MagicMock()

    with mock.patch.object(tenancy, "as_tenant", fake), mock.patch.object(ClientTenantMiddleware, "_verify"):
        yield


class CommandsRefuseTests(SimpleTestCase):
    def test_every_command_refuses_when_tenancy_is_off(self):
        for args in (("migrate_tenants",), ("backup_tenants",), ("tenant_command", "alpha", "check")):
            with self.subTest(command=args[0]), override_settings(CLIENT_TENANCY=False):
                with self.assertRaisesMessage(CommandError, "CLIENT_TENANCY is off"):
                    run(*args)

    def test_an_invalid_registry_is_a_command_error(self):
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS="{not json"):
            with self.assertRaisesMessage(CommandError, "CLIENT_TENANTS is invalid"):
                run("migrate_tenants")

    def test_unknown_tenant_lists_the_known_ones_and_runs_nothing(self):
        seen = []
        with registry(), fake_tenants(seen), mock.patch("settings_core.management.commands.migrate_tenants.call_command") as migrate:
            with self.assertRaises(CommandError) as caught:
                run("migrate_tenants", "--tenant", "nosuchclient")
        self.assertIn("Unknown client 'nosuchclient'", str(caught.exception))
        self.assertIn("alpha, bravo, charlie", str(caught.exception))
        self.assertEqual((seen, migrate.call_count), ([], 0))

    def test_provision_tenant_still_has_as_tenant_and_the_same_refusals(self):
        from settings_core.management.commands import provision_tenant

        self.assertIs(provision_tenant.as_tenant, tenancy.as_tenant)
        with registry():
            with self.assertRaisesMessage(CommandError, "Unknown client 'nosuchclient'"):
                run("provision_tenant", "nosuchclient")


class MigrateTenantsTests(SimpleTestCase):
    def test_each_client_is_migrated_in_slug_order_and_all_are_reported_ok(self):
        seen, migrated = [], []
        with registry(("charlie", "alpha", "bravo")), fake_tenants(seen), mock.patch(
            "settings_core.management.commands.migrate_tenants.call_command",
            side_effect=lambda *a, **k: migrated.append((seen[-1], a, k["interactive"])),
        ):
            output = run("migrate_tenants")
        self.assertEqual(seen, ["alpha", "bravo", "charlie"])
        self.assertEqual(migrated, [(slug, ("migrate",), False) for slug in seen])
        self.assertEqual(output, "OK alpha\nOK bravo\nOK charlie\n")

    def test_tenant_option_does_only_that_client(self):
        seen = []
        with registry(), fake_tenants(seen), mock.patch("settings_core.management.commands.migrate_tenants.call_command"):
            output = run("migrate_tenants", "--tenant", "bravo")
        self.assertEqual((seen, output), (["bravo"], "OK bravo\n"))

    def test_a_failing_client_does_not_stop_the_others_and_the_command_fails_at_the_end(self):
        seen, migrated = [], []

        def migrate(*args, **kwargs):
            if seen[-1] == "bravo":
                raise RuntimeError(f"boom host=db.internal password={PASSWORDS['TENANT_BRAVO_DB_PASSWORD']}")
            migrated.append(seen[-1])

        with registry(), fake_tenants(seen), mock.patch(
            "settings_core.management.commands.migrate_tenants.call_command", side_effect=migrate
        ), self.assertLogs("config.client_tenancy", "ERROR"):
            with self.assertRaises(CommandError) as caught:
                run("migrate_tenants")
        self.assertEqual(seen, ["alpha", "bravo", "charlie"])  # charlie was still attempted after bravo failed
        self.assertEqual(migrated, ["alpha", "charlie"])
        self.assertEqual(run.output, "OK alpha\nFAILED bravo (RuntimeError)\nOK charlie\n")
        self.assertEqual(str(caught.exception), "migrate failed for 1 of 3 clients: bravo.")

    def test_a_failed_marker_check_is_a_failure_and_nothing_is_migrated(self):
        seen = []
        with registry(), fake_tenants(seen), mock.patch.object(
            ClientTenantMiddleware, "_verify", side_effect=tenancy.MarkerMismatch("host=secret.internal")
        ), mock.patch("settings_core.management.commands.migrate_tenants.call_command") as migrate, self.assertLogs(
            "config.client_tenancy", "ERROR"
        ):
            with self.assertRaises(CommandError):
                run("migrate_tenants")
        self.assertEqual(migrate.call_count, 0)
        self.assertEqual(run.output, "FAILED alpha (MarkerMismatch)\nFAILED bravo (MarkerMismatch)\nFAILED charlie (MarkerMismatch)\n")


MIGRATE_MODULE = "settings_core.management.commands.migrate_tenants"


class ProvisionMissingTests(SimpleTestCase):
    """``migrate_tenants --provision-missing`` without a database: which command runs for which client."""

    def run_it(self, existing, *args, side_effect=None):
        seen, calls = [], []

        def fake_call(*a, **k):
            calls.append(a)
            if side_effect:
                side_effect(*a, **k)

        with registry(), fake_tenants(seen), mock.patch(f"{MIGRATE_MODULE}.provisioned_slugs", return_value=existing) as check, \
                mock.patch(f"{MIGRATE_MODULE}.call_command", side_effect=fake_call):
            try:
                output = run("migrate_tenants", *args)
            finally:
                run.check = check
        return output, calls, seen

    def test_missing_clients_are_provisioned_and_existing_ones_are_only_migrated(self):
        output, calls, seen = self.run_it({"alpha", "charlie"}, "--provision-missing")
        self.assertEqual(calls, [("migrate",), ("provision_tenant", "bravo"), ("migrate",)])
        self.assertEqual(seen, ["alpha", "charlie"])  # bravo is provisioned as the ADMIN, not as itself: no as_tenant
        self.assertEqual(output, "OK alpha\nOK bravo (provisioned)\nOK charlie\n")
        run.check.assert_called_once()

    def test_without_the_flag_nothing_is_checked_or_provisioned(self):
        output, calls, seen = self.run_it({"alpha"})
        self.assertEqual(calls, [("migrate",)] * 3)
        self.assertEqual(output, "OK alpha\nOK bravo\nOK charlie\n")
        run.check.assert_not_called()

    def test_tenant_option_limits_what_is_checked_and_provisioned(self):
        output, calls, seen = self.run_it(set(), "--provision-missing", "--tenant", "bravo")
        self.assertEqual((calls, output), ([("provision_tenant", "bravo")], "OK bravo (provisioned)\n"))

    def test_a_failed_provisioning_does_not_stop_the_others_and_leaks_nothing(self):
        def boom(name, *args, **kwargs):
            if name == "provision_tenant" and args[0] == "alpha":
                raise CommandError(f"Provisioning failed host=db.internal password={PASSWORDS['TENANT_ALPHA_DB_PASSWORD']}")

        with self.assertLogs(MIGRATE_MODULE, "ERROR"):
            with self.assertRaises(CommandError) as caught:
                self.run_it({"charlie"}, "--provision-missing", side_effect=boom)
        self.assertEqual(run.output, "FAILED alpha (CommandError)\nOK bravo (provisioned)\nOK charlie\n")
        self.assertEqual(str(caught.exception), "migrate failed for 1 of 3 clients: alpha.")

    def test_an_existing_client_that_fails_to_migrate_is_still_reported(self):
        def boom(name, *args, **kwargs):
            if name == "migrate":
                raise RuntimeError("boom")

        with self.assertLogs("config.client_tenancy", "ERROR"), self.assertRaises(CommandError):
            self.run_it({"alpha", "bravo", "charlie"}, "--provision-missing", side_effect=boom)
        self.assertEqual(run.output, "FAILED alpha (RuntimeError)\nFAILED bravo (RuntimeError)\nFAILED charlie (RuntimeError)\n")

    def test_the_existence_check_needs_postgresql(self):
        from settings_core.management.commands.migrate_tenants import provisioned_slugs

        if connections["default"].vendor == "postgresql":
            self.skipTest("the default database here is PostgreSQL")
        with self.assertRaisesMessage(CommandError, "needs PostgreSQL"):
            provisioned_slugs([])

    def test_a_broken_admin_connection_is_one_clear_error_without_details(self):
        with registry(), mock.patch(f"{MIGRATE_MODULE}.provisioned_slugs", side_effect=RuntimeError("host=db.internal pw=x")), \
                self.assertLogs(MIGRATE_MODULE, "ERROR"):
            with self.assertRaises(CommandError) as caught:
                run("migrate_tenants", "--provision-missing")
        self.assertNotIn("db.internal", str(caught.exception))
        self.assertIn("RuntimeError", str(caught.exception))

    def test_tenant_command_passes_bootstrap_clients_options_through(self):
        # The first owner account of a client: tenant_command <slug> bootstrap_client --display-name ... --username ...
        seen = []
        with registry(), fake_tenants(seen), mock.patch("settings_core.management.commands.tenant_command.call_command") as inner:
            run("tenant_command", "bravo", "bootstrap_client", "--display-name", "Shop B", "--client-code", "B-001", "--username", "owner")
        self.assertEqual(seen, ["bravo"])
        self.assertEqual(inner.call_args.args, ("bootstrap_client", "--display-name", "Shop B", "--client-code", "B-001", "--username", "owner"))


class BackupAndTenantCommandTests(SimpleTestCase):
    def test_each_client_backs_up_into_its_own_folder_with_the_existing_command(self):
        seen, calls = [], []
        with registry(), fake_tenants(seen), mock.patch(
            "settings_core.management.commands.backup_tenants.call_command",
            side_effect=lambda name, **kw: calls.append((seen[-1], name, kw["dir"], kw["keep"])),
        ):
            run("backup_tenants", "--dir", "/var/backups-x", "--keep", "3")
        self.assertEqual(calls, [(slug, "backup_data", f"/var/backups-x/{slug}", 3) for slug in SLUGS])

    def test_tenant_option_backs_up_one_client_and_a_failure_is_reported(self):
        seen = []
        with registry(), fake_tenants(seen), mock.patch(
            "settings_core.management.commands.backup_tenants.call_command", side_effect=OSError("disk full at /secret/path")
        ), self.assertLogs("config.client_tenancy", "ERROR"):
            with self.assertRaisesMessage(CommandError, "Backup failed for 1 of 1 clients: charlie."):
                run("backup_tenants", "--tenant", "charlie", "--dir", "/x")
        self.assertEqual((seen, run.output), (["charlie"], "FAILED charlie (OSError)\n"))

    def test_drive_mode_runs_the_nightly_upload_for_each_client(self):
        seen, forced = [], []
        with registry(), fake_tenants(seen), mock.patch(
            "settings_core.drive_backup.run_nightly", side_effect=lambda force: forced.append((seen[-1], force)) or {"status": "uploaded"}
        ):
            run("backup_tenants", "--drive", "--force")
        self.assertEqual(forced, [(slug, True) for slug in SLUGS])
        self.assertIn("  alpha: status: uploaded", run.output)

    def test_force_needs_drive(self):
        with registry(), self.assertRaisesMessage(CommandError, "--force only goes with --drive"):
            run("backup_tenants", "--force")

    def test_tenant_command_runs_one_command_with_its_arguments_as_that_client_only(self):
        seen, calls = [], []
        with registry(), fake_tenants(seen), mock.patch(
            "settings_core.management.commands.tenant_command.call_command",
            side_effect=lambda name, *a, **kw: calls.append((seen[-1], name, a)),
        ):
            run("tenant_command", "bravo", "loaddata", "--ignorenonexistent", "/x/backup.json.gz")
        self.assertEqual(calls, [("bravo", "loaddata", ("--ignorenonexistent", "/x/backup.json.gz"))])
        self.assertEqual(seen, ["bravo"])

    def test_tenant_command_needs_a_slug_and_a_command(self):
        with registry(), self.assertRaisesMessage(CommandError, "Usage: tenant_command"):
            run("tenant_command", "bravo")


class NightlyTokenTests(SimpleTestCase):
    """The token is still checked before anything runs (the host only picks the database)."""

    def call(self, **headers):
        return nightly(RequestFactory().get("/ops/nightly/", **headers))

    def test_wrong_missing_or_unset_token_is_404_and_runs_nothing(self):
        with mock.patch("settings_core.drive_backup.run_nightly") as backup:
            with override_settings(NIGHTLY_TOKEN="right"):
                for headers in ({}, {"HTTP_X_HESBA_TOKEN": "wrong"}):
                    with self.subTest(headers=headers), self.assertRaises(Http404):
                        self.call(**headers)
            with override_settings(NIGHTLY_TOKEN=""), self.assertRaises(Http404):
                self.call(HTTP_X_HESBA_TOKEN="")
        self.assertEqual(backup.call_count, 0)

    def test_the_right_token_runs_it(self):
        with override_settings(NIGHTLY_TOKEN="right"), mock.patch(
            "settings_core.drive_backup.run_nightly", return_value={"status": "skipped"}
        ) as backup:
            response = self.call(HTTP_X_HESBA_TOKEN="right")
        self.assertEqual((response.status_code, json.loads(response.content), backup.call_count), (200, {"status": "skipped"}, 1))


@skipUnless(os.name == "posix" and shutil.which("bash"), "needs bash")
class BuildScriptTests(SimpleTestCase):
    """Run the real build.sh with fake ``python`` and ``pip`` that only log their arguments."""

    def build(self, **env):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "log"
            for name in ("python", "pip"):
                fake = Path(folder) / name
                fake.write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> "{log}"\n')
                fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            full = {"PATH": f"{folder}:{os.environ['PATH']}", "HOME": folder}
            full.update(env)
            subprocess.run(["bash", str(REPO / "build.sh")], cwd=REPO, env=full, check=True, capture_output=True)
            return log.read_text().splitlines()

    def test_without_tenancy_it_runs_the_plain_migrate(self):
        for value in ({}, {"CLIENT_TENANCY": "false"}, {"CLIENT_TENANCY": "0"}, {"CLIENT_TENANCY": ""}):
            with self.subTest(env=value):
                commands = self.build(**value)
                self.assertIn("python manage.py migrate --noinput", commands)
                self.assertNotIn("python manage.py migrate_tenants", commands)
                self.assertEqual(commands[-1], "python manage.py check --deploy --fail-level ERROR")

    def test_with_tenancy_it_runs_no_migration_at_all(self):
        # Migrating (and provisioning) moves to the pre-deploy command: render.clients.yaml, preDeployCommand.
        for value in ("true", "TRUE", "1", "yes", "y", "on", "t"):
            with self.subTest(CLIENT_TENANCY=value):
                commands = self.build(CLIENT_TENANCY=value)
                self.assertEqual(commands, [
                    "pip install -r requirements.txt",
                    "python manage.py collectstatic --noinput",
                    "python manage.py check --deploy --fail-level ERROR",
                ])
                self.assertFalse([c for c in commands if "migrate" in c])

    def test_the_accepted_values_are_exactly_the_ones_settings_accepts(self):
        import decouple

        script = (REPO / "build.sh").read_text()
        match = re.search(r'CLIENT_TENANCY:-\}[^\n]*\bin\s+([a-z0-9|]+)\)', script)
        self.assertEqual(set(match.group(1).split("|")), set(decouple.TRUE_VALUES))


def _postgres():
    return connections["default"].vendor == "postgresql"


@skipUnless(_postgres(), "needs PostgreSQL")
class PostgresStep3Tests(SimpleTestCase):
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
    def setUpClass(cls):
        super().setUpClass()
        from psycopg import sql

        unique = f"{os.getpid()}x{uuid.uuid4().hex[:6]}"
        cls.admin = f"citest_adm3_{unique}"
        cls.admin_password = f"pw-{uuid.uuid4().hex}"
        # Sorted: a (real, migrated once), b (registered but never created, so it fails), c (real, never migrated).
        cls.slugs = tuple(f"citest_{letter}3{unique}" for letter in "abc")
        cls.passwords = {slug: f"pw-{uuid.uuid4().hex}" for slug in cls.slugs}
        cls.provisioned = (cls.slugs[0], cls.slugs[2])
        # d: registered but neither role nor database exist; only --provision-missing creates it.
        cls.fresh = f"citest_d3{unique}"
        cls.passwords[cls.fresh] = f"pw-{uuid.uuid4().hex}"
        try:
            with cls._super() as superuser:
                superuser.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(cls.admin)))
                superuser.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER CREATEROLE CREATEDB PASSWORD {}").format(
                    sql.Identifier(cls.admin), sql.Literal(cls.admin_password)))
            for slug in cls.provisioned:
                cls._provision(slug)
        except BaseException:
            cls._cleanup()
            raise

    @classmethod
    def _provision(cls, slug):
        connection = connections["default"]
        original = connection.settings_dict
        connection.close()
        connection.settings_dict = {**original, "USER": cls.admin, "PASSWORD": cls.admin_password}
        try:
            with cls.configured():
                call_command("provision_tenant", slug, "--skip-migrate", stdout=io.StringIO())
        finally:
            connection.close()
            connection.settings_dict = original

    @classmethod
    def _cleanup(cls):
        from psycopg import sql

        with cls._super() as superuser:
            for slug in (*cls.slugs, cls.fresh):
                name = sql.Identifier(f"t_{slug}")
                superuser.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
                superuser.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(name))
            superuser.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(cls.admin)))

    @classmethod
    def tearDownClass(cls):
        try:
            cls._cleanup()
        finally:
            super().tearDownClass()

    @classmethod
    @contextlib.contextmanager
    def configured(cls, extra=()):
        slugs = (*cls.slugs, *extra)
        raw = json.dumps({slug: entry(slug, [host_of(slug)]) for slug in slugs})
        env = {tenancy.password_variable(slug): cls.passwords[slug] for slug in slugs}
        env.update({tenancy.secret_key_variable(slug): f"key-{slug}-".ljust(64, "x") for slug in slugs})
        # The unprovisioned client has a password that no role holds: connecting as it must fail.
        env[tenancy.password_variable(cls.slugs[1])] = "wrong-" + cls.passwords[cls.slugs[1]]
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=raw), mock.patch.dict(os.environ, env):
            yield

    def tenant_conn(self, slug):
        import psycopg

        settings = connections["default"].settings_dict
        return psycopg.connect(
            host=settings.get("HOST") or None, port=settings.get("PORT") or None, user=f"t_{slug}",
            password=self.passwords[slug], dbname=f"t_{slug}", autocommit=True,
        )

    def assertRestored(self, original):
        connection = connections["default"]
        self.assertIs(connection.settings_dict, original)
        self.assertIsNone(current_tenant())

    # -- tests -----------------------------------------------------------------------------------

    def test_each_client_is_migrated_on_its_own_database_and_a_broken_one_does_not_stop_the_rest(self):
        a, b, c = self.slugs
        original = connections["default"].settings_dict
        where = []

        def fake_migrate(*args, **kwargs):
            with connections["default"].cursor() as cursor:
                cursor.execute("SELECT current_database(), current_user")
                where.append(cursor.fetchone() + (current_tenant(),))

        with self.configured(), mock.patch(
            "settings_core.management.commands.migrate_tenants.call_command", side_effect=fake_migrate
        ), self.assertLogs("config.client_tenancy", "ERROR"):
            with self.assertRaisesMessage(CommandError, f"migrate failed for 1 of 3 clients: {b}."):
                run("migrate_tenants")
        # a and c ran, each on its own database as its own user; b (cannot connect) was reported and skipped.
        self.assertEqual(where, [(f"t_{a}", f"t_{a}", a), (f"t_{c}", f"t_{c}", c)])
        lines = run.output.splitlines()
        self.assertEqual(lines[0], f"OK {a}")
        self.assertRegex(lines[1], rf"^FAILED {b} \(OperationalError(, SQLSTATE \w+)?\)$")
        self.assertEqual(lines[2], f"OK {c}")
        # Nothing about the connection leaked into the output.
        settings = connections["default"].settings_dict
        leaks = [*self.passwords.values(), self.admin_password, str(settings.get("HOST") or ""), f"port {settings.get('PORT')}"]
        for secret in leaks:
            if secret and secret != "port None":
                self.assertNotIn(secret, run.output)
        self.assertRestored(original)

    def test_provision_missing_creates_a_new_client_as_a_non_superuser_admin_and_is_idempotent(self):
        d = self.fresh
        connection = connections["default"]
        original = connection.settings_dict
        connection.close()
        connection.settings_dict = {**original, "USER": self.admin, "PASSWORD": self.admin_password}
        try:
            with self.configured(extra=(d,)):
                from settings_core.management.commands.migrate_tenants import provisioned_slugs

                tenants = tenancy.select_tenants(tenancy.command_registry())
                self.assertEqual(provisioned_slugs(tenants), set(self.provisioned))  # b and d do not exist
                run("migrate_tenants", "--provision-missing", "--tenant", d)  # one real provision + migrate
                self.assertIn(f"OK {d} (provisioned)", run.output.splitlines())
                self.assertEqual(provisioned_slugs(tenants), {*self.provisioned, d})
                run("migrate_tenants", "--provision-missing", "--tenant", d)  # now it exists: migrate only, nothing to apply
                self.assertTrue(run.output.rstrip().endswith(f"OK {d}"))
                self.assertNotIn("provisioned", run.output)
        finally:
            connection.close()
            connection.settings_dict = original
        with self.tenant_conn(d) as own:
            self.assertEqual(own.execute("SELECT current_database(), current_user").fetchone(), (f"t_{d}", f"t_{d}"))
            self.assertEqual({r[0] for r in own.execute("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")}, {f"t_{d}"})
            self.assertEqual(own.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = current_database()").fetchone()[0],
                             f"hesba-tenant:{d}")
        for secret in (self.passwords[d], self.admin_password):
            self.assertNotIn(secret, run.output)
        self.assertRestored(original)

    def test_one_real_migrate_then_backup_and_restore_of_that_one_client(self):
        from settings_core.models import SystemSetting

        a, b, c = self.slugs
        original = connections["default"].settings_dict
        with self.configured():
            run("migrate_tenants", "--tenant", a)
            # the output also holds migrate's own lines; the last one is ours
            self.assertTrue(run.output.rstrip().endswith(f"OK {a}"))
            with self.tenant_conn(a) as own:
                self.assertIsNotNone(own.execute("SELECT to_regclass('public.django_migrations')").fetchone()[0])
                owners = {row[0] for row in own.execute("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")}
                self.assertEqual(owners, {f"t_{a}"})
            with self.tenant_conn(c) as other:  # the other real client was not touched
                self.assertIsNone(other.execute("SELECT to_regclass('public.django_migrations')").fetchone()[0])

            # Backup of that one client: its own folder, its own rows, nobody else's.
            with tempfile.TemporaryDirectory() as folder:
                with tenancy.as_tenant(tenancy.command_registry()[a]):
                    SystemSetting.objects.create(key="citest.step3.marker", value="kept")
                run("backup_tenants", "--tenant", a, "--dir", folder)
                self.assertEqual([p.name for p in Path(folder).iterdir()], [a])
                (fixture,) = (Path(folder) / a).glob("hesba-*.json.gz")
                with gzip.open(fixture, "rt", encoding="utf-8") as handle:
                    rows = json.load(handle)
                self.assertIn("citest.step3.marker", {r["fields"].get("key") for r in rows if r["model"] == "settings_core.systemsetting"})
                # Restore into that client alone, after losing the row.
                with tenancy.as_tenant(tenancy.command_registry()[a]):
                    SystemSetting.objects.filter(key="citest.step3.marker").delete()
                    self.assertFalse(SystemSetting.objects.filter(key="citest.step3.marker").exists())
                run("tenant_command", a, "loaddata", str(fixture))
                with tenancy.as_tenant(tenancy.command_registry()[a]):
                    self.assertEqual(SystemSetting.objects.get(key="citest.step3.marker").value, "kept")
        self.assertRestored(original)

    def test_a_nightly_request_on_host_a_runs_against_database_a(self):
        a, b, c = self.slugs
        original = connections["default"].settings_dict
        seen = []

        def fake_run_nightly(*args, **kwargs):
            with connections["default"].cursor() as cursor:
                cursor.execute("SELECT current_database()")
                database = cursor.fetchone()[0]
            seen.append((database, current_tenant()))
            return {"status": database}

        with self.configured(), override_settings(NIGHTLY_TOKEN="nightly-token"), mock.patch(
            "settings_core.drive_backup.run_nightly", side_effect=fake_run_nightly
        ):
            middleware = ClientTenantMiddleware(nightly)

            def request(slug, token="nightly-token"):
                extra = {"HTTP_X_HESBA_TOKEN": token} if token else {}
                return middleware(RequestFactory().get("/ops/nightly/", HTTP_HOST=host_of(slug), **extra))

            for slug in (a, c, a):
                response = request(slug)
                self.assertEqual(json.loads(response.content), {"status": f"t_{slug}"})
            self.assertEqual(seen, [(f"t_{a}", a), (f"t_{c}", c), (f"t_{a}", a)])
            # A wrong or missing token on a known client host is a 404 and the job never runs.
            for token in ("wrong", ""):
                with self.subTest(token=token), self.assertRaises(Http404):
                    request(a, token)
            self.assertEqual(len(seen), 3)
            # An unknown host never reaches the job at all.
            stranger = middleware(RequestFactory().get("/ops/nightly/", HTTP_HOST="stranger.citest.example",
                                                       HTTP_X_HESBA_TOKEN="nightly-token"))
            self.assertEqual(stranger.status_code, 404)
            self.assertEqual(len(seen), 3)
        self.assertRestored(original)
