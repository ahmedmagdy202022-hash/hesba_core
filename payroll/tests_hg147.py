"""HG-147: the company decides how attendance becomes pay — month days, a minimum of days, overtime and leave."""

import calendar
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from attendance.models import LeaveKind, LeaveRequest, LeaveStatus

from . import services
from .models import PayrollSettings
from .tests import LAST_MONTH, TODAY, PayrollSetup


def counted(by_employee):
    """What the attendance sheet would say, per employee pk."""

    def fake(employees, first):
        return {pk: {"attended": D(row.get("attended", 0)), "absent": D(row.get("absent", 0)), "leave": D(row.get("leave", 0)),
                     "overtime_hours": D(row.get("overtime_hours", 0))} for pk, row in by_employee.items()}
    return mock.patch("payroll.services._attendance", side_effect=fake)


def settings(**values):
    row = services.rules()
    for key, value in values.items():
        setattr(row, key, value)
    row.save()
    return row


class DefaultsKeepTheOldRuleTests(PayrollSetup):
    def test_new_settings_default_to_thirty_days_manual_overtime_and_paid_leave(self):
        row = services.rules()
        self.assertEqual((row.month_days, row.min_days, row.overtime_mode, row.leave_mode), (30, 0, "manual", "paid"))

    def test_absent_days_are_a_thirtieth_of_the_month_each(self):
        with counted({self.mona.pk: {"attended": 20, "absent": 2}}):
            run = self.make_run()
        line = run.lines.get(employee=self.mona)
        self.assertEqual(line.absence_deduction, D("800.00"))  # 12,000 / 30 × 2
        self.assertEqual((line.attended_days, line.overtime_amount), (D("20"), D("0.00")))
        self.assertEqual(line.gross, D("11200.00"))


class MonthDaysAndMinimumTests(PayrollSetup):
    def test_twenty_six_month_days_raise_a_days_pay(self):
        settings(month_days=26)
        with counted({self.ali.pk: {"attended": 20, "absent": 2}}):
            run = self.make_run()
        self.assertEqual(run.lines.get(employee=self.ali).absence_deduction, D("230.77"))  # 3,000 / 26 × 2

    def test_under_the_minimum_only_the_days_attended_and_on_leave_are_paid(self):
        settings(min_days=15)
        with counted({self.ali.pk: {"attended": 8, "leave": 2, "absent": 12}}):
            run = self.make_run()
        line = run.lines.get(employee=self.ali)
        self.assertEqual(line.absence_deduction, D("2000.00"))  # paid 10 days × 100 = 1,000 of 3,000
        self.assertEqual(line.gross, D("1000.00"))

    def test_at_the_minimum_the_absent_days_are_deducted_as_usual(self):
        settings(min_days=15)
        with counted({self.ali.pk: {"attended": 15, "absent": 3}}):
            run = self.make_run()
        self.assertEqual(run.lines.get(employee=self.ali).absence_deduction, D("300.00"))

    def test_a_month_still_running_never_falls_under_the_minimum(self):
        settings(min_days=15)
        with counted({self.ali.pk: {"attended": 8, "absent": 1}}):
            run = services.prepare(TODAY.strftime("%Y-%m"), self.owner)
        self.assertEqual(run.lines.get(employee=self.ali).absence_deduction, D("100.00"))  # the days to come are not days missed

    def test_without_attendance_the_minimum_never_applies(self):
        settings(min_days=15)
        with mock.patch("payroll.services._attendance", return_value={}):
            run = self.make_run()
        self.assertEqual(run.lines.get(employee=self.ali).absence_deduction, D("0.00"))


class OvertimeTests(PayrollSetup):
    def test_hourly_overtime_is_hours_at_an_hours_pay_times_the_multiplier(self):
        settings(overtime_mode="hourly", overtime_multiplier=D("1.50"), day_hours=D("8.00"))
        with counted({self.ali.pk: {"attended": 22, "overtime_hours": "10"}}):
            run = self.make_run()
        line = run.lines.get(employee=self.ali)
        self.assertEqual(line.overtime_amount, D("187.50"))  # 10 × (100 / 8) × 1.5
        self.assertEqual(line.gross, D("3187.50"))

    def test_manual_overtime_is_typed_and_kept(self):
        with counted({self.ali.pk: {"attended": 22, "overtime_hours": "10"}}):
            run = self.make_run()
        line = run.lines.get(employee=self.ali)
        self.assertEqual((line.overtime_hours, line.overtime_amount), (D("10.00"), D("0.00")))
        line = services.change_line(line, {"overtime_amount": "450"}, self.owner)
        self.assertEqual(line.gross, D("3450.00"))
        line = services.change_line(line, {"overtime_hours": "12", "overtime_amount": "450"}, self.owner)
        self.assertEqual(line.overtime_amount, D("450.00"))  # manual: hours never reprice it

    def test_hourly_overtime_is_repriced_when_the_hours_change(self):
        settings(overtime_mode="hourly")
        with counted({self.ali.pk: {"attended": 22, "overtime_hours": "10"}}):
            line = self.make_run().lines.get(employee=self.ali)
        line = services.change_line(line, {"overtime_hours": "4", "overtime_amount": str(line.overtime_amount)}, self.owner)
        self.assertEqual(line.overtime_amount, D("75.00"))
        line = services.change_line(line, {"overtime_hours": "8", "overtime_amount": "500"}, self.owner)
        self.assertEqual(line.overtime_amount, D("500.00"))  # typed in the same save: what was typed wins

    def test_hourly_overtime_follows_a_changed_salary(self):
        """Codex on #519: a new basic salary reprices hourly overtime, unless its amount is typed in the same save."""

        settings(overtime_mode="hourly")
        with counted({self.ali.pk: {"attended": 22, "overtime_hours": "10"}}):
            line = self.make_run().lines.get(employee=self.ali)
        self.assertEqual(line.overtime_amount, D("187.50"))
        line = services.change_line(line, {"basic": "6000", "overtime_amount": "187.50"}, self.owner)
        self.assertEqual(line.overtime_amount, D("375.00"))  # 10 × (200 / 8) × 1.5
        line = services.change_line(line, {"basic": "3000", "overtime_amount": "300"}, self.owner)
        self.assertEqual(line.overtime_amount, D("300.00"))


class SheetEditTests(PayrollSetup):
    def test_a_changed_absent_count_reprices_the_deduction(self):
        line = self.make_run().lines.get(employee=self.ali)
        line = services.change_line(line, {"absent_days": "3", "absence_deduction": str(line.absence_deduction)}, self.owner)
        self.assertEqual((line.absence_deduction, line.gross), (D("300.00"), D("2700.00")))
        line = services.change_line(line, {"absent_days": "4", "absence_deduction": "250"}, self.owner)
        self.assertEqual(line.absence_deduction, D("250.00"))

    def test_the_sheet_posts_absent_days_and_overtime(self):
        run = self.make_run()
        line = run.lines.get(employee=self.ali)
        client = self.client
        client.force_login(self.owner)
        client.post(reverse("payroll:detail", args=[run.pk]), {"action": "line", "line": line.pk, "lang": "ar", "basic": "3000", "allowances": "0",
                                                               "absent_days": "2", "absence_deduction": "0", "overtime_hours": "0",
                                                               "overtime_amount": "100", "other_deductions": "0"})
        line.refresh_from_db()
        self.assertEqual((line.absent_days, line.absence_deduction, line.overtime_amount, line.gross), (D("2.00"), D("200.00"), D("100.00"), D("2900.00")))

    def test_the_print_sheet_shows_every_line_with_a_signature(self):
        run = self.make_run()
        self.client.force_login(self.owner)
        page = self.client.get(reverse("payroll:print", args=[run.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "data-payroll-sheet")
        self.assertContains(page, "منى")
        self.assertContains(page, "علي")

    def test_someone_without_payroll_never_sees_the_print_sheet(self):
        run = self.make_run()
        self.client.force_login(self.cashier)
        page = self.client.get(reverse("payroll:print", args=[run.pk]))
        self.assertNotEqual(page.status_code, 200)


class LeaveModeTests(PayrollSetup):
    def leave(self, start, days, kind=LeaveKind.ANNUAL):
        return LeaveRequest.objects.create(employee=self.ali, kind=kind, start_date=start, end_date=start, days=days,
                                           status=LeaveStatus.APPROVED, created_by=self.owner)

    def test_annual_and_casual_leave_beyond_the_yearly_balance_is_counted(self):
        first = date(2026, 6, 1)
        self.leave(date(2026, 1, 4), 20)
        self.leave(first, 3)
        self.assertEqual(services._over_balance(self.ali, first), 2)  # 23 of 21
        self.leave(first.replace(day=2), 1, kind=LeaveKind.SICK)  # sick leave is never from the balance
        self.assertEqual(services._over_balance(self.ali, first), 2)

    def test_earlier_excess_is_not_charged_again(self):
        first = date(2026, 6, 1)
        self.leave(date(2026, 1, 4), 25)
        self.leave(first, 2)
        self.assertEqual(services._over_balance(self.ali, first), 2)  # 4 over before; this month's 2 are all over


    def test_a_leave_across_two_months_is_charged_in_each(self):
        """Codex on #521: 30 Nov to 1 Dec over an exhausted balance takes a day off each month's pay, not one in all."""

        self.leave(date(2026, 1, 4), 21)  # the year's 21 days, all used
        LeaveRequest.objects.create(employee=self.ali, kind=LeaveKind.ANNUAL, start_date=date(2026, 11, 30), end_date=date(2026, 12, 1), days=2,
                                    status=LeaveStatus.APPROVED, created_by=self.owner)
        self.assertEqual((services._over_balance(self.ali, date(2026, 11, 1)), services._over_balance(self.ali, date(2026, 12, 1))), (1, 1))


    def test_leave_later_in_the_month_does_not_take_an_entitled_day_now(self):
        """Codex on #523: 20 of 21 used, one day taken on the 3rd and two approved for the 20th; on the 10th the day
        taken is the year's last entitled day, so nothing is deducted yet, as the attendance sheet counts to that day."""

        first = date(2026, 6, 1)
        self.leave(date(2026, 1, 4), 20)
        self.leave(date(2026, 6, 3), 1)
        self.leave(date(2026, 6, 20), 2)
        self.assertEqual(services._over_balance(self.ali, first, today=date(2026, 6, 10)), 0)
        self.assertEqual(services._over_balance(self.ali, first, today=date(2026, 6, 30)), 2)
        self.assertEqual(services._over_balance(self.ali, first), 2)  # a finished month: all of it
        self.assertEqual(services._over_balance(self.ali, first, today=date(2026, 5, 31)), 0)  # a month not yet begun


class RulesScreenTests(PayrollSetup):
    def test_the_rules_screen_saves_the_attendance_rules(self):
        self.client.force_login(self.owner)
        row = services.rules()
        self.client.post(reverse("payroll:rules"), {"lang": "ar", "employee_insurance_percent": row.employee_insurance_percent,
                                                    "company_insurance_percent": row.company_insurance_percent,
                                                    "insurance_min_wage": row.insurance_min_wage, "insurance_max_wage": row.insurance_max_wage,
                                                    "yearly_exemption": row.yearly_exemption, "tax_brackets": row.tax_brackets,
                                                    "high_income_steps": row.high_income_steps, "month_days": "26", "min_days": "10",
                                                    "overtime_mode": "hourly", "overtime_multiplier": "2", "day_hours": "9", "leave_mode": "balance",
                                                    "project_split": "attended"})
        row = PayrollSettings.objects.get(pk=row.pk)
        self.assertEqual((row.month_days, row.min_days, row.overtime_mode, row.overtime_multiplier, row.day_hours, row.leave_mode),
                         (26, 10, "hourly", D("2.00"), D("9.00"), "balance"))
        self.assertEqual(row.project_split, "attended")

    def test_impossible_rules_are_refused(self):
        from django.core.exceptions import ValidationError

        for bad in ({"month_days": "0"}, {"month_days": "40"}, {"day_hours": "0"}, {"min_days": "-1"}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                services.save_rules(bad, self.owner)


class RealSheetTests(PayrollSetup):
    """The attendance sheet itself, not a stand-in: every day of last month is a working day and nobody is new."""

    def setUp(self):
        from datetime import time, timedelta

        from attendance.models import AttendanceDay, Holiday, WorkSchedule
        from staff.models import Employee

        super().setUp()
        Holiday.objects.all().delete()
        Employee.objects.filter(pk=self.ali.pk).update(created_at=timezone.now() - timedelta(days=400))
        WorkSchedule.objects.create(employee=self.ali, days_off="", annual_leave_days=0)
        for day in (1, 2):  # two days in, each two hours over
            AttendanceDay.objects.create(employee=self.ali, date=LAST_MONTH.replace(day=day), check_in=time(9, 0), check_out=time(19, 0))
        for day, kind in ((3, LeaveKind.UNPAID), (4, LeaveKind.ANNUAL)):
            LeaveRequest.objects.create(employee=self.ali, kind=kind, start_date=LAST_MONTH.replace(day=day), end_date=LAST_MONTH.replace(day=day),
                                        days=1, status=LeaveStatus.APPROVED, created_by=self.owner)
        self.days = calendar.monthrange(LAST_MONTH.year, LAST_MONTH.month)[1]

    def test_by_default_the_absences_are_what_they_always_were(self):
        line = self.make_run().lines.get(employee=self.ali)
        missed = self.days - 4 + 1  # every day but the two in and the two on leave, and the unpaid day too
        self.assertEqual((line.attended_days, line.leave_days, line.absent_days, line.overtime_hours), (D("2"), D("1"), D(missed), D("4.00")))
        self.assertEqual(line.absence_deduction, (D("100") * missed).quantize(D("0.01")))
        self.assertEqual(line.overtime_amount, D("0.00"))

    def test_balance_mode_deducts_the_annual_day_beyond_a_balance_of_none(self):
        settings(leave_mode="balance", overtime_mode="hourly")
        line = self.make_run().lines.get(employee=self.ali)
        missed = self.days - 4 + 2
        self.assertEqual((line.leave_days, line.absent_days), (D("0"), D(missed)))
        self.assertEqual(line.absence_deduction, (D("100") * missed).quantize(D("0.01")))
        self.assertEqual(line.overtime_amount, D("75.00"))  # 4 h × 12.50 × 1.5


    def test_the_leave_workflow_reaches_the_balance_rule(self):
        """Codex on #519: with the «balance» rule an over-balance leave is asked for, approved and then deducted."""

        from django.core.exceptions import ValidationError

        from attendance import services as attendance

        day5 = LAST_MONTH.replace(day=5).isoformat()
        asked = {"kind": LeaveKind.ANNUAL, "start_date": day5, "end_date": day5, "approve": "1"}
        with self.assertRaises(ValidationError):  # the default «paid» rule: the balance still caps approval
            attendance.request_leave(self.ali, asked, self.owner)
        settings(leave_mode="balance")
        leave = attendance.request_leave(self.ali, asked, self.owner)
        self.assertEqual(leave.status, LeaveStatus.APPROVED)
        line = self.make_run().lines.get(employee=self.ali)
        self.assertEqual((line.leave_days, line.absent_days), (D("0"), D(self.days - 2)))  # both annual days are over a balance of none


class ProjectSplitSettingTests(PayrollSetup):
    """HG-148: posting splits each line onto the projects by the company's chosen rule."""

    def test_posting_uses_the_chosen_split(self):
        self.assertEqual(services.rules().project_split, "calendar")
        settings(project_split="attended")
        with mock.patch("projects.payroll_share.split", return_value={}) as split:
            services.post(self.make_run(), self.owner)
        self.assertEqual({call.args[1] for call in split.call_args_list}, {"attended"})
