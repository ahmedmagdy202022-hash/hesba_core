"""HG-148: payroll on projects — assignments, the posted month's split, and who sees it."""

from calendar import monthrange
from datetime import time, timedelta
from decimal import Decimal as D

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from hesba_testing.factories import make_customer
from payroll import services as payroll
from payroll.models import SalaryProfile
from permissions.models import RoleCode
from reports.tests_dashboard import prepared_client
from staff.models import Employee

from . import costs, payroll_share, services
from .models import CostHeading, PayrollProjectShare
from .tests_contract import person

TODAY = timezone.localdate()
LAST_MONTH = (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1)
DAYS = monthrange(LAST_MONTH.year, LAST_MONTH.month)[1]
MODULES = "customers,suppliers,items_services,sales_operations,purchases,cashboxes,reports,inventory,expenses,projects,employees_technicians"


class ShareSetup(TestCase):
    def setUp(self):
        prepared_client(activity="contracting", sub_activity="general", modules=MODULES)
        self.owner = person(RoleCode.OWNER, "ps_owner")
        self.cashier = person(RoleCode.CASHIER, "ps_cashier")
        customer = make_customer(customer_code="C-PS", name="عميل")
        self.tower = services.save_project({"name": "البرج", "customer": customer}, self.owner)
        self.villa = services.save_project({"name": "الفيلا", "customer": customer}, self.owner)
        self.ali = Employee.objects.create(code="E2", name="علي")
        SalaryProfile.objects.create(employee=self.ali, basic=D("3000.00"), taxed=False)  # cost: 3,000 + 562.50 insurance

    def day(self, n):
        return LAST_MONTH.replace(day=n)

    def post_month(self):
        return payroll.post(payroll.prepare(LAST_MONTH.strftime("%Y-%m"), self.owner), self.owner)

    def cost(self, run):
        line = run.lines.get(employee=self.ali)
        return line.gross + line.company_insurance


class SplitTests(ShareSetup):
    def test_a_transfer_mid_month_splits_the_cost_by_calendar_days(self):
        payroll_share.assign(self.ali, self.tower, self.day(1), self.owner)
        payroll_share.assign(self.ali, self.villa, self.day(11), self.owner)
        run = self.post_month()
        cost = self.cost(run)
        tower, villa = (PayrollProjectShare.objects.get(project=p) for p in (self.tower, self.villa))
        self.assertEqual((tower.days, villa.days), (D("10"), D(DAYS - 10)))
        self.assertEqual(tower.amount, (cost * 10 / DAYS).quantize(D("0.01")))
        self.assertEqual(tower.amount + villa.amount, cost)  # nothing lost to rounding

    def test_days_on_no_project_stay_company_overhead(self):
        payroll_share.assign(self.ali, self.tower, self.day(11), self.owner)
        run = self.post_month()
        self.assertEqual(PayrollProjectShare.objects.get().amount, (self.cost(run) * (DAYS - 10) / DAYS).quantize(D("0.01")))
        payroll_share.assign(self.ali, None, TODAY.replace(day=1) + timedelta(days=40), self.owner)  # back to the office later: fine

    def test_an_assignment_made_before_the_month_carries_into_it(self):
        payroll_share.assign(self.ali, self.tower, LAST_MONTH - timedelta(days=90), self.owner)
        run = self.post_month()
        self.assertEqual(PayrollProjectShare.objects.get(project=self.tower).amount, self.cost(run))

    def test_the_project_cost_carries_the_share_under_labour_and_both_figures_agree(self):
        payroll_share.assign(self.ali, self.tower, self.day(1), self.owner)
        run = self.post_month()
        figures = services.summary(self.tower)
        self.assertEqual(figures["payroll"], self.cost(run))
        self.assertEqual(costs.actual_by_heading(self.tower)[CostHeading.LABOUR], self.cost(run))
        self.assertEqual(figures["cost"], sum(costs.actual_by_heading(self.tower).values()))

    def test_a_reversed_month_stops_counting(self):
        payroll_share.assign(self.ali, self.tower, self.day(1), self.owner)
        run = self.post_month()
        payroll.reverse(run, self.owner, "غلط")
        self.assertEqual(services.summary(self.tower)["payroll"], D("0.00"))

    def test_attended_days_split_by_the_days_present(self):
        from attendance.models import AttendanceDay

        Employee.objects.filter(pk=self.ali.pk).update(created_at=timezone.now() - timedelta(days=400))
        payroll_share.assign(self.ali, self.tower, self.day(1), self.owner)
        payroll_share.assign(self.ali, self.villa, self.day(11), self.owner)
        for n in (2, 3, 12):
            AttendanceDay.objects.create(employee=self.ali, date=self.day(n), check_in=time(9, 0), check_out=time(17, 0))
        run = payroll.prepare(LAST_MONTH.strftime("%Y-%m"), self.owner)
        line = run.lines.get(employee=self.ali)
        shares = payroll_share.split(line, "attended")
        cost = line.gross + line.company_insurance
        self.assertEqual(shares[self.tower], (D("2"), (cost * 2 / 3).quantize(D("0.01"))))
        self.assertEqual(shares[self.tower][1] + shares[self.villa][1], cost)

    def test_no_day_attended_falls_back_to_calendar_days(self):
        payroll_share.assign(self.ali, self.tower, self.day(1), self.owner)
        line = payroll.prepare(LAST_MONTH.strftime("%Y-%m"), self.owner).lines.get(employee=self.ali)
        self.assertEqual(payroll_share.split(line, "attended")[self.tower][0], D(DAYS))


    def test_a_tiny_cost_never_leaves_a_negative_share(self):
        """Codex on #520: 0.02 over four projects used to end with 0.01, 0.01, 0.01 and -0.01."""

        customer = self.tower.customer
        mall, school = (services.save_project({"name": name, "customer": customer}, self.owner) for name in ("المول", "المدرسة"))
        for project, n in ((self.tower, 1), (self.villa, 9), (mall, 17), (school, 25)):
            payroll_share.assign(self.ali, project, self.day(n), self.owner)
        line = payroll.prepare(LAST_MONTH.strftime("%Y-%m"), self.owner).lines.get(employee=self.ali)
        line.gross, line.company_insurance = D("0.02"), D("0.00")
        shares = payroll_share.split(line, "calendar")
        self.assertTrue(all(amount >= 0 for _, amount in shares.values()))
        self.assertEqual(sum(amount for _, amount in shares.values()), D("0.02"))
        line.gross = D("0.00")
        self.assertEqual(payroll_share.split(line, "calendar"), {})


class GuardTests(ShareSetup):
    def test_a_posted_month_cannot_get_a_new_or_removed_assignment(self):
        row = payroll_share.assign(self.ali, self.tower, self.day(1), self.owner)
        self.post_month()
        with self.assertRaisesMessage(ValidationError, "اترحلت"):
            payroll_share.assign(self.ali, self.villa, self.day(15), self.owner)
        with self.assertRaisesMessage(ValidationError, "اترحلت"):
            payroll_share.assign(self.ali, self.villa, LAST_MONTH - timedelta(days=30), self.owner)  # before it too
        with self.assertRaisesMessage(ValidationError, "اترحلت"):
            payroll_share.remove(row, self.owner)
        payroll_share.assign(self.ali, self.villa, TODAY.replace(day=1), self.owner)  # the month still open is fine

    def test_a_finished_project_takes_no_one(self):
        from .models import ProjectStatus

        self.villa.status = ProjectStatus.DONE
        self.villa.save()
        with self.assertRaises(ValidationError):
            payroll_share.assign(self.ali, self.villa, TODAY, self.owner)

    def test_only_payroll_managers_assign(self):
        with self.assertRaises(PermissionDenied):
            payroll_share.assign(self.ali, self.tower, TODAY, self.cashier)


class VisibilityTests(ShareSetup):
    def test_another_entity_never_sees_the_salary_share(self):
        from entities.current import working_in
        from entities.models import Entity

        payroll_share.assign(self.ali, self.tower, self.day(1), self.owner)
        self.post_month()
        branch = Entity.objects.create(code="BR2", name_ar="الفرع")
        with working_in(branch):
            self.assertEqual(services.summary(self.tower)["payroll"], D("0.00"))
            self.assertEqual(payroll_share.project_shares(self.tower), [])

    def test_the_project_page_shows_the_shares_only_to_who_sees_profit(self):
        payroll_share.assign(self.ali, self.tower, self.day(1), self.owner)
        self.post_month()
        url = reverse("projects:detail", args=[self.tower.pk])
        self.client.force_login(self.owner)
        page = self.client.get(url)
        self.assertContains(page, "data-payroll-shares")
        self.assertContains(page, 'data-figure="payroll"')
        self.client.force_login(self.cashier)
        page = self.client.get(url)
        if page.status_code == 200:
            self.assertNotContains(page, "data-payroll-shares")
            self.assertNotContains(page, 'data-figure="payroll"')

    def test_the_assignment_screen_records_a_transfer(self):
        self.client.force_login(self.owner)
        url = reverse("payroll:assignments")
        self.client.post(url, {"lang": "ar", "employee": self.ali.pk, "project": self.tower.pk, "from_date": TODAY.isoformat()})
        page = self.client.get(url)
        self.assertContains(page, "البرج")
        self.assertEqual(payroll_share.current_project(self.ali, TODAY), self.tower)

    def test_the_cashier_cannot_open_the_assignment_screen_or_post_to_it(self):
        self.client.force_login(self.cashier)
        url = reverse("payroll:assignments")
        self.assertNotEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {"lang": "ar", "employee": self.ali.pk, "project": self.tower.pk, "from_date": TODAY.isoformat()})
        self.assertIsNone(payroll_share.current_project(self.ali, TODAY))


class SalaryTableTests(ShareSetup):
    def test_profit_without_payroll_sees_the_total_but_not_the_table(self):
        from unittest import mock

        payroll_share.assign(self.ali, self.tower, self.day(1), self.owner)
        self.post_month()
        self.client.force_login(self.owner)
        with mock.patch("payroll.services.can_view", return_value=False):
            page = self.client.get(reverse("projects:detail", args=[self.tower.pk]))
        self.assertContains(page, 'data-figure="payroll"')
        self.assertNotContains(page, "data-payroll-shares")
