"""CLIENT-TENANCY step 4: the per-client SECRET_KEY (docs/CUSTOMER_SERVER.md).

Registry validation, and proof that the key in force during a client's request is that client's own, so a signed
cookie or a password-reset token made for one client is worthless at another. Every "rejected elsewhere" check has a
positive control (accepted for the same client) so a test that can never pass would show.
"""

import json
import os
from unittest import mock

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connections
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from config import client_tenancy as tenancy
from config.client_tenancy import ClientTenantMiddleware, build_registry, current_tenant, validate_startup
from config.tests_client_tenancy import GOOD, PASSWORDS, lookup, secret_of

GLOBAL = "global-" + "g" * 60


class SecretKeyRegistryTests(SimpleTestCase):
    def build(self, env=None, raw=GOOD):
        values = {**PASSWORDS, **(env or {})}
        return build_registry(raw, lambda name: values.get(name, ""), global_secret_key=GLOBAL)

    def assertRejected(self, env, needle):
        with self.assertRaises(ImproperlyConfigured) as caught:
            self.build(env)
        message = str(caught.exception)
        self.assertIn(needle, message)
        for value in {*PASSWORDS.values(), *env.values(), GLOBAL}:
            if value:
                self.assertNotIn(value, message)  # a message names the variable, never a key or a password
        return message

    def test_each_client_gets_its_own_key_and_it_is_not_printed(self):
        tenants = self.build()
        self.assertEqual(tenants["alpha"].secret_key, secret_of("alpha"))
        self.assertEqual(tenants["beta"].secret_key_fallbacks, ())
        self.assertNotIn(secret_of("alpha"), repr(tenants["alpha"]))

    def test_the_key_is_required(self):
        self.assertRejected({"TENANT_BETA_SECRET_KEY": ""}, "TENANT_BETA_SECRET_KEY")

    def test_the_key_must_be_at_least_50_characters(self):
        self.assertRejected({"TENANT_BETA_SECRET_KEY": "k" * 49}, "at least 50")
        self.build({"TENANT_BETA_SECRET_KEY": "k" * 50})  # exactly 50 is accepted

    def test_the_key_must_differ_from_the_global_key(self):
        self.assertRejected({"TENANT_ALPHA_SECRET_KEY": GLOBAL}, "global SECRET_KEY")

    def test_the_key_must_differ_from_another_clients_key(self):
        message = self.assertRejected({"TENANT_BETA_SECRET_KEY": secret_of("alpha")}, "TENANT_BETA_SECRET_KEY")
        self.assertIn("'alpha'", message)

    def test_fallbacks_are_a_comma_list_with_the_same_rules(self):
        old1, old2 = secret_of("alpha", "old1"), secret_of("alpha", "old2")
        tenants = self.build({"TENANT_ALPHA_SECRET_KEY_FALLBACKS": f" {old1} , {old2},,{old1}"})
        self.assertEqual(tenants["alpha"].secret_key_fallbacks, (old1, old2))
        self.assertNotIn(old1, repr(tenants["alpha"]))
        name = "TENANT_ALPHA_SECRET_KEY_FALLBACKS"
        self.assertRejected({name: "short"}, "at least 50")
        self.assertRejected({name: GLOBAL}, "global SECRET_KEY")
        self.assertRejected({name: secret_of("beta")}, "client 'alpha'")  # beta's key is checked after alpha's own
        self.assertRejected({name: secret_of("alpha")}, "must not repeat")
        # a client's fallback is forbidden as another client's key too
        self.assertRejected({name: old1, "TENANT_BETA_SECRET_KEY": old1}, "TENANT_BETA_SECRET_KEY")

    def test_startup_passes_the_servers_key_and_the_default_reads_the_setting(self):
        postgres = {"default": {"ENGINE": "django.db.backends.postgresql"}}
        env = {**PASSWORDS, "TENANT_ALPHA_SECRET_KEY": GLOBAL}
        with self.assertRaisesMessage(ImproperlyConfigured, "global SECRET_KEY"):
            validate_startup(postgres, False, GOOD, lambda name: env.get(name, ""), GLOBAL)
        with override_settings(SECRET_KEY=GLOBAL), self.assertRaisesMessage(ImproperlyConfigured, "global SECRET_KEY"):
            build_registry(GOOD, lambda name: env.get(name, ""))


class SecretKeyIsolationTests(SimpleTestCase):
    """The key in force during a client's request is that client's, so nothing signed for one works for another."""

    databases = {"default"}
    RETIRED = secret_of("alpha", "retired")

    def setUp(self):
        self.global_key = settings.SECRET_KEY
        self.assertNotIn(self.global_key, (secret_of("alpha"), secret_of("beta")))

    def make(self, get_response, env=None):
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=json.dumps(GOOD)), \
                mock.patch.dict(os.environ, {**PASSWORDS, **(env or {})}):
            return ClientTenantMiddleware(get_response)

    def call(self, middleware, host, **extra):
        connection = connections["default"]
        with mock.patch.object(ClientTenantMiddleware, "_verify"), mock.patch.object(connection, "close"):
            return middleware(RequestFactory().get("/", HTTP_HOST=host, **extra))

    def test_the_view_sees_the_clients_key_and_it_is_restored_afterwards(self):
        seen = {}

        def view(request):
            seen[current_tenant()] = (settings.SECRET_KEY, list(settings.SECRET_KEY_FALLBACKS))
            return HttpResponse("page")

        middleware = self.make(view)
        for host in ("shop.alpha.example", "beta.example", "shop.alpha.example"):
            self.call(middleware, host)
            self.assertEqual(settings.SECRET_KEY, self.global_key)
        self.assertEqual(seen, {"alpha": (secret_of("alpha"), []), "beta": (secret_of("beta"), [])})

    def test_the_key_is_restored_after_an_exception_and_after_a_failed_marker_check(self):
        def view(request):
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            self.call(self.make(view), "beta.example")
        self.assertEqual(settings.SECRET_KEY, self.global_key)
        connection = connections["default"]
        with mock.patch.object(ClientTenantMiddleware, "_verify", side_effect=tenancy.MarkerMismatch("x")), \
                mock.patch.object(connection, "close"), self.assertLogs("config.client_tenancy", "ERROR"):
            response = self.make(lambda request: HttpResponse("never"))(RequestFactory().get("/", HTTP_HOST="beta.example"))
        self.assertEqual((response.status_code, settings.SECRET_KEY), (503, self.global_key))

    def test_unknown_hosts_and_health_never_see_a_clients_key(self):
        seen = []
        middleware = self.make(lambda request: seen.append(settings.SECRET_KEY) or HttpResponse("x"))
        self.assertEqual(middleware(RequestFactory().get("/healthz/", HTTP_HOST="render.example")).status_code, 200)
        self.assertEqual(middleware(RequestFactory().get("/", HTTP_HOST="stranger.example")).status_code, 404)
        self.assertEqual(seen, [])
        self.assertEqual(settings.SECRET_KEY, self.global_key)

    def test_a_cookie_signed_for_one_client_is_rejected_by_another(self):
        from django.core.signing import BadSignature

        def sign(request):
            response = HttpResponse("signed")
            response.set_signed_cookie("probe", "value", salt="s")
            return response

        def read(request):
            try:
                return HttpResponse(request.get_signed_cookie("probe", salt="s"))
            except BadSignature:
                return HttpResponse("bad signature", status=403)

        cookie = self.call(self.make(sign), "shop.alpha.example").cookies["probe"].value
        extra = {"HTTP_COOKIE": f"probe={cookie}"}
        reader = self.make(read)
        same = self.call(reader, "shop.alpha.example", **extra)  # positive control
        self.assertEqual((same.status_code, same.content), (200, b"value"))
        self.assertEqual(self.call(reader, "beta.example", **extra).status_code, 403)
        with self.assertRaises(BadSignature):  # the server's own key rejects it too
            RequestFactory().get("/", HTTP_COOKIE=f"probe={cookie}").get_signed_cookie("probe", salt="s")

    def test_a_password_reset_token_for_one_client_is_invalid_at_another(self):
        from django.contrib.auth.models import User
        from django.contrib.auth.tokens import default_token_generator

        def user():  # the same pk and password hash in both clients: only the key can tell them apart
            return User(pk=1, username="same", password="pbkdf2_sha256$1$same$hash", email="a@b.example")

        tokens = {}

        def make_token(request):
            tokens[current_tenant()] = default_token_generator.make_token(user())
            return HttpResponse("ok")

        def check(request):
            return HttpResponse(str(default_token_generator.check_token(user(), tokens["alpha"])))

        self.call(self.make(make_token), "shop.alpha.example")
        checker = self.make(check)
        self.assertEqual(self.call(checker, "shop.alpha.example").content, b"True")  # positive control
        self.assertEqual(self.call(checker, "beta.example").content, b"False")
        self.assertFalse(default_token_generator.check_token(user(), tokens["alpha"]))  # the server's own key

    def test_session_hashes_and_salted_hmac_differ_per_client(self):
        from django.contrib.auth.models import User
        from django.utils.crypto import salted_hmac

        def values():
            account = User(pk=1, username="same", password="pbkdf2_sha256$1$same$hash")
            return account.get_session_auth_hash(), salted_hmac("salt", "value").hexdigest()

        seen = {}

        def view(request):
            seen[current_tenant()] = values()
            return HttpResponse("ok")

        middleware = self.make(view)
        self.call(middleware, "shop.alpha.example")
        self.call(middleware, "beta.example")
        outside = values()
        for index in (0, 1):
            self.assertEqual(len({seen["alpha"][index], seen["beta"][index], outside[index]}), 3)

    def test_fallbacks_never_leak_another_clients_or_the_global_key(self):
        from django.core.signing import BadSignature, get_cookie_signer

        results = {}

        def view(request):
            results[current_tenant()] = list(settings.SECRET_KEY_FALLBACKS)
            try:
                results[current_tenant(), "old"] = get_cookie_signer(salt="s").unsign(request.META["HTTP_X_TOKEN"])
            except BadSignature:
                results[current_tenant(), "old"] = "bad"
            return HttpResponse("ok")

        global_fallbacks = ["global-old-key-" + "z" * 40]
        with override_settings(SECRET_KEY=self.RETIRED, SECRET_KEY_FALLBACKS=[]):  # signed with alpha's retired key
            old_token = get_cookie_signer(salt="s").sign("v")
        with override_settings(SECRET_KEY_FALLBACKS=global_fallbacks):  # a global fallback must be invisible to clients
            middleware = self.make(view, {"TENANT_ALPHA_SECRET_KEY_FALLBACKS": self.RETIRED})
            self.call(middleware, "shop.alpha.example", HTTP_X_TOKEN=old_token)
            self.call(middleware, "beta.example", HTTP_X_TOKEN=old_token)
            self.assertEqual(settings.SECRET_KEY_FALLBACKS, global_fallbacks)
        self.assertEqual(results["alpha"], [self.RETIRED])
        self.assertEqual(results["beta"], [])
        self.assertEqual(results["alpha", "old"], "v")  # its own retired key still verifies for that client
        self.assertEqual(results["beta", "old"], "bad")  # and not for another one

    def test_as_tenant_swaps_and_restores_the_key_too(self):
        registry = build_registry(GOOD, lookup, global_secret_key=self.global_key)
        alpha, beta = registry["alpha"], registry["beta"]
        with mock.patch.object(connections["default"], "close"):
            with tenancy.as_tenant(alpha):
                self.assertEqual(settings.SECRET_KEY, secret_of("alpha"))
                with tenancy.as_tenant(beta):
                    self.assertEqual(settings.SECRET_KEY, secret_of("beta"))
                self.assertEqual(settings.SECRET_KEY, secret_of("alpha"))
            self.assertEqual(settings.SECRET_KEY, self.global_key)
            with self.assertRaises(RuntimeError), tenancy.as_tenant(alpha):
                raise RuntimeError("boom")
        self.assertEqual((settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS), (self.global_key, []))
