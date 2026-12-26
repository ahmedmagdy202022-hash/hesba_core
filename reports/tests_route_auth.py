from django.conf import settings
from django.test import TestCase
from django.urls import get_resolver, reverse
from django.urls.resolvers import URLResolver

from reports.test_utils import AuthenticatedTestCase


LOGIN_REQUIRED_MIDDLEWARE = "django.contrib.auth.middleware.LoginRequiredMiddleware"

# Routes deliberately reachable without authentication. Every other route in
# the URLconf must redirect anonymous visitors to the login page, so adding a
# route without gating it fails these tests until it is listed here on purpose.
PUBLIC_ROUTE_NAMES = frozenset(
    {
        "root_redirect",  # bare redirect to /login/, exposes nothing
        "login",
        # POST-only and CSRF-protected; signing out exposes nothing. Gating it
        # sent a signed-out visitor to /login/?next=/logout/ and then to a 405.
        "logout",
        # OPS-001 liveness probe: answers {"status": "ok"} and nothing else.
        "healthz",
        # PWA: the service worker script must load for anyone (browsers fetch it without credentials); it holds
        # no data and caches nothing (config/pwa.py).
        "service_worker",
        # BACKUP-003: 404 unless the caller holds NIGHTLY_TOKEN; answers only
        # {"status": ...} and never returns data. Called by an external scheduler.
        "ops_nightly",
        "ops_digest",  # DIGEST-002: same token guard as ops_nightly; 404 without it
        "ops_messages",  # M3: same token guard; answers counts only
        # HG-156: the team's «طلب تعديل» routine. 404 unless the caller sends the client's own token (header only,
        # constant-time compare); no session exists for it, so it cannot redirect to the login page.
        "change_requests_api",
        # DEMO-RESTART: offered on the demo login page. 404 unless DEMO_MODE, POST
        # only and CSRF-protected; a demo's logins and password are public anyway.
        "demo_restart",
        # DEMO-FIRST-RUN: the public demo's front door. 404 unless DEMO_MODE; the landing and the
        # preparing page read nothing; the start is POST only and CSRF-protected and opens a private copy.
        "demo_landing",
        "demo_start",
        "demo_preparing",
        # HG-160: the demo's «طلب تعديل» trial. 404 for everyone but a visitor inside their own private copy of the
        # showcase (config/demo_lab.py, lab_only); a real install and a server with clients answer 404 as well.
        "demo_requests_lab",
        # ACCOUNT-RECOVERY: the forgot-username/password page. 404 on a showcase (DEMO_MODE); without email set up it
        # only explains the steps; with it, a CSRF-protected, throttled form that always answers the same page
        # whether or not the address is known. (Its parameterised twin, /account/reset/<uidb64>/<token>/, is
        # covered by ParameterisedPublicRouteTests.)
        "account_recover",
        # S4 / HG-070: Paymob's server calls the webhook with no session; only an HMAC-verified
        # callback can record money (a forged one gets 400 and an audit row). POST only.
        "pay_webhook_paymob",
        # S4 / HG-070: where Paymob sends the customer back; reads a status only and never moves money.
        "pay_return_paymob",
    }
)

# django.contrib.admin ships its own authentication and its own login page, so
# it is asserted as a whole instead of route by route.
ADMIN_ROUTE_PREFIX = "admin/"


def project_routes():
    """Every named, parameterless route declared by the root URLconf."""
    routes = []

    for pattern in get_resolver().url_patterns:
        if isinstance(pattern, URLResolver):
            continue

        route = str(pattern.pattern)
        if "<" in route:
            # Parameterised routes need fixtures to build a URL; there are none
            # today. If one appears, cover it explicitly rather than skipping.
            continue

        routes.append((pattern.name, "/" + route))

    return routes


def is_login_redirect(response):
    return response.status_code in (301, 302) and response["Location"].startswith(
        reverse("login")
    )


class RouteInventoryTests(TestCase):
    """Guards the inventory itself, so the allowlist cannot silently rot."""

    def test_urlconf_exposes_routes_to_check(self):
        self.assertGreater(len(project_routes()), 1)

    def test_public_allowlist_only_names_existing_routes(self):
        names = {name for name, _ in project_routes()}

        self.assertEqual(PUBLIC_ROUTE_NAMES - names, set())

    def test_login_required_middleware_is_enabled(self):
        self.assertIn(LOGIN_REQUIRED_MIDDLEWARE, settings.MIDDLEWARE)

    def test_login_required_middleware_runs_after_authentication(self):
        middleware = list(settings.MIDDLEWARE)

        self.assertLess(
            middleware.index("django.contrib.auth.middleware.AuthenticationMiddleware"),
            middleware.index(LOGIN_REQUIRED_MIDDLEWARE),
        )


class AnonymousRouteAccessTests(TestCase):
    def test_gated_routes_redirect_to_login(self):
        checked = 0

        for name, path in project_routes():
            if name in PUBLIC_ROUTE_NAMES:
                continue

            with self.subTest(route=name, path=path):
                response = self.client.get(path)

                self.assertTrue(
                    is_login_redirect(response),
                    f"{path} did not redirect anonymous visitors to the login page "
                    f"(got {response.status_code} "
                    f"-> {response.headers.get('Location')})",
                )
            checked += 1

        self.assertGreater(checked, 0)

    def test_public_routes_do_not_redirect_to_login(self):
        for name, path in project_routes():
            if name not in PUBLIC_ROUTE_NAMES:
                continue

            with self.subTest(route=name, path=path):
                response = self.client.get(path)

                self.assertNotEqual(response.status_code, 500)
                if name != "root_redirect":
                    self.assertFalse(is_login_redirect(response))

    def test_admin_is_gated_by_its_own_login(self):
        response = self.client.get("/" + ADMIN_ROUTE_PREFIX)

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/admin/login/"))


class AuthenticatedRouteAccessTests(AuthenticatedTestCase):
    def test_no_route_bounces_an_authenticated_user_to_login(self):
        for name, path in project_routes():
            with self.subTest(route=name, path=path):
                response = self.client.get(path)

                self.assertFalse(
                    is_login_redirect(response),
                    f"{path} redirected an authenticated user to the login page",
                )

    def test_no_route_raises_a_server_error(self):
        for name, path in project_routes():
            with self.subTest(route=name, path=path):
                response = self.client.get(path)

                self.assertNotEqual(response.status_code, 500)


class ParameterisedPublicRouteTests(TestCase):
    """SHARE-001: the only public route with a parameter, covered explicitly.

    /share/<token>/ opens without an account but only with a signed, expiring
    token (printing.share); anything else gets the plain "link expired" page.
    """

    def test_share_link_is_public_but_a_bad_token_shows_nothing(self):
        response = self.client.get(reverse("share_document", args=["not-a-token"]))
        self.assertFalse(is_login_redirect(response))
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "data-share-expired", status_code=404)


class AccountResetRouteTests(TestCase):
    """ACCOUNT-RECOVERY: /account/reset/<uidb64>/<token>/ is public (a signed-out user opens it from an email)
    but only a signed, expiring, single-use token opens the form; anything else gets the plain expired page."""

    def test_reset_link_is_public_and_a_bad_token_shows_the_expired_page(self):
        response = self.client.get(reverse("account_reset_confirm", args=["MQ", "not-a-token"]))
        self.assertFalse(is_login_redirect(response))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-reset-expired")
        self.assertNotContains(response, "new_password1")

    def test_reset_link_with_a_real_user_but_a_wrong_token_is_still_refused(self):
        from django.contrib.auth import get_user_model
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        user = get_user_model().objects.create_user(username="route_auth_user", password="x-Route-Auth-1", email="r@example.com")
        response = self.client.get(reverse("account_reset_confirm", args=[urlsafe_base64_encode(force_bytes(user.pk)), "abc-1234567890"]))
        self.assertContains(response, "data-reset-expired")
