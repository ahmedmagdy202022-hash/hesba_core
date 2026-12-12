"""HG-146, the contracting client (11 Dec 2026): shareholders and their withdrawals.

A withdrawal leaves the cashbox and lowers its balance, is booked to the partners' current account (3102) and never to
profit, carries the shareholder's name and date, and adds up on each shareholder's printable statement. Owner only."""

from datetime import timedelta
from decimal import Decimal as D

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cashboxes.parties import party_of, with_parties
from closing.models import Period, PeriodStatus
from entities import current
from entities import services as entity_services
from entities.models import Entity
from expenses.services import expense_total
from hesba_testing.factories import make_cashbox, make_customer, make_seeded_role, make_user, make_user_profile
from ledger.projector import ensure_fresh
from ledger.reports import control_balance
from ledger.statements import income_statement
from permissions.models import RoleCode
from reports.selectors import cashbox_report, profit_totals
from reports.tests_dashboard import prepared_client
from sales.services import record_customer_payment

from .models import Shareholder, ShareholderWithdrawal
from .services import add_shareholder, cancel_withdrawal, record_withdrawal, statement

TODAY = timezone.localdate()


def person(role_code, username):
    user = make_user(username=username)
    make_user_profile(user=user, role=make_seeded_role(role_code))
    return user


def cash(cashbox):
    return cashbox_report(cashbox=cashbox)[0]["balance"]


class ShareholderSetup(TestCase):
    def setUp(self):
        prepared_client(modules="customers,suppliers,items_services,sales_operations,purchases,inventory,cashboxes,expenses,reports")
        Period.objects.create(period_code="P", name="p", start_date=TODAY - timedelta(days=90), end_date=TODAY + timedelta(days=5))
        self.owner = person(RoleCode.OWNER, "sh_owner")
        self.cashbox = make_cashbox(cashbox_code="TILL", is_default=True)
        record_customer_payment("SEED", TODAY - timedelta(days=30), make_customer(customer_code="SEED", name="Seed"), self.cashbox, D("10000.00"), self.owner)
        self.ahmed = add_shareholder("أحمد طايل", self.owner, phone="01000000000")
        self.mostafa = add_shareholder("مصطفى طايل", self.owner)

    def withdraw(self, who, amount, days_ago=0, note=""):
        return record_withdrawal(shareholder=who, cashbox=self.cashbox, amount=D(amount), withdrawal_date=TODAY - timedelta(days=days_ago), user=self.owner, note=note)


class WithdrawalTests(ShareholderSetup):
    def test_a_withdrawal_leaves_the_cashbox_and_never_reaches_profit(self):
        ensure_fresh()
        profit_before = income_statement(compare=False)["net_profit"]
        totals_before, expenses_before = profit_totals(), expense_total()
        withdrawal = self.withdraw(self.ahmed, "1500.00", note="سلفة")
        self.assertEqual(cash(self.cashbox), D("8500.00"))
        ensure_fresh()
        self.assertEqual(control_balance("owner_drawings"), D("1500.00"))
        self.assertEqual(income_statement(compare=False)["net_profit"], profit_before)
        self.assertEqual((profit_totals(), expense_total()), (totals_before, expenses_before))
        movement = with_parties(self.cashbox.movements.filter(cashbox_operation=withdrawal.cashbox_operation)).get()
        self.assertEqual((movement.direction, movement.amount, party_of(movement)), ("out", D("1500.00"), "أحمد طايل"))
        self.assertEqual(withdrawal.number, "SHW-000001")

    def test_cancelling_gives_the_money_back(self):
        withdrawal = self.withdraw(self.ahmed, "700.00")
        cancel_withdrawal(withdrawal.pk, reversal_date=TODAY, reason="غلط", user=self.owner)
        self.assertEqual(cash(self.cashbox), D("10000.00"))
        ensure_fresh()
        self.assertEqual(control_balance("owner_drawings"), D("0.00"))
        with self.assertRaises(ValidationError):
            cancel_withdrawal(withdrawal.pk, reversal_date=TODAY, reason="تاني", user=self.owner)

    def test_the_statement_adds_up_each_shareholder(self):
        self.withdraw(self.ahmed, "1000.00", days_ago=20)
        second = self.withdraw(self.ahmed, "400.00", days_ago=10)
        self.withdraw(self.ahmed, "250.00", days_ago=2)
        self.withdraw(self.mostafa, "900.00", days_ago=5)
        cancel_withdrawal(second.pk, reversal_date=TODAY - timedelta(days=10), reason="غلط", user=self.owner)
        full = statement(self.ahmed)
        self.assertEqual((full["brought_forward"], full["period_total"], full["closing"]), (D("0.00"), D("1250.00"), D("1250.00")))
        self.assertEqual([(row["withdrawal"].amount, row["live"], row["running"]) for row in full["rows"]],
                         [(D("1000.00"), True, D("1000.00")), (D("400.00"), False, D("1000.00")), (D("250.00"), True, D("1250.00"))])
        window = statement(self.ahmed, TODAY - timedelta(days=12))
        self.assertEqual((window["brought_forward"], window["period_total"], window["closing"]), (D("1000.00"), D("250.00"), D("1250.00")))
        self.assertEqual(statement(self.mostafa)["closing"], D("900.00"))

    def test_the_guards(self):
        cashier = person(RoleCode.CASHIER, "sh_cashier")
        with self.assertRaises(PermissionDenied):
            record_withdrawal(shareholder=self.ahmed, cashbox=self.cashbox, amount=D("10"), withdrawal_date=TODAY, user=cashier)
        with self.assertRaises(PermissionDenied):
            add_shareholder("حد تاني", cashier)
        for amount in ("0", "-5"):
            with self.assertRaises(ValidationError):
                self.withdraw(self.ahmed, amount)
        Period.objects.create(period_code="OLD", name="old", start_date=TODAY - timedelta(days=200), end_date=TODAY - timedelta(days=91), status=PeriodStatus.CLOSED)
        with self.assertRaises(ValidationError):
            self.withdraw(self.ahmed, "10", days_ago=150)  # a closed period
        with self.assertRaises(ValidationError):
            add_shareholder("أحمد طايل", self.owner)
        self.ahmed.active = False
        self.ahmed.save()
        with self.assertRaises(ValidationError):
            self.withdraw(self.ahmed, "10")
        self.assertFalse(ShareholderWithdrawal.objects.exists())

    def test_another_entitys_cashbox_is_refused(self):
        main = Entity.objects.get(is_main=True)
        branch = entity_services.save_entity({"code": "BR2", "name_ar": "فرع", "activity_slug": "commercial", "sub_activity_slug": "retail"}, self.owner)
        theirs = make_cashbox(cashbox_code="BR-BOX", entity=branch)
        with current.working_in(main), self.assertRaises(ValidationError):
            record_withdrawal(shareholder=self.ahmed, cashbox=theirs, amount=D("10"), withdrawal_date=TODAY, user=self.owner)
        self.assertFalse(ShareholderWithdrawal.objects.exists())


class ScreenTests(ShareholderSetup):
    def test_the_owner_adds_withdraws_and_prints(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse("shareholders:index"))
        self.assertContains(page, "أحمد طايل")
        self.assertContains(page, "data-withdraw-form")
        self.client.post(reverse("shareholders:index"), {"lang": "ar", "action": "add", "name": "شريك جديد"})
        self.assertTrue(Shareholder.objects.filter(name="شريك جديد").exists())
        self.client.post(reverse("shareholders:index"), {"lang": "ar", "action": "withdraw", "shareholder": self.ahmed.pk, "cashbox": self.cashbox.pk,
                                                         "amount": "300", "withdrawal_date": TODAY.isoformat(), "note": "مصاريف شخصية"})
        withdrawal = ShareholderWithdrawal.objects.get()
        self.assertEqual((withdrawal.shareholder, withdrawal.amount, withdrawal.note), (self.ahmed, D("300.00"), "مصاريف شخصية"))
        url = reverse("shareholders:statement", args=[self.ahmed.pk])
        self.assertContains(self.client.get(url), 'data-withdrawal="SHW-000001"')
        printed = self.client.get(url, {"print": "1"})
        self.assertContains(printed, "data-print")
        self.assertContains(printed, "SHW-000001")
        self.client.post(reverse("shareholders:cancel", args=[withdrawal.pk]), {"lang": "ar", "reason": "غلط"})
        self.assertEqual(cash(self.cashbox), D("10000.00"))
        self.assertContains(self.client.get(url), "data-cancelled")

    def test_a_bad_amount_saves_nothing(self):
        self.client.force_login(self.owner)
        self.client.post(reverse("shareholders:index"), {"lang": "ar", "action": "withdraw", "shareholder": self.ahmed.pk, "cashbox": self.cashbox.pk,
                                                         "amount": "abc", "withdrawal_date": TODAY.isoformat()})
        self.assertFalse(ShareholderWithdrawal.objects.exists())

    def test_only_the_owner_and_only_with_cashboxes_on(self):
        manager = person(RoleCode.MANAGER, "sh_manager")
        self.client.force_login(manager)
        for url in (reverse("shareholders:index"), reverse("shareholders:statement", args=[self.ahmed.pk])):
            self.assertEqual(self.client.get(url).status_code, 403)
        withdrawal = self.withdraw(self.ahmed, "100")
        self.assertEqual(self.client.post(reverse("shareholders:cancel", args=[withdrawal.pk]), {"reason": "x"}).status_code, 403)
        self.assertNotContains(self.client.get(reverse("cashboxes:list")), "/shareholders/")
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse("cashboxes:list")), "/shareholders/")
        from unittest import mock

        with mock.patch("settings_core.module_gate.enabled_modules", return_value={"customers", "reports"}):
            self.assertNotEqual(self.client.get(reverse("shareholders:index")).status_code, 200)


class AccountantTests(ShareholderSetup):
    """Ahmed, 11 Dec 2026: the accountant manages shareholders too; the manager and the cashier still do not."""

    def test_the_accountant_adds_withdraws_cancels_and_sees_the_screen(self):
        accountant = person(RoleCode.ACCOUNTANT, "sh_accountant")
        someone = add_shareholder("شريك تالت", accountant)
        withdrawal = record_withdrawal(shareholder=someone, cashbox=self.cashbox, amount=D("50"), withdrawal_date=TODAY, user=accountant)
        cancel_withdrawal(withdrawal.pk, reversal_date=TODAY, reason="غلط", user=accountant)
        self.client.force_login(accountant)
        self.assertEqual(self.client.get(reverse("shareholders:index")).status_code, 200)
        self.assertEqual(self.client.get(reverse("shareholders:statement", args=[someone.pk])).status_code, 200)
        self.assertContains(self.client.get(reverse("cashboxes:list")), "/shareholders/")

    def test_the_cashier_still_cannot(self):
        cashier = person(RoleCode.CASHIER, "sh_cashier2")
        self.client.force_login(cashier)
        self.assertEqual(self.client.get(reverse("shareholders:index")).status_code, 403)


class CodexFollowUpTests(ShareholderSetup):
    """Codex on #517: the cashbox screen cannot cancel a withdrawal, and a later reversal keeps an earlier window right."""

    def test_the_cashbox_screen_and_a_waiting_approval_cannot_cancel_a_withdrawal(self):
        from types import SimpleNamespace

        from approvals.actions import _reverse_cash_operation
        from cashboxes.models import CashboxOperationStatus

        withdrawal = self.withdraw(self.ahmed, "300.00")
        self.client.force_login(self.owner)  # the guard holds for everyone, the owner included
        response = self.client.post(reverse("cashboxes:operation_cancel", args=[withdrawal.cashbox_operation_id]),
                                    {"reversal_date": TODAY.isoformat(), "reason": "من الخزنة"}, follow=True)
        self.assertContains(response, "سحب مساهم")
        withdrawal.cashbox_operation.refresh_from_db()
        self.assertEqual(withdrawal.cashbox_operation.status, CashboxOperationStatus.POSTED)
        waiting = SimpleNamespace(object_id=withdrawal.cashbox_operation_id, data={"reversal_date": TODAY.isoformat(), "reason": "x"}, requested_by=self.owner)
        with self.assertRaises(ValidationError):
            _reverse_cash_operation(waiting)
        withdrawal.cashbox_operation.refresh_from_db()
        self.assertEqual(withdrawal.cashbox_operation.status, CashboxOperationStatus.POSTED)
        self.assertEqual(cash(self.cashbox), D("9700.00"))

    def test_a_withdrawal_reversed_later_stays_in_the_earlier_window(self):
        withdrawal = self.withdraw(self.ahmed, "600.00", days_ago=20)
        self.withdraw(self.ahmed, "100.00", days_ago=3)
        cancel_withdrawal(withdrawal.pk, reversal_date=TODAY - timedelta(days=5), reason="رجّعها", user=self.owner)
        before = statement(self.ahmed, None, TODAY - timedelta(days=10))
        self.assertEqual((before["period_total"], before["closing"]), (D("600.00"), D("600.00")))
        full = statement(self.ahmed)
        self.assertEqual([(row["kind"], row["shown"], row["running"]) for row in full["rows"]],
                         [("withdrawal", D("600.00"), D("600.00")), ("reversal", D("-600.00"), D("0.00")), ("withdrawal", D("100.00"), D("100.00"))])
        self.assertEqual(full["closing"], D("100.00"))
        later = statement(self.ahmed, TODAY - timedelta(days=8))
        self.assertEqual((later["brought_forward"], later["period_total"], later["closing"]), (D("600.00"), D("-500.00"), D("100.00")))
        self.client.force_login(self.owner)
        page = self.client.get(reverse("shareholders:statement", args=[self.ahmed.pk]))
        self.assertContains(page, "data-reversal=")
        printed = self.client.get(reverse("shareholders:statement", args=[self.ahmed.pk]) + "?print=1")
        self.assertContains(printed, "رجع للخزنة")
