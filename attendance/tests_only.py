"""HG-157: the ready role «حضور وانصراف فقط»: a login with no permission that clocks in and out, and nothing else."""

from django.test import TestCase
from django.urls import reverse

from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import Role, RoleCode
from permissions.services import user_has_permission
from reports.navigation import nav_items
from reports.tests_dashboard import prepared_client
from staff.services import save_employee

from .models import AttendanceDay
from .only import is_attendance_only

MODULES = "customers,suppliers,items_services,sales_operations,purchases,inventory,cashboxes,reports,employees_technicians"


def person(role, username):
    user = make_user(username=username)
    make_user_profile(user=user, role=make_seeded_role(role))
    return user


class AttendanceOnlyTests(TestCase):
    def setUp(self):
        prepared_client("services", "maintenance", MODULES)
        self.owner = person(RoleCode.OWNER, "ao_owner")
        self.clerk = person(RoleCode.ATTENDANCE_ONLY, "ao_clerk")
        self.employee = save_employee({"name": "سعد محمود", "title": "عامل", "user": str(self.clerk.pk)}, self.owner)
        self.client.force_login(self.clerk)

    def test_the_role_is_seeded_with_no_permission(self):
        role = Role.objects.get(code="attendance_only")
        self.assertTrue(role.is_system_role)
        self.assertEqual(role.rolepermission_set.count(), 0)
        self.assertTrue(is_attendance_only(self.clerk))
        self.assertFalse(is_attendance_only(self.owner))
        self.assertFalse(user_has_permission(self.clerk, "sales.view_sales_invoices"))

    def test_they_land_on_their_attendance_page(self):
        response = self.client.get(reverse("after_login"), follow=True)
        self.assertEqual(response.redirect_chain[-1][0].split("?")[0], "/staff/attendance/me/")
        self.assertEqual(response.status_code, 200)

    def test_the_menu_is_my_attendance_alone(self):
        items = nav_items(self.clerk, "ar", set(MODULES.split(",")))
        self.assertEqual([item["key"] for item in items], ["my_attendance"])

    def test_every_other_screen_sends_them_back_and_every_other_post_is_refused(self):
        for path in ("/dashboard/", "/sales/", "/reports/", "/settings/users/", "/staff/", "/staff/attendance/", "/expenses/", "/search/",
                     "/approvals/", "/requests/mine/"):
            response = self.client.get(path)
            self.assertEqual((response.status_code, response["Location"].split("?")[0]), (302, "/staff/attendance/me/"), path)
        self.assertEqual(self.client.post("/sales/new/", {}).status_code, 403)
        self.assertEqual(self.client.post("/staff/attendance/leave/", {}).status_code, 403)

    def test_the_attendance_page_and_their_profile_stay_open(self):
        self.assertEqual(self.client.get("/staff/attendance/me/").status_code, 200)
        self.assertEqual(self.client.get("/profile/password/").status_code, 200)

    def test_they_can_clock_in_from_their_page(self):
        response = self.client.post(reverse("attendance:me"), {"lang": "ar", "action": "check"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(AttendanceDay.objects.filter(employee=self.employee).count(), 1)

    def test_the_site_calls_are_not_fenced(self):
        for name in ("attendance:phone_options", "attendance:punch_options"):
            self.assertNotEqual(self.client.post(reverse(name)).status_code, 302, name)

    def test_nobody_else_is_fenced(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get("/dashboard/").status_code, 200)
        cashier = person(RoleCode.CASHIER, "ao_cashier")
        self.client.force_login(cashier)
        self.assertEqual(self.client.get("/staff/attendance/me/").status_code, 403)  # not linked to an employee: the page's own rule
        self.assertFalse(is_attendance_only(cashier))

    def test_a_role_copied_from_it_asks_for_a_permission_instead_of_failing(self):
        self.client.force_login(self.owner)
        role = Role.objects.get(code="attendance_only")
        self.assertEqual(self.client.get(f"/settings/roles/new/?from={role.pk}").status_code, 200)
        response = self.client.post("/settings/roles/new/", {"lang": "ar", "name_ar": "نسخة", "name_en": "Copy"})
        self.assertContains(response, "اختار حاجة واحدة على الأقل")
        self.assertContains(self.client.get("/settings/roles/"), "حضور وانصراف فقط")

    def test_the_users_screen_offers_the_role(self):
        self.client.force_login(self.owner)
        self.assertContains(self.client.get("/settings/users/new/"), "حضور وانصراف فقط")


class EmployeeLoginLinkTests(TestCase):
    """HG-157: the employee's page offers the sign-in address to copy or send, and a shortcut to make the sign-in."""

    def setUp(self):
        prepared_client("services", "maintenance", MODULES)
        self.owner = person(RoleCode.OWNER, "ll_owner")
        self.client.force_login(self.owner)

    def employee(self, **extra):
        return save_employee({"name": "منى سعيد", "title": "استقبال", "phone": "01012345678", **extra}, self.owner)

    def test_an_employee_with_a_sign_in_shows_the_address_and_never_a_password(self):
        clerk = person(RoleCode.ATTENDANCE_ONLY, "ll_clerk")
        employee = self.employee(user=str(clerk.pk))
        page = self.client.get(reverse("staff:detail", args=[employee.pk]))
        self.assertContains(page, "data-login-link")
        self.assertContains(page, "http://testserver/login/?next=/staff/attendance/me/")  # the request's own host, never a fixed domain
        self.assertContains(page, "ll_clerk")
        self.assertContains(page, "https://wa.me/201012345678?text=")
        self.assertContains(page, "data-copy-link")
        self.assertNotContains(page, "password=")
        self.assertNotContains(page, "data-login-create")

    def test_the_whatsapp_message_names_the_sign_in_and_no_password(self):
        from urllib.parse import unquote

        clerk = person(RoleCode.ATTENDANCE_ONLY, "ll_clerk")
        employee = self.employee(user=str(clerk.pk))
        page = self.client.get(reverse("staff:detail", args=[employee.pk])).content.decode()
        link = page.split('href="https://wa.me/')[1].split('"')[0].replace("&amp;", "&")
        text = unquote(link.split("?text=")[1])
        self.assertIn("ll_clerk", text)
        self.assertIn("/login/?next=/staff/attendance/me/", text)
        self.assertIn("كلمة السر هتاخدها من صاحب الشغل", text)

    def test_an_employee_without_a_sign_in_offers_to_make_one(self):
        employee = self.employee()
        page = self.client.get(reverse("staff:detail", args=[employee.pk]))
        self.assertContains(page, "data-login-none")
        self.assertContains(page, f"/settings/users/new/?lang=ar&amp;employee={employee.pk}")
        self.assertNotContains(page, "data-login-link-url")

    def test_the_shortcut_starts_on_the_attendance_role_and_links_the_new_sign_in(self):
        employee = self.employee()
        role = Role.objects.get(code="attendance_only")
        form = self.client.get(f"/settings/users/new/?employee={employee.pk}")
        self.assertContains(form, 'name="employee"')
        self.assertContains(form, f'<option value="{role.pk}" selected>')
        self.assertContains(form, "منى سعيد")
        response = self.client.post(f"/settings/users/new/?employee={employee.pk}", {
            "lang": "ar", "employee": str(employee.pk), "username": "mona.s", "display_name": "منى سعيد", "phone": "01012345678", "role": str(role.pk),
            "password": "Mona-Start-2026!"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("staff:detail", args=[employee.pk])))
        employee.refresh_from_db()
        self.assertEqual(employee.user.username, "mona.s")
        self.assertEqual(employee.user.hesba_profile.role.code, "attendance_only")
        self.assertContains(self.client.get(response["Location"]), "mona.s")

    def test_the_shortcut_ignores_an_employee_who_already_has_a_sign_in(self):
        clerk = person(RoleCode.ATTENDANCE_ONLY, "ll_clerk")
        employee = self.employee(user=str(clerk.pk))
        form = self.client.get(f"/settings/users/new/?employee={employee.pk}")
        self.assertNotContains(form, 'name="employee"')


class AttendanceOnlyAndCustodyTests(TestCase):
    """Codex review on #549: the two fences must never send one user back and forth. A custody and this role are refused together,
    and if both were ever present the custody's fence alone applies (no redirect loop)."""

    def setUp(self):
        from hesba_testing.factories import make_cashbox

        prepared_client("services", "maintenance", MODULES)
        self.owner = person(RoleCode.OWNER, "cu_owner")
        self.clerk = person(RoleCode.ATTENDANCE_ONLY, "cu_clerk")
        self.box = make_cashbox(cashbox_code="CB-CU", name_ar="عهدة")
        self.client.force_login(self.owner)

    def test_a_custody_cannot_be_given_to_the_attendance_role(self):
        from django.core.exceptions import ValidationError

        from expenses.custody import give

        with self.assertRaises(ValidationError):
            give(self.clerk, self.box, self.owner)

    def test_the_role_cannot_be_given_to_a_custody_user(self):
        from django.core.exceptions import ValidationError

        from accounts.user_services import update_user_account
        from expenses.custody import give

        holder = person(RoleCode.CASHIER, "cu_cashier")
        give(holder, self.box, self.owner)
        with self.assertRaises(ValidationError) as raised:
            update_user_account(holder, actor=self.owner, role=Role.objects.get(code="attendance_only"), active=True)
        self.assertIn("attendance_only_custody", raised.exception.messages)

    def test_if_both_ever_exist_the_custody_fence_alone_applies(self):
        from expenses.models import ExpenseCustody

        ExpenseCustody.objects.create(user=self.clerk, cashbox=self.box, mode="fenced", created_by=self.owner)
        self.assertFalse(is_attendance_only(self.clerk))
        self.client.force_login(self.clerk)
        first = self.client.get("/staff/attendance/me/")
        self.assertEqual((first.status_code, first["Location"].split("?")[0]), (302, "/expenses/"))
        self.assertNotEqual(self.client.get("/expenses/").status_code, 302)  # no loop back
