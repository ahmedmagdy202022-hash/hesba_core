"""CLIENT-PORTAL: «كود الشركة» at the customer server's shared address (config/client_portal.py).

The portal answers without any database, sends a known code to that client's own sign-in page, and never
reveals anything for an unknown one.
"""

import json
import os
import re
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.db import connections
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from config.client_portal import check_portal_host, find_tenant, normalise
from config.client_tenancy import _HOST, ClientTenantMiddleware, build_registry
from config.tests_client_tenancy import PASSWORDS, entry, never_a_database, secret_of

PORTAL = "hesba.example"
TENANTS = {
    "alpha": entry("alpha", ["alpha.onrender.example", "c1.hesba.example"]),
    "beta": entry("beta", ["shop.beta.example"]),
    "c002": entry("c002", ["c2.hesba.example"]),
}
KEYS = {**PASSWORDS, "TENANT_C002_DB_PASSWORD": "pw-c002", "TENANT_C002_SECRET_KEY": secret_of("c002")}


def lookup(name):
    return KEYS.get(name, "")


class PortalMiddlewareTests(SimpleTestCase):
    databases = {"default"}

    def make(self, portal=PORTAL):
        self.called = []
        view = lambda request: self.called.append(request.path) or HttpResponse("client page")  # noqa: E731
        with override_settings(CLIENT_TENANCY=True, CLIENT_TENANTS=json.dumps(TENANTS), CLIENT_PORTAL_HOST=portal), \
                mock.patch.dict(os.environ, KEYS):
            return ClientTenantMiddleware(view)

    def get(self, path, host=PORTAL, secure=True, **params):
        return RequestFactory().get(path, params, HTTP_HOST=host, secure=secure)

    def call(self, request, middleware=None):
        middleware = middleware or self.make()
        connection = connections["default"]
        with mock.patch.object(type(connection), "ensure_connection", never_a_database), \
                mock.patch.object(type(connection), "connect", never_a_database), \
                mock.patch.object(type(connection), "close", never_a_database):
            return middleware(request)

    def test_the_page_asks_for_the_code_in_arabic_without_any_database(self):
        response = self.call(self.get("/"))
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        self.assertIn('<html lang="ar" dir="rtl">', page)
        self.assertIn("<h1>كود الشركة</h1>", page)
        self.assertIn('<form method="get" action="/" class="login-form">', page)
        self.assertIn('name="code"', page)
        self.assertIn("hesba/css/tokens.css", page)
        self.assertNotIn("data-portal-not-found", page)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(self.called, [])

    def test_the_page_in_english(self):
        page = self.call(self.get("/", lang="en")).content.decode()
        self.assertIn('<html lang="en" dir="ltr">', page)
        self.assertIn("<h1>Company code</h1>", page)
        self.assertIn('<input type="hidden" name="lang" value="en">', page)

    def test_the_page_names_no_client(self):
        page = self.call(self.get("/")).content.decode()
        for secret in ("alpha", "beta", "c002", "c2.hesba", "onrender"):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, page)

    def test_each_way_of_writing_the_code_goes_to_that_clients_own_sign_in(self):
        cases = {
            "c002": "https://c2.hesba.example/login/",
            "C002": "https://c2.hesba.example/login/",
            " C 002 ": "https://c2.hesba.example/login/",
            "c٠٠٢": "https://c2.hesba.example/login/",  # Arabic-Indic digits from a phone keyboard
            "c2": "https://c2.hesba.example/login/",
            "C2.hesba.example": "https://c2.hesba.example/login/",
            "alpha": "https://c1.hesba.example/login/",  # its address under the portal, not its first one
            "c1": "https://c1.hesba.example/login/",
            "beta": "https://shop.beta.example/login/",  # no address under the portal: its first one
        }
        for code, target in cases.items():
            with self.subTest(code=code):
                response = self.call(self.get("/", code=code))
                self.assertEqual((response.status_code, response["Location"]), (302, target))
        self.assertEqual(self.called, [])

    def test_english_carries_on_to_the_sign_in(self):
        response = self.call(self.get("/", code="c2", lang="en"))
        self.assertEqual(response["Location"], "https://c2.hesba.example/login/?lang=en")

    def test_plain_http_stays_on_http(self):
        response = self.call(self.get("/", secure=False, code="c2"))
        self.assertEqual(response["Location"], "http://c2.hesba.example/login/")

    def test_an_unknown_code_says_so_and_goes_nowhere(self):
        for code in ("c9", "zz", "", "   ", "hesba.example", "shop.beta.example", "x" * 500, "c2.evil.example", "../c2"):
            with self.subTest(code=code):
                response = self.call(self.get("/", code=code))
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.has_header("Location"))
                self.assertIn("الكود ده مش موجود", response.content.decode())

    def test_what_was_typed_is_shown_back_escaped(self):
        page = self.call(self.get("/", code='<script>"x"</script>')).content.decode()
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_the_sign_in_paths_lead_back_to_the_box(self):
        for path in ("/login/", "/accounts/login/"):
            with self.subTest(path=path):
                response = self.call(self.get(path))
                self.assertEqual((response.status_code, response["Location"]), (302, "/"))
        self.assertEqual(self.call(self.get("/login/", lang="en"))["Location"], "/?lang=en")

    def test_every_other_path_is_a_plain_404(self):
        for path in ("/dashboard/", "/admin/", "/c2/", "/print/sales/1/"):
            with self.subTest(path=path):
                response = self.call(self.get(path))
                self.assertEqual((response.status_code, response["Content-Type"]), (404, "text/plain"))

    def test_only_get_and_head(self):
        response = self.call(RequestFactory().post("/", {"code": "c2"}, HTTP_HOST=PORTAL))
        self.assertEqual((response.status_code, response["Allow"]), (405, "GET, HEAD"))

    def test_health_still_answers_on_the_portal(self):
        response = self.call(self.get("/healthz/"))
        self.assertEqual((response.status_code, json.loads(response.content)), (200, {"status": "ok"}))

    def test_the_host_is_matched_like_a_client_host(self):
        response = self.call(self.get("/", host="HESBA.example:443", code="c2"))
        self.assertEqual(response.status_code, 302)

    def test_without_a_portal_the_shared_address_is_a_404(self):
        response = self.call(self.get("/"), middleware=self.make(portal=""))
        self.assertEqual((response.status_code, response["Content-Type"]), (404, "text/plain"))

    def test_a_clients_own_address_is_not_the_portal(self):
        middleware = self.make()
        with mock.patch.object(ClientTenantMiddleware, "_verify"), mock.patch.object(connections["default"], "close"):
            response = middleware(self.get("/login/", host="c2.hesba.example"))
        self.assertEqual((response.status_code, response.content, self.called), (200, b"client page", ["/login/"]))

    def test_the_portal_is_off_when_tenancy_is_off(self):
        with override_settings(CLIENT_TENANCY=False, CLIENT_PORTAL_HOST=PORTAL):
            middleware = ClientTenantMiddleware(lambda request: HttpResponse("single install"))
        self.assertEqual(middleware(self.get("/")).content, b"single install")


class FindTenantTests(SimpleTestCase):
    def setUp(self):
        self.tenants = build_registry(json.dumps(TENANTS), lookup, global_secret_key=secret_of("global", "g"))

    def test_normalise(self):
        self.assertEqual(normalise(" C ٠٠٢ \n"), "c002")
        self.assertEqual(normalise("C2.Hesba.Example."), "c2.hesba.example")
        self.assertEqual(normalise(None), "")

    def test_a_label_of_an_address_outside_the_portal_is_not_a_code(self):
        self.assertIsNone(find_tenant("shop", self.tenants, PORTAL))
        self.assertIsNone(find_tenant("beta.example", self.tenants, PORTAL))
        self.assertEqual(find_tenant("beta", self.tenants, PORTAL).slug, "beta")


class CheckPortalHostTests(SimpleTestCase):
    def test_off_when_empty(self):
        self.assertEqual(check_portal_host("", [], _HOST), "")
        self.assertEqual(check_portal_host("  ", [], _HOST), "")

    def test_lower_cased(self):
        self.assertEqual(check_portal_host(" Hesba.Example ", ["c2.hesba.example"], _HOST), "hesba.example")

    def test_rejected(self):
        for value in ("https://hesba.example", "hesba.example:443", "*.hesba.example", "hesba.example/"):
            with self.subTest(value=value), self.assertRaises(ImproperlyConfigured):
                check_portal_host(value, [], _HOST)
        with self.assertRaisesRegex(ImproperlyConfigured, re.escape("also a client's address")):
            check_portal_host("c2.hesba.example", ["c2.hesba.example"], _HOST)
