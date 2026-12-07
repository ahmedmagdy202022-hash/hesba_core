"""The owner edits the company name on the company-details page (ClientProfile.display_name)."""

from django.test import TestCase

from audit.models import AuditLog
from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode
from reports.tests_dashboard import prepared_client
from settings_core.models import ClientProfile

from .company import company_details
from .views import WORDS

COMPANY = "/settings/company/"


def person(role_code, username):
    user = make_user(username=username)
    make_user_profile(user=user, role=make_seeded_role(role_code))
    return user


class CompanyNameTests(TestCase):
    def setUp(self):
        self.profile = prepared_client(modules="customers,suppliers,items_services,sales_operations,purchases,inventory,cashboxes,pdf_printing,reports")
        self.owner = person(RoleCode.OWNER, "name_owner")
        self.client.force_login(self.owner)

    def name(self):
        return ClientProfile.objects.get(pk=self.profile.pk).display_name

    def post(self, name, lang="ar", **extra):
        return self.client.post(COMPANY, {"action": "details", "lang": lang, "company_name": name, **extra}, follow=True)

    def test_form_shows_an_editable_name_field_in_arabic_and_english(self):
        ar = self.client.get(COMPANY)
        self.assertContains(ar, 'name="company_name"')
        self.assertContains(ar, "اسم الشركة")
        self.assertContains(ar, "Demo Store")
        self.assertNotContains(ar, "بيتاخد من الإعدادات الأساسية")
        en = self.client.get(COMPANY, {"lang": "en"})
        self.assertContains(en, "Company name")
        self.assertContains(en, 'name="company_name"')
        self.assertNotContains(en, "comes from the basic settings")

    def test_manager_changes_the_name_it_is_audited_and_shows_on_the_page(self):
        response = self.post("  شركة النور للتجارة  ")
        self.assertContains(response, "تم حفظ بيانات الشركة")
        self.assertEqual(self.name(), "شركة النور للتجارة")
        self.assertEqual(company_details()["name"], "شركة النور للتجارة")
        self.assertContains(self.client.get(COMPANY), "شركة النور للتجارة")
        self.assertEqual(ClientProfile.objects.get(pk=self.profile.pk).legal_name, "Demo Legal")
        entry = AuditLog.objects.get(action="update_company_name")
        self.assertEqual(entry.actor, self.owner)
        self.assertEqual(entry.before_data, {"display_name": "Demo Store"})
        self.assertEqual(entry.after_data, {"display_name": "شركة النور للتجارة"})

    def test_a_name_only_change_counts_as_a_change_in_english_too(self):
        self.assertContains(self.post("Nour Trading", lang="en"), "Company details saved.")
        self.assertEqual(self.name(), "Nour Trading")

    def test_unchanged_name_writes_nothing(self):
        before = ClientProfile.objects.get(pk=self.profile.pk).updated_at
        self.assertContains(self.post("Demo Store"), "مفيش تغيير")
        self.assertEqual(ClientProfile.objects.get(pk=self.profile.pk).updated_at, before)
        self.assertFalse(AuditLog.objects.filter(action="update_company_name").exists())
        self.assertContains(self.post(" Demo Store ", lang="en"), WORDS["en"]["unchanged"])

    def test_empty_name_is_rejected_and_nothing_else_is_saved(self):
        response = self.post("   ", **{"company.phone": "0100"})
        self.assertContains(response, "اكتب اسم الشركة")
        self.assertContains(response, "0100")  # what was typed comes back
        self.assertEqual(self.name(), "Demo Store")
        self.assertEqual(company_details()["phone"], "")
        self.assertFalse(AuditLog.objects.filter(action__in=["update_company_name", "update_company_details"]).exists())
        self.assertContains(self.post("", lang="en"), "Enter the company name.")
        self.assertEqual(self.name(), "Demo Store")

    def test_name_longer_than_the_column_is_rejected(self):
        self.assertContains(self.post("x" * 256), "255")
        self.assertEqual(self.name(), "Demo Store")

    def test_other_details_still_save_without_a_name_field(self):
        self.client.post(COMPANY, {"action": "details", "company.phone": "0122"}, follow=True)
        self.assertEqual(company_details()["phone"], "0122")
        self.assertEqual(self.name(), "Demo Store")

    def test_non_manager_cannot_change_the_name(self):
        from hesba_testing.factories import grant, make_role
        from permissions.models import Permission

        role = make_role(code="SETTINGS-VIEW-ONLY")
        grant(role, Permission.objects.get(code="settings.view_settings"))
        viewer = make_user(username="name_viewer")
        make_user_profile(user=viewer, role=role)
        self.client.force_login(viewer)
        page = self.client.get(COMPANY)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="company_name"')
        self.assertContains(page, "Demo Store")  # shown read-only
        self.assertEqual(self.post("Hacked").status_code, 403)
        self.assertEqual(self.name(), "Demo Store")
        self.assertFalse(AuditLog.objects.filter(action="update_company_name").exists())
