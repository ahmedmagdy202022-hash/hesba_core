"""SETUP-DEMO-LOOK: a real customer's first run looks like the approved demo landing, and shares nothing else with the demo.

The demo opens on the choice of business (config/demo_first_run.py). A new customer signs in, changes the temporary
password and gets the same navy header and the same tiles; the tap on the sub-activity sets the business up with that
sub-activity's own presets and opens the dashboard, empty (SETUP-ONE-TAP: no questions). No sample
data and no demo route is ever reachable there, and a customer whose setup is finished is not touched.
"""

import re
import threading
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connections, transaction
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse

from config.demo import DEMO_TILES
from audit.models import AuditLog
from settings_core import setup_catalog as catalog
from settings_core import setup_interview as interview
from settings_core.capabilities import switched_on
from settings_core.models import ClientProfile, FeatureFlag
from settings_core.setup_services import complete_setup, enabled_modules

TEMPORARY, CHOSEN = "Synthetic-temp-1!", "Synthetic-own-22!"
#: What only the demo may say or link to.
DEMO_ONLY = ("جرّب حِسبة على نشاطك", "Try Hesba on your business", "data-demo-tile", "/demo/start/", "/demo/sample/", "بيانات تجريبية", "sample trade")
SETUP_PAGES = ("/setup/activity/", *(f"/setup/activity/{activity}/" for activity in catalog.SUB_ACTIVITY_LABELS))
#: The showcase's wizard: a customer is never shown it.
WIZARD_PAGES = ("/setup/questions/?activity=commercial&sub_activity=retail", "/setup/modules/?activity=commercial&sub_activity=retail",
                "/setup/review/?activity=commercial&sub_activity=retail&modules=customers", "/setup/complete/")
PAIRS = tuple((activity, sub) for activity, subs in catalog.SUB_ACTIVITY_LABELS.items() for sub in subs)


def new_customer():
    call_command("bootstrap_client", display_name="Synthetic shop", username="owner", password=TEMPORARY, temporary_password=True, stdout=StringIO())


def member(username, role="cashier"):
    """Someone who works for the business and may not change its settings."""

    from accounts.models import UserProfile
    from permissions.models import Role

    user = get_user_model().objects.create_user(username, password=CHOSEN)
    UserProfile.objects.update_or_create(user=user, defaults={"role": Role.objects.get(code=role), "active": True, "display_name": username})
    return user


def decision():
    """All that a setup writes: the profile, the module and feature switches, the audit trail."""

    return (ClientProfile.objects.values().get(), list(FeatureFlag.objects.order_by("pk").values()),
            AuditLog.objects.filter(action="complete_setup").count())


def trade_rows():
    from inventory.models import StockMovement
    from master_data.models import Customer, Item, Supplier
    from purchases.models import PurchaseInvoice
    from sales.models import SalesInvoice

    return {model.__name__: model.objects.count() for model in (SalesInvoice, PurchaseInvoice, Customer, Supplier, Item, StockMovement)}


@override_settings(DEMO_MODE=False)
class NewCustomerFirstRunTests(TestCase):
    def first_run(self, lang):
        new_customer()
        before = trade_rows()
        self.assertRedirects(self.client.get("/"), "/login/", fetch_redirect_response=False)
        self.assertRedirects(self.client.post("/login/", {"username": "owner", "password": TEMPORARY}), "/start/", fetch_redirect_response=False)
        self.assertIn("/profile/password/", self.client.get("/start/")["Location"])  # the temporary password goes first
        changed = self.client.post("/profile/password/", {"old_password": TEMPORARY, "new_password1": CHOSEN, "new_password2": CHOSEN, "next": "/start/"}, follow=True)
        self.assertEqual(changed.redirect_chain[-1][0], "/setup/activity/")  # straight to the choice of business
        self.assertContains(changed, "activity-grid--tiles")

        answers = {"lang": lang, "activity": "commercial", "sub_activity": "retail"}
        self.assertContains(self.client.get("/setup/activity/commercial/", {"lang": lang}), 'data-sub-activity="retail"')
        self.assertFalse(ClientProfile.get_active().setup_is_complete)  # looking saved nothing
        self.assertEqual(FeatureFlag.objects.filter(enabled=True).count(), 0)

        done = self.client.post("/setup/start/", answers, follow=True)
        self.assertEqual([url for url, _ in done.redirect_chain], [f"/dashboard/?lang={lang}"])  # no question, no stop on the way
        self.assertEqual(done.status_code, 200)
        self.assertContains(done, f'<html lang="{lang}"')
        for absent in DEMO_ONLY + ("data-demo-sample", "data-demo-bar", "data-demo-tour"):
            self.assertNotContains(done, absent)
        profile = ClientProfile.get_active()
        self.assertTrue(profile.setup_is_complete)
        self.assertEqual((profile.activity_slug, profile.sub_activity_slug), ("commercial", "retail"))
        self.assertEqual(trade_rows(), before)
        self.assertEqual(before["SalesInvoice"] + before["Item"] + before["PurchaseInvoice"], 0)
        self.assertRedirects(self.client.get("/start/"), "/dashboard/", fetch_redirect_response=False)

    def test_arabic(self):
        self.first_run("ar")

    def test_english(self):
        self.first_run("en")

    def test_every_demo_route_is_closed_to_a_signed_in_customer(self):
        new_customer()
        self.client.force_login(get_user_model().objects.create_superuser("root", password=CHOSEN))
        before = trade_rows()
        for name in ("demo_landing", "demo_start", "demo_preparing", "demo_begin", "demo_login_as", "demo_activity", "demo_sample", "demo_restart"):
            with self.subTest(route=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 404)
                self.assertEqual(self.client.post(reverse(name), {"activity": "commercial", "sub_activity": "retail", "mode": "sample"}).status_code, 404)
        self.assertEqual(self.client.get("/demo/commercial/").status_code, 404)
        self.assertEqual(trade_rows(), before)


@override_settings(DEMO_MODE=False)
class SetupPagesTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("root", password=CHOSEN))

    def test_the_gate_opens_on_the_choice_and_keeps_the_language(self):
        self.assertRedirects(self.client.get("/setup/?lang=en"), "/setup/activity/?lang=en", status_code=302)

    def test_the_tiles_are_the_demos_in_its_order_and_lead_to_the_customers_own_steps(self):
        html = self.client.get("/setup/activity/?lang=ar").content.decode()
        tiles = re.findall(r'<a class="activity-card is-active" href="([^"]+)" data-activity="(\w+)"', html)
        self.assertEqual([activity for _, activity in tiles], [tile[0] for tile in DEMO_TILES])
        for href, activity in tiles:
            self.assertEqual(href, f"/setup/activity/{activity}/?lang=ar")
        self.assertIn("نشاط تاني", html)
        self.assertEqual(html.count("<h1"), 1)

    def test_every_sub_activity_is_still_offered(self):
        for activity, subs in catalog.SUB_ACTIVITY_LABELS.items():
            with self.subTest(activity=activity):
                html = self.client.get(f"/setup/activity/{activity}/").content.decode()
                self.assertEqual(set(re.findall(r'<button[^>]* data-sub-activity="(\w+)"', html)), set(subs))
                self.assertIn("data-back-link", html)

    def test_the_sub_activity_is_one_safe_tap(self):
        for activity in catalog.SUB_ACTIVITY_LABELS:
            with self.subTest(activity=activity):
                html = self.client.get(f"/setup/activity/{activity}/").content.decode()
                form = re.search(r'<form class="activity-grid[^>]*method="post" action="/setup/start/".*?</form>', html, re.S)[0]
                self.assertIn("csrfmiddlewaretoken", form)
                self.assertIn(f'name="activity" value="{activity}"', form)
                self.assertEqual(set(re.findall(r'type="submit" name="sub_activity" value="(\w+)"', form)), set(catalog.SUB_ACTIVITY_LABELS[activity]))
                self.assertNotIn("/setup/questions/", html)

    def test_no_page_shows_a_template_comment_demo_words_or_the_wizards_steps(self):
        for url in SETUP_PAGES:
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertEqual(page.status_code, 200)
                for absent in DEMO_ONLY + ("{#", "#}", "SETUP-STEPS", "SETUP-ONE-TAP", "من 4", "أسئلة بكلام نشاطك"):
                    self.assertNotContains(page, absent)

    def test_an_old_link_to_the_questions_goes_to_the_choice_and_saves_nothing(self):
        ClientProfile.objects.create(client_code="NEW", legal_name="New", display_name="New")
        before = decision()
        for url in WIZARD_PAGES:
            with self.subTest(url=url):
                self.assertRedirects(self.client.get(url), "/setup/activity/?lang=ar", fetch_redirect_response=False)
                self.client.post(url.split("?")[0], {"activity": "commercial", "sub_activity": "retail", "modules": "customers"})
        self.assertEqual(decision(), before)

    def test_a_finished_customer_is_not_touched(self):
        profile = ClientProfile.objects.create(client_code="OLD", legal_name="Old", display_name="Old shop")
        complete_setup(profile, "medical", "clinic", "customers")
        before = decision()
        self.assertRedirects(self.client.get("/start/"), "/dashboard/", fetch_redirect_response=False)
        for url in (*SETUP_PAGES, *WIZARD_PAGES):
            with self.subTest(url=url):
                self.assertRedirects(self.client.get(url), "/dashboard/?lang=ar", fetch_redirect_response=False)
        for url in ("/setup/start/", "/setup/questions/", "/setup/complete/", "/setup/activity/"):
            with self.subTest(post=url):
                self.assertRedirects(self.client.post(url, {"activity": "commercial", "sub_activity": "retail", "modules": "inventory", "q_till": "yes"}),
                                     "/dashboard/?lang=ar", fetch_redirect_response=False)
        self.assertEqual(decision(), before)


@override_settings(DEMO_MODE=False)
class OneTapSetupTests(TestCase):
    def setUp(self):
        new_customer()
        self.owner = get_user_model().objects.get(username="owner")
        self.owner.hesba_profile.must_change_password = False
        self.owner.hesba_profile.save()
        self.client.force_login(self.owner)
        self.before = decision()

    def tap(self, activity="commercial", sub="retail", **more):
        return self.client.post("/setup/start/", {"activity": activity, "sub_activity": sub, "lang": "ar", **more})

    def test_every_sub_activity_gets_exactly_its_own_presets_and_an_empty_dashboard(self):
        self.assertEqual(len(PAIRS), 51)
        empty = trade_rows()
        for activity, sub in PAIRS:
            with self.subTest(activity=activity, sub=sub):
                expected = transaction.savepoint()
                modules, features = interview.resolve(activity, sub, interview.suggested_answers(activity, sub))
                complete_setup(ClientProfile.get_active(), activity, sub, ",".join(modules), capabilities_raw=",".join(features))
                wanted = enabled_modules(), set(switched_on())
                transaction.savepoint_rollback(expected)

                attempt = transaction.savepoint()
                self.assertRedirects(self.tap(activity, sub), "/dashboard/?lang=ar", fetch_redirect_response=False)
                profile = ClientProfile.get_active()
                self.assertEqual((profile.activity_slug, profile.sub_activity_slug, profile.activity_type), (activity, sub, catalog.ACTIVITY_TYPE_BY_SLUG[activity]))
                self.assertEqual((enabled_modules(), set(switched_on())), wanted)
                self.assertLessEqual(set(catalog.required_modules(catalog.closest(activity, sub)[0])), set(enabled_modules()))
                self.assertEqual(self.client.get("/dashboard/").status_code, 200)
                self.assertEqual((profile.display_name, trade_rows()), ("Synthetic shop", empty))
                transaction.savepoint_rollback(attempt)

    def test_the_temporary_password_comes_first(self):
        self.owner.hesba_profile.must_change_password = True
        self.owner.hesba_profile.save()
        self.assertIn("/profile/password/", self.tap()["Location"])
        self.assertEqual(decision(), self.before)

    def test_only_a_post_with_its_csrf_token_by_someone_signed_in(self):
        self.assertEqual(self.client.get("/setup/start/?activity=commercial&sub_activity=retail").status_code, 405)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.owner)
        self.assertEqual(strict.post("/setup/start/", {"activity": "commercial", "sub_activity": "retail"}).status_code, 403)
        self.assertIn("/login/", Client().post("/setup/start/", {"activity": "commercial", "sub_activity": "retail"})["Location"])
        self.assertEqual(decision(), self.before)

    def test_whoever_may_not_change_the_settings_may_not_set_up(self):
        for role in ("cashier", "manager"):
            user = member(role, role)
            allowed = user.hesba_profile.role.rolepermission_set.filter(permission__code="settings.manage_settings", allow=True).exists()
            if allowed:
                continue
            with self.subTest(role=role):
                self.client.force_login(user)
                self.assertRedirects(self.client.get("/start/"), "/dashboard/", fetch_redirect_response=False)
                self.assertEqual(self.client.get("/dashboard/").status_code, 200)  # their own screen, not a loop
                self.assertRedirects(self.client.get("/setup/activity/commercial/"), "/dashboard/?lang=ar", fetch_redirect_response=False)
                for url in ("/setup/start/", "/setup/questions/", "/setup/complete/"):
                    self.assertEqual(self.client.post(url, {"activity": "commercial", "sub_activity": "retail"}).status_code, 403)
        self.assertEqual(decision(), self.before)

    def test_an_owner_who_is_no_superuser_may(self):
        self.client.force_login(member("partner", "owner"))
        self.assertRedirects(self.client.get("/start/"), "/setup/", fetch_redirect_response=False)
        self.tap("other", "mixed")
        self.assertTrue(ClientProfile.get_active().setup_is_complete)

    def test_an_unknown_choice_saves_nothing_and_asks_again(self):
        for activity, sub in (("", ""), ("commercial", ""), ("commercial", "clinic"), ("nope", "retail"), ("other", "general")):
            with self.subTest(activity=activity, sub=sub):
                self.assertRedirects(self.tap(activity, sub), "/setup/activity/?lang=ar", fetch_redirect_response=False)
        self.assertEqual(decision(), self.before)

    def test_a_second_tap_changes_nothing(self):
        self.tap("medical", "clinic")
        first = decision()
        self.assertEqual(first[2], 1)
        for choice in (("medical", "clinic"), ("commercial", "retail")):
            self.assertRedirects(self.tap(*choice), "/dashboard/?lang=ar", fetch_redirect_response=False)
        self.assertEqual(decision(), first)

    def test_a_failure_leaves_the_business_as_it_was_and_the_next_tap_works(self):
        with mock.patch("closing.services.provision_period_for", side_effect=RuntimeError("synthetic")), self.assertRaises(RuntimeError):
            self.tap()
        self.assertEqual(decision(), self.before)
        self.tap()
        self.assertTrue(ClientProfile.get_active().setup_is_complete)

    def test_modules_change_later_in_settings(self):
        self.tap()
        self.client.post("/settings/modules/", {"module": "expenses", "enabled": "0"})
        self.assertNotIn("expenses", enabled_modules())
        self.client.post("/settings/modules/", {"module": "expenses", "enabled": "1"})
        self.assertIn("expenses", enabled_modules())


@override_settings(DEMO_MODE=False)
class TwoTapsAtOnceTests(TransactionTestCase):
    serialized_rollback = True

    @skipUnlessDBFeature("has_select_for_update")
    def test_one_tap_wins_whole(self):
        """PostgreSQL only: two different taps at the same moment; the row lock lets one set the business up."""

        new_customer()
        owner = get_user_model().objects.get(username="owner")
        owner.hesba_profile.must_change_password = False
        owner.hesba_profile.save()
        gate, answers = threading.Barrier(2), []

        def tap(activity, sub):
            try:
                client = Client()
                client.force_login(owner)
                gate.wait(20)
                answers.append(client.post("/setup/start/", {"activity": activity, "sub_activity": sub})["Location"])
            finally:
                connections.close_all()

        taps = [threading.Thread(target=tap, args=choice) for choice in (("medical", "clinic"), ("commercial", "retail"))]
        for thread in taps:
            thread.start()
        for thread in taps:
            thread.join(60)
        self.assertEqual(answers, ["/dashboard/?lang=ar"] * 2)
        self.assertEqual(AuditLog.objects.filter(action="complete_setup").count(), 1)
        activity, sub = ClientProfile.objects.values_list("activity_slug", "sub_activity_slug").get()
        modules, _ = interview.resolve(activity, sub, interview.suggested_answers(activity, sub))
        self.assertLessEqual(set(modules), set(enabled_modules()))


class DemoStaysTheDemoTests(TestCase):
    @override_settings(DEMO_MODE=True, DEMO_PASSWORD="Demo-pass-1")
    def test_the_demo_landing_is_as_it_was(self):
        for lang, title in (("ar", "جرّب حِسبة على نشاطك"), ("en", "Try Hesba on your business")):
            with self.subTest(lang=lang):
                page = self.client.get("/", {"lang": lang})
                self.assertContains(page, title)
                self.assertContains(page, "data-demo-tile", count=len(DEMO_TILES))
                self.assertContains(page, 'class="fr-head"')


    @override_settings(DEMO_MODE=True, DEMO_PASSWORD="Demo-pass-1")
    def test_the_demos_wizard_still_asks_and_the_customers_tap_is_closed_there(self):
        self.client.force_login(get_user_model().objects.create_superuser("root", password=CHOSEN))
        page = self.client.get("/setup/activity/commercial/")
        self.assertContains(page, 'method="get" action="/setup/questions/"')
        self.assertContains(page, "من 4")
        self.assertContains(self.client.get("/setup/questions/?activity=commercial&sub_activity=retail"), "data-questions-form")
        self.assertEqual(self.client.post("/setup/start/", {"activity": "commercial", "sub_activity": "retail"}).status_code, 404)


class TemplateCommentTests(SimpleTestCase):
    def test_no_template_has_a_brace_comment_over_several_lines(self):
        """Django's {# #} ends on its own line; over two lines it is printed to the customer."""

        from django.conf import settings

        broken = [str(path.relative_to(settings.BASE_DIR)) for path in (settings.BASE_DIR / "templates").rglob("*.html")
                  if any(line.rfind("{#") > line.rfind("#}") for line in path.read_text(encoding="utf-8").splitlines())]
        self.assertEqual(broken, [])
