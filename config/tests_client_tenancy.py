"""CLIENT-TENANCY (customer server, step 1): registry, middleware, marker check, cache keys.

The first group runs on any database. The PostgreSQL group builds two real databases owned by two ordinary
(non-superuser) roles, as the customer server will have, and runs only when the default engine is PostgreSQL
(the CI job django-tests-postgres).
"""

import json
import os
import uuid
from unittest import mock, skipUnless

from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db import connections
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from config import client_tenancy as tenancy
from config.client_tenancy import ClientTenantMiddleware, build_registry, current_tenant, validate_startup

def secret_of(slug, tag="k"):
    """A valid (>= 50 characters) per-client SECRET_KEY, different for every slug and tag."""

    return f"{tag}-{slug}-secret-".ljust(64, "x")


PASSWORDS = {
    "TENANT_ALPHA_DB_PASSWORD": "pw-alpha", "TENANT_BETA_DB_PASSWORD": "pw-beta",
    "TENANT_ALPHA_SECRET_KEY": secret_of("alpha"), "TENANT_BETA_SECRET_KEY": secret_of("beta"),
}


def lookup(name):
    return PASSWORDS.get(name, "")


def entry(slug, hosts):
    return {"hosts": hosts, "db": f"t_{slug}", "user": f"t_{slug}"}


GOOD = {"alpha": entry("alpha", ["Shop.Alpha.example"]), "beta": entry("beta", ["beta.example", "www.beta.example"])}


class RegistryTests(SimpleTestCase):
    def test_valid_registry(self):
        tenants = build_registry(json.dumps(GOOD), lookup)
        self.assertEqual(set(tenants), {"alpha", "beta"})
        self.assertEqual(tenants["alpha"].hosts, ("shop.alpha.example",))  # lower-cased
        self.assertEqual(tenants["alpha"].password, "pw-alpha")
        self.assertEqual(tenants["alpha"].marker, "hesba-tenant:alpha")
        self.assertNotIn("pw-alpha", repr(tenants["alpha"]))

    def assertRejected(self, raw, lookup_=lookup, needle=""):
        with self.assertRaises(ImproperlyConfigured) as caught:
            build_registry(raw, lookup_)
        self.assertIn(needle, str(caught.exception))

    def test_bad_slugs(self):
        for slug in ("ab", "Alpha", "a-b-c", "x" * 31, "alpha beta", "ألف"):
            with self.subTest(slug=slug):
                self.assertRejected({slug: entry(slug, ["h.example"])})

    def test_slug_boundaries_are_accepted(self):
        slugs = ("abc", "a" * 30, "a_1")
        tenants = build_registry({slug: entry(slug, [f"host{i}.example"]) for i, slug in enumerate(slugs)}, lambda name: name.ljust(60, "x"))
        self.assertEqual(set(tenants), set(slugs))

    def test_a_trailing_newline_is_not_a_valid_slug(self):
        self.assertRejected({"abc\n": entry("abc\n", ["h.example"])})

    def test_db_and_user_must_equal_t_slug(self):
        for field in ("db", "user"):
            for value in ("alpha", "t_beta", "t_alpha ", "postgres"):
                bad = entry("alpha", ["a.example"])
                bad[field] = value
                with self.subTest(field=field, value=value):
                    self.assertRejected({"alpha": bad}, needle="t_alpha")

    def test_shape_errors(self):
        self.assertRejected("", needle="empty")
        self.assertRejected("{not json", needle="JSON")
        self.assertRejected("[]", needle="object")
        self.assertRejected("{}", needle="no client")
        self.assertRejected({"alpha": {"db": "t_alpha", "user": "t_alpha"}}, needle="exactly")
        self.assertRejected({"alpha": {**entry("alpha", ["a.example"]), "extra": 1}}, needle="exactly")
        self.assertRejected({"alpha": entry("alpha", [])}, needle="hosts")
        self.assertRejected({"alpha": entry("alpha", "a.example")}, needle="hosts")
        self.assertRejected('{"alpha": %s, "alpha": %s}' % (json.dumps(GOOD["alpha"]), json.dumps(GOOD["alpha"])), needle="twice")

    def test_bad_hosts(self):
        for host in ("a.example:8000", "https://a.example", "*.a.example", ".a.example", "a b.example", ""):
            with self.subTest(host=host):
                self.assertRejected({"alpha": entry("alpha", [host])}, needle="host name")

    def test_a_host_belongs_to_one_tenant_only(self):
        clash = {"alpha": entry("alpha", ["same.example"]), "beta": entry("beta", ["SAME.example"])}
        self.assertRejected(clash, needle="both")

    def test_same_host_twice_in_one_tenant_is_fine(self):
        tenants = build_registry({"alpha": entry("alpha", ["a.example", "A.example"])}, lookup)
        self.assertEqual(tenants["alpha"].hosts, ("a.example",))

    def test_password_must_be_present(self):
        self.assertRejected(GOOD, lambda name: "" if name == "TENANT_BETA_DB_PASSWORD" else lookup(name), needle="TENANT_BETA_DB_PASSWORD")

    def test_startup_refuses_sqlite_and_demo_sandboxes(self):
        sqlite = {"default": {"ENGINE": "django.db.backends.sqlite3"}}
        postgres = {"default": {"ENGINE": "django.db.backends.postgresql"}}
        with self.assertRaisesMessage(ImproperlyConfigured, "SQLite"):
            validate_startup(sqlite, False, GOOD, lookup)
        with self.assertRaisesMessage(ImproperlyConfigured, "DEMO_SANDBOXES"):
            validate_startup(postgres, True, GOOD, lookup)
        self.assertEqual(set(validate_startup(postgres, False, GOOD, lookup)), {"alpha", "beta"})

    def test_tenant_hosts_for_allowed_hosts(self):
        self.assertEqual(tenancy.tenant_hosts(GOOD), ["shop.alpha.example", "beta.example", "www.beta.example"])

    def test_middleware_refuses_a_bad_registry_at_startup(self):
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=""):
            with self.assertRaises(ImproperlyConfigured):
                ClientTenantMiddleware(lambda request: HttpResponse("x"))


def never_a_database(*args, **kwargs):
    raise AssertionError("a database connection was opened")


class MiddlewareTests(SimpleTestCase):
    databases = {"default"}

    def make(self, get_response=None):
        get_response = get_response or (lambda request: HttpResponse("page"))
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=json.dumps(GOOD)), mock.patch.dict(os.environ, PASSWORDS):
            return ClientTenantMiddleware(get_response)

    def get(self, path, host):
        return RequestFactory().get(path, HTTP_HOST=host)

    def test_flag_off_is_a_passthrough(self):
        seen = []

        def view(request):
            seen.append(current_tenant())
            return HttpResponse("page")

        with override_settings(CLIENT_TENANCY=False, CLIENT_TENANTS="junk that is never read"):
            middleware = ClientTenantMiddleware(view)
        connection = connections["default"]
        before = connection.settings_dict
        with mock.patch.object(type(connection), "ensure_connection", never_a_database):
            response = middleware(self.get("/anything/", "unknown.example"))
        self.assertEqual((response.status_code, response.content, seen), (200, b"page", [None]))
        self.assertIs(connection.settings_dict, before)

    def test_unknown_host_is_404_without_any_database(self):
        called = []
        middleware = self.make(lambda request: called.append(1) or HttpResponse("page"))
        connection = connections["default"]
        with mock.patch.object(type(connection), "ensure_connection", never_a_database), \
                mock.patch.object(type(connection), "connect", never_a_database), \
                mock.patch.object(type(connection), "close", never_a_database):
            for host in ("nobody.example", "", "shop.alpha.example.evil.com", "evil.com:80"):
                with self.subTest(host=host):
                    response = middleware(self.get("/accounts/login/", host))
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(response["Content-Type"], "text/plain")
        self.assertEqual(called, [])

    def test_health_without_a_client_is_static_ok(self):
        middleware = self.make()
        connection = connections["default"]
        with mock.patch.object(type(connection), "ensure_connection", never_a_database):
            response = middleware(self.get("/healthz/", "render-own-name.onrender.com"))
        self.assertEqual((response.status_code, json.loads(response.content)), (200, {"status": "ok"}))

    def test_host_matching_ignores_case_port_and_trailing_dot(self):
        for host in ("SHOP.alpha.example:8443", "shop.alpha.example.", "shop.alpha.example"):
            with self.subTest(host=host):
                request = self.get("/", host)
                self.assertEqual(tenancy.request_host(request), "shop.alpha.example")

    def test_known_host_swaps_settings_and_restores_them(self):
        seen = {}

        def view(request):
            settings = connections["default"].settings_dict
            seen.update(tenant=current_tenant(), name=settings["NAME"], user=settings["USER"], password=settings["PASSWORD"])
            return HttpResponse("page")

        middleware = self.make(view)
        connection = connections["default"]
        original = connection.settings_dict
        with mock.patch.object(ClientTenantMiddleware, "_verify") as verify, mock.patch.object(connection, "close") as close:
            response = middleware(self.get("/", "WWW.Beta.example:8000"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(seen, {"tenant": "beta", "name": "t_beta", "user": "t_beta", "password": "pw-beta"})
        verify.assert_called_once()
        self.assertEqual(close.call_count, 2)  # before the swap and after the request
        self.assertIs(connection.settings_dict, original)
        self.assertIsNone(current_tenant())
        self.assertNotEqual(original["NAME"], "t_beta")

    def test_content_type_ids_are_never_carried_between_clients(self):
        # ContentType ids may differ between client databases, and Django caches them per alias ("default").
        from django.contrib.contenttypes.models import ContentType

        stale = {"default": {("someapp", "somemodel"): "another client's id"}}
        seen = {}

        def view(request):
            seen["cache"] = dict(ContentType.objects._cache)
            ContentType.objects._cache.setdefault("default", {})["beta-only"] = "beta's id"
            return HttpResponse("page")

        middleware = self.make(view)
        connection = connections["default"]
        with mock.patch.object(ContentType.objects, "_cache", stale), \
                mock.patch.object(ClientTenantMiddleware, "_verify"), mock.patch.object(connection, "close"):
            middleware(self.get("/", "beta.example"))
            self.assertEqual(seen["cache"], {})  # emptied before the client's view ran
            self.assertEqual(ContentType.objects._cache, {})  # and emptied again afterwards

    def test_everything_is_restored_when_the_view_raises(self):
        def view(request):
            raise RuntimeError("boom")

        middleware = self.make(view)
        connection = connections["default"]
        original = connection.settings_dict
        with mock.patch.object(ClientTenantMiddleware, "_verify"), mock.patch.object(connection, "close") as close:
            with self.assertRaises(RuntimeError):
                middleware(self.get("/", "beta.example"))
        self.assertIs(connection.settings_dict, original)
        self.assertIsNone(current_tenant())
        self.assertEqual(close.call_count, 2)

    def test_a_failed_marker_check_is_503_and_never_reaches_the_view(self):
        called = []
        middleware = self.make(lambda request: called.append(1) or HttpResponse("page"))
        connection = connections["default"]
        original = connection.settings_dict
        with mock.patch.object(ClientTenantMiddleware, "_verify", side_effect=tenancy.MarkerMismatch("x")), \
                mock.patch.object(connection, "close") as close, self.assertLogs("config.client_tenancy", "ERROR"):
            response = middleware(self.get("/", "beta.example"))
        self.assertEqual((response.status_code, called), (503, []))
        self.assertIs(connection.settings_dict, original)
        self.assertIsNone(current_tenant())
        self.assertEqual(close.call_count, 2)

    def test_verify_compares_all_three_marker_values(self):
        tenant = build_registry(GOOD, lookup)["alpha"]

        def verify(row):
            connection = mock.MagicMock()
            connection.cursor.return_value.__enter__.return_value.fetchone.return_value = row
            ClientTenantMiddleware._verify(connection, tenant)

        verify(("t_alpha", "t_alpha", "hesba-tenant:alpha"))
        for row in (None, ("t_beta", "t_alpha", "hesba-tenant:alpha"), ("t_alpha", "postgres", "hesba-tenant:alpha"),
                    ("t_alpha", "t_alpha", "hesba-tenant:beta"), ("t_alpha", "t_alpha", None)):
            with self.subTest(row=row), self.assertRaises(tenancy.MarkerMismatch):
                verify(row)


class CacheKeyTests(SimpleTestCase):
    def test_no_tenant_keeps_djangos_default_key(self):
        self.assertIsNone(current_tenant())
        self.assertEqual(tenancy.tenant_cache_key("k", "", 1), ":1:k")
        self.assertEqual(tenancy.tenant_cache_key("k", "p", 2), "p:2:k")

    def test_keys_differ_per_tenant(self):
        keys = {}
        for slug in ("alpha", "beta"):
            token = tenancy._current.set(slug)
            try:
                keys[slug] = tenancy.tenant_cache_key("k", "", 1)
            finally:
                tenancy._current.reset(token)
        self.assertEqual(keys, {"alpha": "alpha::1:k", "beta": "beta::1:k"})

    def test_the_configured_cache_isolates_tenants(self):
        cache.clear()
        for slug, value in (("alpha", "A"), ("beta", "B")):
            token = tenancy._current.set(slug)
            try:
                cache.set("shared-name", value)
            finally:
                tenancy._current.reset(token)
        token = tenancy._current.set("alpha")
        try:
            self.assertEqual(cache.get("shared-name"), "A")
        finally:
            tenancy._current.reset(token)
        token = tenancy._current.set("beta")
        try:
            self.assertEqual(cache.get("shared-name"), "B")
        finally:
            tenancy._current.reset(token)
        self.assertIsNone(cache.get("shared-name"))
        cache.clear()


def host_of(slug):
    return slug.replace("_", "-") + ".citest.example"  # host names have no underscores


def _postgres():
    return connections["default"].vendor == "postgresql"


@skipUnless(_postgres(), "needs PostgreSQL")
class PostgresIsolationTests(SimpleTestCase):
    """Two real databases, two ordinary roles; the superuser here is only the set-up account."""

    databases = {"default"}

    @classmethod
    def _admin(cls):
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
        cls.slugs = (f"citest_a{unique}", f"citest_b{unique}")
        cls.passwords = {slug: f"pw-{uuid.uuid4().hex}" for slug in cls.slugs}
        cls.created = []
        with cls._admin() as admin:
            try:
                for slug in cls.slugs:
                    name = sql.Identifier(f"t_{slug}")
                    cls._drop(admin, slug)
                    cls.created.append(slug)
                    admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(name, sql.Literal(cls.passwords[slug])))
                    # The role must be a member of nothing powerful: plain LOGIN, no SUPERUSER/CREATEDB/CREATEROLE.
                    admin.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(name, name))
                    admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(name))
                    admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(name, name))
                    cls._comment(admin, slug, f"hesba-tenant:{slug}")
            except BaseException:
                cls._cleanup()
                raise

    @classmethod
    def _comment(cls, admin, slug, text):
        from psycopg import sql

        admin.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(
            sql.Identifier(f"t_{slug}"), sql.Literal(text) if text is not None else sql.SQL("NULL")))

    @classmethod
    def _drop(cls, admin, slug):
        from psycopg import sql

        name = sql.Identifier(f"t_{slug}")
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(name))

    @classmethod
    def _cleanup(cls):
        with cls._admin() as admin:
            for slug in cls.created:
                cls._drop(admin, slug)

    @classmethod
    def tearDownClass(cls):
        try:
            cls._cleanup()
        finally:
            super().tearDownClass()

    # -- helpers ---------------------------------------------------------------------------------

    def registry(self):
        a, b = self.slugs
        return {a: entry(a, [host_of(a)]), b: entry(b, [host_of(b)])}

    def middleware(self, get_response):
        env = {tenancy.password_variable(slug): self.passwords[slug] for slug in self.slugs}
        env.update({tenancy.secret_key_variable(slug): secret_of(slug) for slug in self.slugs})
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=json.dumps(self.registry())), mock.patch.dict(os.environ, env):
            return ClientTenantMiddleware(get_response)

    def run_through(self, host, get_response):
        connection = connections["default"]
        original = connection.settings_dict
        response = self.middleware(get_response)(RequestFactory().get("/probe/", HTTP_HOST=host))
        # Afterwards: the original settings are back and nothing of the client's stays connected.
        self.assertIs(connection.settings_dict, original)
        self.assertIsNone(current_tenant())
        return response

    @staticmethod
    def identity(request):
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user")
            database, user = cursor.fetchone()
        return HttpResponse(f"{database}|{user}|{current_tenant()}")

    # -- tests -----------------------------------------------------------------------------------

    def test_tenant_roles_are_ordinary_roles(self):
        with self._admin() as admin:
            for slug in self.slugs:
                row = admin.execute(
                    "SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = %s", (f"t_{slug}",)
                ).fetchone()
                self.assertEqual(row, (False, False, False))

    def test_role_a_cannot_connect_to_database_b_and_vice_versa(self):
        import psycopg

        a, b = self.slugs
        for role, database in ((a, b), (b, a)):
            with self.subTest(role=role, database=database):
                with self.assertRaises(psycopg.OperationalError):
                    psycopg.connect(
                        host=connections["default"].settings_dict.get("HOST") or None,
                        port=connections["default"].settings_dict.get("PORT") or None,
                        user=f"t_{role}", password=self.passwords[role], dbname=f"t_{database}",
                    )
        # ... but each can reach its own.
        for slug in self.slugs:
            with psycopg.connect(
                host=connections["default"].settings_dict.get("HOST") or None,
                port=connections["default"].settings_dict.get("PORT") or None,
                user=f"t_{slug}", password=self.passwords[slug], dbname=f"t_{slug}",
            ) as own:
                self.assertEqual(own.execute("SELECT current_database()").fetchone()[0], f"t_{slug}")

    def test_a_request_for_host_a_queries_database_a_only(self):
        a, b = self.slugs
        for slug in (a, b, a):
            with self.subTest(slug=slug):
                response = self.run_through(host_of(slug) + ":8000", self.identity)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content.decode(), f"t_{slug}|t_{slug}|{slug}")
        # The test database is untouched: the connection is back on it.
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT current_database()")
            self.assertNotIn(cursor.fetchone()[0], (f"t_{a}", f"t_{b}"))

    def test_the_tenants_connection_is_closed_after_the_request(self):
        connection = connections["default"]
        seen = []

        def view(request):
            seen.append(connection.connection is not None)
            return HttpResponse("ok")

        self.run_through(host_of(self.slugs[0]), view)
        self.assertEqual(seen, [True])
        self.assertIsNone(connection.connection)

    def test_a_wrong_or_missing_comment_is_503(self):
        a, b = self.slugs
        called = []

        def view(request):
            called.append(1)
            return HttpResponse("ok")

        for bad in (f"hesba-tenant:{a}", "something else", None):
            with self.subTest(comment=bad):
                with self._admin() as admin:
                    self._comment(admin, b, bad)
                try:
                    with self.assertLogs("config.client_tenancy", "ERROR"):
                        response = self.run_through(host_of(b), view)
                finally:
                    with self._admin() as admin:
                        self._comment(admin, b, f"hesba-tenant:{b}")
                self.assertEqual(response.status_code, 503)
        self.assertEqual(called, [])
        self.assertEqual(self.run_through(host_of(b), view).status_code, 200)

    def test_unknown_host_opens_no_connection_while_postgres_is_up(self):
        connection = connections["default"]
        with mock.patch.object(type(connection), "ensure_connection", never_a_database):
            response = self.middleware(lambda request: HttpResponse("ok"))(
                RequestFactory().get("/", HTTP_HOST="stranger.citest.example"))
        self.assertEqual(response.status_code, 404)
