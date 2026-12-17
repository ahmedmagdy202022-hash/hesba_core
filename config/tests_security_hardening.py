"""SEC-003..006: the visitor's address behind Render, the per-client swap lock and the header-only nightly token."""

from unittest import mock

from django.http import Http404, HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from accounts import login_guard
from config import client_tenancy, nightly
from config.client_ip import client_ip

RENDER_PROXY = "10.204.3.17"


def request_with(**meta):
    return RequestFactory().get("/", REMOTE_ADDR=meta.pop("REMOTE_ADDR", RENDER_PROXY), **meta)


class ClientIpTests(SimpleTestCase):
    @override_settings(BEHIND_TRUSTED_PROXY=True)
    def test_behind_render_each_visitor_is_told_apart(self):
        self.assertEqual(client_ip(request_with(HTTP_CF_CONNECTING_IP="41.33.5.9")), "41.33.5.9")
        self.assertEqual(client_ip(request_with(HTTP_CF_CONNECTING_IP="2c0f:fc88::1")), "2c0f:fc88::1")
        # Without Cloudflare's header: the right-most public hop, past Render's own 10.x hops, never the browser's claim.
        self.assertEqual(client_ip(request_with(HTTP_X_FORWARDED_FOR="1.2.3.4, 156.200.7.8")), "156.200.7.8")
        self.assertEqual(client_ip(request_with(HTTP_X_FORWARDED_FOR="41.33.1.1, 10.200.0.7")), "41.33.1.1")
        self.assertEqual(client_ip(request_with(HTTP_X_FORWARDED_FOR="9.9.9.9, 41.1.2.3, 10.0.0.5")), "41.1.2.3")
        self.assertEqual(client_ip(request_with(HTTP_X_FORWARDED_FOR="10.0.0.9, 10.200.0.7")), RENDER_PROXY)
        self.assertEqual(client_ip(request_with()), RENDER_PROXY)

    @override_settings(BEHIND_TRUSTED_PROXY=True)
    def test_junk_in_the_headers_falls_back_to_the_connection(self):
        for junk in ("not-an-ip", "1.2.3.4; DROP TABLE", "x" * 500, " "):
            with self.subTest(junk=junk):
                self.assertEqual(client_ip(request_with(HTTP_CF_CONNECTING_IP=junk)), RENDER_PROXY)
                self.assertEqual(client_ip(request_with(HTTP_X_FORWARDED_FOR=f"1.2.3.4, {junk}")), RENDER_PROXY)

    @override_settings(BEHIND_TRUSTED_PROXY=False)
    def test_off_a_trusted_proxy_the_headers_are_ignored(self):
        # Anyone can type these headers when nothing in front of the server sets them.
        meta = {"HTTP_CF_CONNECTING_IP": "41.33.5.9", "HTTP_X_FORWARDED_FOR": "41.33.5.9"}
        self.assertEqual(client_ip(request_with(REMOTE_ADDR="192.168.1.20", **meta)), "192.168.1.20")

    @override_settings(BEHIND_TRUSTED_PROXY=True)
    def test_sign_in_lock_and_public_pages_use_it(self):
        from appointments import views_booking
        from education import portal, public as education_public
        from medical import public as medical_public
        from projects import public as projects_public
        from restaurant import views_qr

        visitor = request_with(HTTP_CF_CONNECTING_IP="41.33.5.9")
        self.assertEqual(login_guard.client_ip(visitor), "41.33.5.9")
        for module in (views_booking, portal, education_public, medical_public, projects_public, views_qr):
            with self.subTest(module=module.__name__):
                self.assertEqual(module._address(visitor), "41.33.5.9")


@override_settings(BEHIND_TRUSTED_PROXY=True)
class SharedProxyLockoutTests(TestCase):
    """Before SEC-003 every visitor behind Render counted as one address: 20 failures locked the sign-in for all."""

    def test_one_visitors_failures_do_not_lock_out_another(self):
        attacker = login_guard.client_ip(request_with(HTTP_CF_CONNECTING_IP="41.33.5.9"))
        owner = login_guard.client_ip(request_with(HTTP_CF_CONNECTING_IP="156.200.7.8"))
        for attempt in range(25):
            login_guard.record_failure(f"guess{attempt}", attacker)
        self.assertTrue(login_guard.is_locked("someone", attacker))
        self.assertFalse(login_guard.is_locked("owner", owner))


class NightlyTokenTests(SimpleTestCase):
    @override_settings(NIGHTLY_TOKEN="night-token")
    def test_a_token_in_the_url_is_refused(self):
        for view in (nightly.nightly, nightly.digest, nightly.messages_run):
            with self.subTest(view=view.__name__), self.assertRaises(Http404):
                view(RequestFactory().post("/ops/x/?token=night-token"))


class SwapLockTests(SimpleTestCase):
    def test_a_client_request_holds_the_process_lock(self):
        middleware = client_tenancy.ClientTenantMiddleware(lambda request: HttpResponse())
        seen = []
        middleware.tenants = {"a": object()}
        middleware.by_host = {"a.example": "tenant"}

        def serve(request, tenant):
            seen.append(client_tenancy._SWAP_LOCK.locked())
            return HttpResponse()

        with mock.patch.object(middleware, "_serve", side_effect=serve):
            middleware(RequestFactory().get("/", HTTP_HOST="a.example"))
        self.assertEqual(seen, [True])
        self.assertFalse(client_tenancy._SWAP_LOCK.locked())
