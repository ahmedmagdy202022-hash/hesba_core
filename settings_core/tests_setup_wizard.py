"""SETUP-WIZARD (ST5): the wizard's modules and features steps say what each option needs, as the settings screens do.

Ahmed, 20 Oct: after "ابدأ تجربة جديدة" the wizard still showed the old screens; it is where the options are first chosen.
"""

from django.test import TestCase, override_settings
from django.urls import reverse

from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode


@override_settings(DEMO_MODE=True)  # SETUP-ONE-TAP: the wizard is the showcase's
class WizardLinksTests(TestCase):
    def setUp(self):
        owner = make_user(username="wizard_owner")
        make_user_profile(user=owner, role=make_seeded_role(RoleCode.OWNER))
        self.client.force_login(owner)

    def test_the_modules_step_groups_the_modules_and_names_their_links(self):
        page = self.client.get(reverse("setup_modules"), {"lang": "ar", "activity": "commercial", "sub_activity": "retail"})
        body = page.content.decode()
        for group in ("required", "suggested", "optional"):
            self.assertIn(f'data-module-group="{group}"', body)
        self.assertRegex(body, r'data-module="purchases" data-preset-state="\w+" data-needs="suppliers" data-needed-by=""')
        self.assertRegex(body, r'data-module="suppliers" data-preset-state="\w+" data-needs="" data-needed-by="purchases"')
        self.assertIn("محتاج الموردون", body)
        self.assertIn('href="#hs-i-purchases"', body)  # its icon, from the shared sprite
        self.assertIn("closeOverNeeds();", body)

    def test_the_features_step_groups_the_features_and_says_what_they_need(self):
        page = self.client.get(reverse("setup_review"), {"lang": "ar", "activity": "commercial", "sub_activity": "retail",
                                                        "modules": "customers,items_services,sales_operations,cashboxes,reports"})
        body = page.content.decode()
        self.assertEqual([group["key"] for group in page.context["capability_groups"]], ["selling", "goods", "money", "ai"])  # A1 (HG-079): the AI group
        self.assertIn('data-capability="batches_expiry" data-needs="inventory"', body)
        self.assertIn('data-need-module="inventory" data-need-name="المخزون"', body)
        self.assertIn('data-capability="shift_required" data-needs="" data-needs-cap="pos"', body)
        self.assertIn("هتلاقيها في", body)

    def test_a_fashion_shop_is_not_offered_expiry_dates_here_either(self):
        page = self.client.get(reverse("setup_review"), {"lang": "ar", "activity": "commercial", "sub_activity": "fashion", "modules": ""})
        self.assertNotIn('data-capability="batches_expiry"', page.content.decode())

    def test_switching_language_keeps_the_ticks(self):
        # Codex on #257: the page reloads in the other language, so every word on it is in that language.
        params = {"activity": "commercial", "sub_activity": "retail", "modules": "customers", "caps": "units,vat"}
        page = self.client.get(reverse("setup_review"), {"lang": "en", **params})
        ticked = {row["slug"] for row in page.context["capability_rows"] if row["checked"]}
        self.assertEqual(ticked, {"units", "vat"})
        self.assertEqual([group["title"] for group in page.context["capability_groups"]], ["Selling and the till", "Items and stock", "Accounts and tax", "AI"])
        self.assertContains(page, "Where you find it")
        self.assertNotContains(page, "هتلاقيها في")
        self.assertIn("url.searchParams.set('caps'", page.content.decode())


@override_settings(DEMO_MODE=True)  # SETUP-ONE-TAP: the wizard is the showcase's
class WizardFrameTests(TestCase):
    """Ahmed, 20 Oct: the setup screens after "ابدأ تجربة جديدة" look like the settings screens."""

    def setUp(self):
        owner = make_user(username="frame_owner")
        make_user_profile(user=owner, role=make_seeded_role(RoleCode.OWNER))
        self.client.force_login(owner)

    def test_every_step_sits_in_the_settings_frame(self):
        for url in ("/setup/activity/?lang=ar", "/setup/activity/commercial/?lang=ar",
                    "/setup/activity/services/?lang=ar", "/setup/activity/medical/?lang=ar",
                    "/setup/modules/?lang=ar&activity=commercial&sub_activity=retail",
                    "/setup/review/?lang=ar&activity=commercial&sub_activity=retail&modules=customers"):
            body = self.client.get(url).content.decode()
            self.assertIn('class="setup-hero"', body, url)       # the navy header on top
            self.assertIn('class="setup-steps"', body, url)      # the map of the steps beside the page
            self.assertEqual(body.count('id="hs-i-modules"'), 1, url)  # the shared icons, once
