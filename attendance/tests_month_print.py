"""BACKLOG-005 #10: the attendance month sheet gets the same print / PDF / Excel toolbar every other reading screen has.

The toolbar is switched on by the screen's url name (``reports.report_tools.READING``); «month» was not on the list, so the sheet had
no print button. Synthetic data only. The toolbar itself runs in the browser (``report_tools.js``); these tests pin that the page carries it."""

from django.test import TestCase
from django.urls import reverse

from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode
from reports.tests_dashboard import prepared_client
from staff.models import Employee


class MonthSheetPrintTests(TestCase):
    def setUp(self):
        prepared_client(activity="contracting", sub_activity="general", modules="customers,suppliers,items_services,sales_operations,purchases,cashboxes,reports,inventory,projects,employees_technicians")
        self.owner = make_user(username="mp_owner")
        make_user_profile(user=self.owner, role=make_seeded_role(RoleCode.OWNER))
        self.ali = Employee.objects.create(code="E1", name="علي", active=True)
        self.client.force_login(self.owner)

    def test_the_month_sheet_carries_the_print_toolbar(self):
        page = self.client.get("/staff/attendance/month/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "data-report-tools")
        self.assertContains(page, "data-report-print")
        self.assertContains(page, "data-attendance-month")

    def test_one_employees_sheet_carries_it_too(self):
        page = self.client.get(f"/staff/attendance/month/?employee={self.ali.pk}")
        self.assertContains(page, "data-report-print")

    def test_the_other_attendance_screens_are_unchanged(self):
        for path in (reverse("attendance:today"), reverse("attendance:leaves")):
            with self.subTest(path=path):
                self.assertNotContains(self.client.get(path), "data-report-print")
