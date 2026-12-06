"""PWA install: «نزّل أيقونة حسبة» / "Install Hesba icon" for phones, tablets and Windows/macOS desktop Chrome and Edge.

The service worker only makes Hesba installable. It must cache nothing: pages are signed-in financial data and one
server hosts many customers.
"""

import json
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from config import demo_sandbox
from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode
from reports.tests_dashboard import prepared_client
from settings_core import setup_catalog as catalog

BASE = Path(settings.BASE_DIR)
MANIFEST_LINK = "hesba/manifest.json"
INSTALL_JS = "hesba/js/install.js"


def _read(rel):
    return (BASE / rel).read_text(encoding="utf-8")


@override_settings(DEMO_MODE=False)
class ServiceWorkerTests(TestCase):
    def test_public_javascript_that_is_never_cached_by_the_browser(self):
        response = self.client.get("/sw.js")  # anonymous: no login redirect
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("application/javascript"))
        self.assertEqual(response["Cache-Control"], "no-cache")

    def test_head_works_and_post_is_refused(self):
        self.assertEqual(self.client.head("/sw.js").status_code, 200)
        self.assertEqual(self.client.post("/sw.js").status_code, 405)

    def test_it_caches_nothing_and_answers_no_request(self):
        body = self.client.get("/sw.js").content.decode()
        for forbidden in ("caches.open", "caches.match", ".addAll(", ".put(", "respondWith", "cache.add"):
            self.assertNotIn(forbidden, body)
        # No file lists or URLs to pre-cache either.
        self.assertNotIn("http", body)
        self.assertNotRegex(body, r"['\"]/[a-z]")

    def test_it_does_not_touch_the_offline_till(self):
        # The till queues sales in localStorage; it must not depend on a service worker.
        self.assertNotIn("serviceWorker", _read("static/hesba/js/pos_offline.js"))

    def test_trial_ended_demo_still_serves_it(self):
        self.assertTrue("/sw.js".startswith(demo_sandbox._TRIAL_OPEN))


class ManifestTests(SimpleTestCase):
    def setUp(self):
        self.manifest = json.loads(_read("static/hesba/manifest.json"))

    def test_works_in_any_orientation_including_tablet_landscape(self):
        self.assertEqual(self.manifest["orientation"], "any")

    def test_has_what_chrome_and_edge_on_desktop_need(self):
        m = self.manifest
        for key in ("id", "name", "short_name", "start_url", "scope", "icons"):
            self.assertTrue(m.get(key), key)
        self.assertEqual(m["display"], "standalone")
        self.assertEqual(m["start_url"], "/login/")  # also pinned by accounts.tests_brand and reports.tests
        sizes = {icon["sizes"] for icon in m["icons"] if icon["type"] == "image/png"}
        self.assertTrue({"192x192", "512x512"} <= sizes)

    def test_icons_exist_and_no_maskable_is_faked(self):
        for icon in self.manifest["icons"]:
            src = icon["src"]
            self.assertTrue(src.startswith("/static/"), src)
            self.assertTrue((BASE / "static" / src[len("/static/"):]).is_file(), src)
            self.assertNotIn("maskable", icon.get("purpose", "any"))


@override_settings(DEMO_MODE=False)
class PagesCarryTheInstallPieces(TestCase):
    @classmethod
    def setUpTestData(cls):
        prepared_client(modules=",".join(catalog.MODULE_SLUGS))
        cls.owner = make_user(username="pwa_owner", is_superuser=True)
        make_user_profile(user=cls.owner, role=make_seeded_role(RoleCode.OWNER))

    def assert_install_pieces(self, html):
        self.assertIn(MANIFEST_LINK, html)
        self.assertIn('rel="manifest"', html)
        self.assertIn(INSTALL_JS, html)
        self.assertIn("apple-mobile-web-app-capable", html)
        self.assertIn("apple-touch-icon", html)
        self.assertIn('name="theme-color"', html)
        self.assertIn("data-install-app", html)

    def test_login_page(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assert_install_pieces(html)
        self.assertIn("نزّل أيقونة حسبة", html)
        self.assertIn("Install Hesba icon", html)
        self.assertIn("إضافة إلى الشاشة الرئيسية", html)

    def test_signed_in_page_in_both_languages(self):
        self.client.force_login(self.owner)
        arabic = self.client.get(reverse("dashboard_snapshot") + "?lang=ar").content.decode()
        self.assert_install_pieces(arabic)
        self.assertIn("نزّل أيقونة حسبة", arabic)
        self.assertIn("إضافة إلى الشاشة الرئيسية", arabic)
        english = self.client.get(reverse("dashboard_snapshot") + "?lang=en").content.decode()
        self.assert_install_pieces(english)
        self.assertIn("Install Hesba icon", english)
        self.assertIn("Add to Home Screen", english)

    def test_button_is_not_inside_a_mobile_only_container(self):
        """Windows desktop Chrome/Edge must see it: the button lives in the sidebar footer, not the phone tab bar or top bar."""

        self.client.force_login(self.owner)
        html = self.client.get(reverse("dashboard_snapshot") + "?lang=en").content.decode()
        position = html.index("data-install-app")
        before = html[:position]
        self.assertIn('class="hs-sidebar__foot"', before.rsplit("<aside", 1)[1])
        for mobile_only in ("hs-tabbar", "hs-topbar"):
            # the last opening of a mobile-only block must already be closed before the button
            last_open = before.rfind(f'class="{mobile_only}"')
            if last_open != -1:
                closing = "</nav>" if mobile_only == "hs-tabbar" else "</header>"
                self.assertIn(closing, before[last_open:], mobile_only)

    def test_stylesheet_never_hides_the_button_at_desktop_widths(self):
        css = _read("static/hesba/css/install.css")
        # Only the [hidden] attribute (set by install.js) may hide it; no media query touches visibility.
        self.assertNotIn("@media", css)
        for rule in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            selector, declarations = rule
            if "display:none" in declarations.replace(" ", ""):
                self.assertTrue("[hidden]" in selector or "hs-install__hint" in selector, selector)


    def test_the_ipad_hint_is_not_hidden_in_rail_mode(self):
        # Tablet landscape defaults to the collapsed rail; on iPad Safari the hint is the only install guidance.
        css = _read("static/hesba/css/install.css")
        self.assertNotRegex(css, r"body\.hs-rail [^{]*hs-install__hint[^{]*\{[^}]*display:\s*none")
        self.assertIn("body.hs-rail .hs-install__hint:not([hidden]){position:fixed", css)
    def test_install_script_registers_the_root_worker_and_handles_both_platforms(self):
        js = _read("static/hesba/js/install.js")
        self.assertIn("register('/sw.js'", js)
        for needle in ("beforeinstallprompt", "appinstalled", "display-mode: standalone", "navigator.standalone", ".prompt()"):
            self.assertIn(needle, js)
