"""DEMO-TRIAL: one trial per visitor, DEMO_TRIAL_DAYS from their first copy, then «التجربة خلصت».

The middleware is driven directly with a fixed clock (no dependence on today's date) and a throw-away folder of copies.
Pointing the database connection at a copy is stubbed out: these tests are about which copy a visitor gets, if any."""

import tempfile
from pathlib import Path
from unittest import mock

from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from . import demo_sandbox
from .demo_sandbox import COOKIE, SALT, TRIAL_COOKIE, TRIAL_SALT, DemoSandboxMiddleware, Sandboxes
from .tests_demo_sandbox import make_template

DAY = 86400
T0 = 1_780_000_000  # a fixed moment; every test counts from it


def signed(name, salt, value):
    """The cookie value the middleware would have set (signed the way Django signs cookies)."""

    response = HttpResponse()
    response.set_signed_cookie(name, str(value), salt=salt)
    return response.cookies[name].value


def unsigned(name, salt, value):
    request = HttpRequest()
    request.COOKIES[name] = value
    return request.get_signed_cookie(name, salt=salt)


@override_settings(DEMO_TRIAL_DAYS=7, DEMO_CONTACT_WHATSAPP="+20 100 000 0000", DEBUG=True)
class TrialTests(SimpleTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        template = make_template(folder.name)
        demo_sandbox.fresh_template(template).write_bytes(template.read_bytes())  # «ابدأ فاضي» needs the emptied demo
        Path(folder.name, "shop.sqlite3").write_bytes(template.read_bytes())
        self.shop = Path(folder.name, "shop.sqlite3")
        self.boxes = Sandboxes(template, Path(folder.name) / "boxes", ttl_days=10, keep=50)
        use = mock.patch.object(demo_sandbox, "_use")
        use.start()
        self.addCleanup(use.stop)
        self.factory = RequestFactory()
        self.seen = []

        def view(request):
            self.seen.append(request.path)
            if request.path == demo_sandbox.START_PATH:
                request.demo_switch(str(self.shop))  # what the start view does: a copy of the chosen ready shop
            return HttpResponse("ok")

        self.mw = DemoSandboxMiddleware(view)
        self.mw.sandboxes = self.boxes  # this test database is not the showcase's SQLite file; the folder above is

    def call(self, method, path, now, sandbox=None, start=None, data=None, copy_start="same"):
        """``sandbox`` is the copy's id; its cookie carries ``copy_start`` (by default the trial start, as the middleware sets it)."""

        request = getattr(self.factory, method)(path, data or {})
        if sandbox is not None:
            copy_start = start if copy_start == "same" else copy_start
            request.COOKIES[COOKIE] = signed(COOKIE, SALT, f"{sandbox}.{copy_start}" if copy_start else sandbox)
        if start is not None:
            request.COOKIES[TRIAL_COOKIE] = signed(TRIAL_COOKIE, TRIAL_SALT, start)
        with mock.patch.object(demo_sandbox.time, "time", return_value=now):
            return self.mw(request)

    @staticmethod
    def cookie(response, name):
        morsel = response.cookies.get(name)
        if morsel is None or not morsel.value:
            return None
        return unsigned(name, {COOKIE: SALT, TRIAL_COOKIE: TRIAL_SALT}[name], morsel.value)

    def copy_of(self, response):
        sandbox, copy_start = demo_sandbox.split_copy_cookie(self.cookie(response, COOKIE))
        return sandbox, copy_start

    def first_copy(self, now=T0):
        response = self.call("post", "/login/", now)
        sandbox, copy_start = self.copy_of(response)
        start = int(self.cookie(response, TRIAL_COOKIE))
        self.assertEqual(copy_start, start)  # the copy's own cookie carries the same start
        return sandbox, start

    def test_the_first_copy_starts_the_trial(self):
        sandbox, start = self.first_copy()
        self.assertTrue(self.boxes.exists(sandbox))
        self.assertEqual(start, T0)

    def test_inside_the_week_everything_works_and_the_start_is_kept(self):
        sandbox, start = self.first_copy()
        response = self.call("get", "/dashboard/", T0 + 7 * DAY - 1, sandbox, start)
        self.assertEqual(response.content, b"ok")
        self.assertTrue(self.boxes.exists(sandbox))
        self.assertNotIn(TRIAL_COOKIE, response.cookies)  # no new start while the trial runs

    def test_changing_the_activity_or_starting_over_stays_inside_the_one_trial(self):
        sandbox, start = self.first_copy()
        switched = self.call("post", demo_sandbox.START_PATH, T0 + 2 * DAY, sandbox, start)
        other, other_start = self.copy_of(switched)
        self.assertNotEqual(other, sandbox)
        self.assertEqual(other_start, T0)
        self.assertNotIn(TRIAL_COOKIE, switched.cookies)
        restarted = self.call("post", demo_sandbox.RESTART_PATH, T0 + 3 * DAY, other, start)
        third, third_start = self.copy_of(restarted)
        self.assertTrue(self.boxes.exists(third))
        self.assertEqual(third_start, T0)
        self.assertNotIn(TRIAL_COOKIE, restarted.cookies)
        # ...and the swapped copy still ends with the first start.
        ended = self.call("get", "/dashboard/", T0 + 7 * DAY, third, start)
        self.assertIn("التجربة خلصت", ended.content.decode())
        self.assertFalse(self.boxes.exists(third))

    def test_after_the_week_the_copy_goes_and_every_page_says_the_trial_ended(self):
        sandbox, start = self.first_copy()
        response = self.call("get", "/dashboard/", T0 + 7 * DAY, sandbox, start)
        self.assertNotEqual(response.content, b"ok")
        self.assertFalse(self.boxes.exists(sandbox))
        page = response.content.decode()
        self.assertIn("التجربة خلصت", page)
        self.assertIn("7 أيام", page)
        self.assertIn('href="https://wa.me/201000000000?text=', page)
        self.assertIn('href="tel:+201000000000"', page)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response.cookies[COOKIE].value, "")  # the copy's cookie is cleared
        self.assertNotIn("/dashboard/", self.seen)

    def test_no_way_to_a_new_copy_once_the_trial_is_over(self):
        sandbox, start = self.first_copy()
        self.seen.clear()
        later = T0 + 8 * DAY
        before = sorted(self.boxes.root.glob("*.sqlite3"))
        for method, path in (("post", "/login/"), ("post", demo_sandbox.START_PATH), ("post", demo_sandbox.RESTART_PATH),
                             ("get", "/setup/activity/")):
            with self.subTest(path=path):
                response = self.call(method, path, later, None, start)
                self.assertIn("التجربة خلصت", response.content.decode())
                self.assertNotIn(COOKIE, {name for name, morsel in response.cookies.items() if morsel.value})
        self.assertEqual(self.seen, [])
        self.assertEqual([p for p in sorted(self.boxes.root.glob("*.sqlite3")) if p not in before], [])

    def test_clearing_only_the_trial_cookie_costs_the_copy(self):
        sandbox, start = self.first_copy()
        response = self.call("get", "/dashboard/", T0 + 6 * DAY, sandbox, None)
        self.assertFalse(self.boxes.exists(sandbox))
        self.assertEqual(response.content, b"ok")  # served from the read-only template, signed out
        again = self.call("post", "/login/", T0 + 6 * DAY)
        self.assertEqual(int(self.cookie(again, TRIAL_COOKIE)), T0 + 6 * DAY)  # a new trial, from an empty start

    def test_a_newer_trial_cookie_from_another_window_costs_the_old_copy(self):
        sandbox, start = self.first_copy()
        _, newer = self.first_copy(now=T0 + 6 * DAY)  # an incognito window gets a newer start...
        self.seen.clear()
        # ...and it is pasted next to the old copy, whose own cookie still says the first start.
        response = self.call("get", "/dashboard/", T0 + 12 * DAY, sandbox, newer, copy_start=start)
        self.assertFalse(self.boxes.exists(sandbox))
        self.assertEqual(response.content, b"ok")  # signed out, on the read-only template: the old data is gone

    def test_a_copy_cookie_without_a_start_is_not_kept(self):
        sandbox, start = self.first_copy()
        self.call("get", "/dashboard/", T0 + DAY, sandbox, start, copy_start=None)
        self.assertFalse(self.boxes.exists(sandbox))

    def test_notes_and_the_health_check_stay_open_after_the_trial(self):
        _, start = self.first_copy()
        later = T0 + 30 * DAY
        before = sorted(self.boxes.root.glob("*.sqlite3"))
        for method, path in (("get", "/healthz/"), ("post", "/healthz/"), ("post", "/demo/feedback/send/"),
                             ("get", "/demo/feedback/visits/")):
            with self.subTest(method=method, path=path):
                response = self.call(method, path, later, None, start)
                self.assertEqual(response.content, b"ok")
                self.assertNotIn(COOKIE, response.cookies)  # and no copy is made for them
        self.assertEqual(sorted(self.boxes.root.glob("*.sqlite3")), before)

    def test_english_and_no_number_set(self):
        _, start = self.first_copy()
        with override_settings(DEMO_CONTACT_WHATSAPP=""):
            response = self.call("get", "/dashboard/?lang=en", T0 + 9 * DAY, None, start)
        page = response.content.decode()
        self.assertIn("Your Hesba trial has ended", page)
        self.assertIn("7-day trial", page)
        self.assertNotIn("wa.me", page)
        self.assertIn("Contact the person who sent you the trial link.", page)

    def test_a_forged_trial_cookie_counts_as_none(self):
        sandbox, _ = self.first_copy()
        request = self.factory.get("/dashboard/")
        request.COOKIES[COOKIE] = signed(COOKIE, SALT, sandbox)
        request.COOKIES[TRIAL_COOKIE] = str(T0 + 100 * DAY)  # not signed
        self.assertIsNone(demo_sandbox.trial_start(request))

    def test_zero_days_means_no_limit(self):
        with override_settings(DEMO_TRIAL_DAYS=0):
            response = self.call("post", "/login/", T0)
            self.assertNotIn(TRIAL_COOKIE, response.cookies)
            sandbox, copy_start = self.copy_of(response)
            self.assertIsNone(copy_start)  # no trial: the copy's cookie is the id alone, as before
            self.assertEqual(self.call("get", "/dashboard/", T0 + 365 * DAY, sandbox, copy_start=None).content, b"ok")
            self.assertTrue(self.boxes.exists(sandbox))

    def test_a_negative_typo_keeps_the_week_and_a_00_number_works(self):
        with override_settings(DEMO_TRIAL_DAYS=-7):
            self.assertEqual(demo_sandbox.trial_days(), 7)
        _, start = self.first_copy()
        with override_settings(DEMO_CONTACT_WHATSAPP="00201000000000"):
            page = self.call("get", "/dashboard/?lang=EN", T0 + 8 * DAY, None, start).content.decode()
        self.assertIn('href="https://wa.me/201000000000?text=', page)
        self.assertIn("Your Hesba trial has ended", page)

    def test_day_words(self):
        self.assertEqual(demo_sandbox._days_words(1), ("يوم واحد", "one-day"))
        self.assertEqual(demo_sandbox._days_words(2), ("يومين", "2-day"))
        self.assertEqual(demo_sandbox._days_words(7), ("7 أيام", "7-day"))
        self.assertEqual(demo_sandbox._days_words(14), ("14 يوم", "14-day"))


class RealInstallTests(TestCase):
    def test_a_real_install_gets_no_trial_cookie_and_no_trial_page(self):
        # DEMO_MODE alone (no private copies) and a plain install: the trial never applies.
        with override_settings(DEMO_TRIAL_DAYS=7, DEMO_MODE=True, DEMO_SANDBOXES=False):
            response = self.client.post("/login/", {"username": "x", "password": "y"})
            self.assertNotIn(TRIAL_COOKIE, response.cookies)
            self.client.cookies[TRIAL_COOKIE] = signed(TRIAL_COOKIE, TRIAL_SALT, 1)  # an ancient start
            page = self.client.get("/login/")
            self.assertEqual(page.status_code, 200)
            self.assertNotContains(page, "التجربة خلصت")
