"""The contracting client, 11 Dec 2026: «تقرير المشاريع» is offered in the reports hub too, to those the report opens for."""

from django.urls import reverse

from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode
from projects.tests_contract import ContractSetup


class ProjectsReportCardTests(ContractSetup):
    def hub(self, lang="ar"):
        return self.client.get(reverse("report_hub") + f"?lang={lang}").content.decode()

    def test_the_owner_sees_the_card_first_and_it_opens(self):
        self.client.force_login(self.owner)
        page = self.hub()
        self.assertIn("تقرير المشاريع", page)
        self.assertIn('href="/projects/report/?lang=ar" data-activity-report', page)
        self.assertIn("Projects report", self.hub("en"))
        self.assertEqual(self.client.get("/projects/report/").status_code, 200)

    def test_not_offered_to_whom_the_report_refuses(self):
        cashier = make_user(username="rep_cashier")
        make_user_profile(user=cashier, role=make_seeded_role(RoleCode.CASHIER))
        self.client.force_login(cashier)
        if self.client.get(reverse("report_hub")).status_code == 200:
            self.assertNotIn("/projects/report/", self.hub())
        self.assertEqual(self.client.get("/projects/report/").status_code, 403)

    def test_not_offered_when_the_projects_module_is_off(self):
        from unittest.mock import patch

        from settings_core import module_gate

        on = set(module_gate.enabled_modules()) - {"projects"}
        self.client.force_login(self.owner)
        with patch("settings_core.module_gate.enabled_modules", return_value=on):
            self.assertNotIn("/projects/report/", self.hub())
