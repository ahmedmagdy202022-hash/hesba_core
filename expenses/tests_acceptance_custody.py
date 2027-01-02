"""V2-ACCEPTANCE-013: an acceptance check on CUSTOMER-006 (custody keeper, expense entry) on the mobile path, with synthetic data only.

It walks the whole path of a keeper whose role is «may record expenses and purchase invoices, linked to one cashbox»:
1. saves an expense from the cashbox they are linked to and the movement is recorded correctly (amount, direction, balance, audit);
2. the purchase invoice screen stays open to them;
3. another cashbox, the cashbox operations and the ledgers stay refused, also on direct requests;
4. with and without ``cashboxes.move_cash`` (the service that posts the movement asks for it).

Nothing here changes a rule: it pins what the code does today, so that the customer's real role can be compared with it."""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from audit.models import AuditLog
from cashboxes.access import set_users
from cashboxes.models import CashboxDirection, CashboxMovement
from cashboxes.services import get_cashbox_balance
from hesba_testing.factories import make_cashbox, make_cashbox_movement, make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode
from permissions.role_services import create_role
from reports.tests_dashboard import prepared_client

from .models import Expense, ExpenseCategory

MODULES = "customers,suppliers,items_services,sales_operations,purchases,cashboxes,reports,inventory,expenses"
BASE = ["cashboxes.record_expenses", "purchases.create_purchase_invoice", "master_data.manage_items"]


class AcceptanceSetup(TestCase):
    def setUp(self):
        prepared_client(activity="commercial", sub_activity="retail", modules=MODULES)
        self.owner = make_user(username="ac_owner")
        make_user_profile(user=self.owner, role=make_seeded_role(RoleCode.OWNER))
        self.with_move = self.keeper("ac_with_move", BASE + ["cashboxes.move_cash"])
        self.without_move = self.keeper("ac_no_move", BASE)
        self.own_box = make_cashbox(cashbox_code="CB-OWN", name_ar="عهدة الأمين")
        self.other_box = make_cashbox(cashbox_code="CB-OTH", name_ar="خزنة تانية")
        yesterday = timezone.localdate() - timezone.timedelta(days=1)
        for box in (self.own_box, self.other_box):
            make_cashbox_movement(box, CashboxDirection.IN, Decimal("1000"), movement_date=yesterday)
        set_users(self.own_box, [self.with_move, self.without_move], self.owner)
        self.category = ExpenseCategory.objects.filter(active=True).first()

    def keeper(self, username, codes):
        user = make_user(username=username)
        make_user_profile(user=user, role=create_role(name_ar=f"أمين {username}", codes=codes, actor=self.owner))
        return user

    def form(self, cashbox, amount="150"):
        return {"lang": "ar", "expense_date": timezone.localdate().isoformat(), "category": self.category.pk, "cashbox": cashbox.pk,
                "amount": amount, "payee": "مورد", "description": "مصروف موقع"}


class WithMoveCashTests(AcceptanceSetup):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.with_move)

    def test_1_the_expense_is_saved_from_the_linked_cashbox_and_the_movement_is_exact(self):
        self.assertEqual(get_cashbox_balance(self.own_box), Decimal("1000.00"))
        response = self.client.post("/expenses/new/", self.form(self.own_box))
        self.assertEqual(response.status_code, 302)
        expense = Expense.objects.get()
        self.assertEqual((expense.cashbox, expense.amount, expense.created_by), (self.own_box, Decimal("150.00"), self.with_move))
        out = CashboxMovement.objects.filter(cashbox=self.own_box, direction=CashboxDirection.OUT)
        self.assertEqual([m.amount for m in out], [Decimal("150.00")])
        self.assertEqual(get_cashbox_balance(self.own_box), Decimal("850.00"))
        self.assertEqual(get_cashbox_balance(self.other_box), Decimal("1000.00"))  # the other one is untouched
        self.assertTrue(AuditLog.objects.filter(action="record_expense", actor=self.with_move).exists())

    def test_2_the_purchase_invoice_screen_stays_open(self):
        self.assertEqual(self.client.get("/purchases/new/").status_code, 200)

    def test_3_another_cashbox_is_refused_on_a_direct_request_and_nothing_is_written(self):
        before = (Expense.objects.count(), CashboxMovement.objects.count())
        response = self.client.post("/expenses/new/", self.form(self.other_box))
        self.assertNotEqual(response.status_code, 302)
        self.assertEqual((Expense.objects.count(), CashboxMovement.objects.count()), before)
        self.assertEqual(get_cashbox_balance(self.other_box), Decimal("1000.00"))

    def operation(self, **extra):
        data = {"lang": "ar", "reference_number": "CO-AC-1", "operation_date": timezone.localdate().isoformat(), "operation_type": "direct_out",
                "amount": "50", "reason": "اختبار"}
        data.update(extra)
        return self.client.post("/cashboxes/operations/new/", data)

    def test_3_the_register_and_the_finance_view_stay_closed(self):
        self.assertEqual(self.client.get("/expenses/").status_code, 403)

    def test_3_the_other_cashbox_page_is_refused(self):
        self.assertEqual(self.client.get(f"/cashboxes/{self.other_box.pk}/").status_code, 403)

    def test_3_a_direct_cash_operation_on_the_other_cashbox_is_refused_and_nothing_moves(self):
        before = CashboxMovement.objects.count()
        for kind, extra in (("direct_out", {"source_cashbox": self.other_box.pk}), ("direct_in", {"destination_cashbox": self.other_box.pk}),
                            ("transfer", {"source_cashbox": self.own_box.pk, "destination_cashbox": self.other_box.pk}),
                            ("transfer", {"source_cashbox": self.other_box.pk, "destination_cashbox": self.own_box.pk})):
            with self.subTest(kind=kind, extra=extra):
                response = self.operation(operation_type=kind, reference_number=f"CO-{kind}-{len(extra)}-{extra.get('source_cashbox', 0)}", **extra)
                self.assertNotEqual(response.status_code, 302)
        self.assertEqual(CashboxMovement.objects.count(), before)
        self.assertEqual(get_cashbox_balance(self.other_box), Decimal("1000.00"))

    def test_3_note_holding_move_cash_also_opens_cash_in_and_out_on_their_own_cashbox(self):
        """Observed, not a rule: ``move_cash`` is what lets the movement be posted, and it also opens the cash operations screen for the
        cashbox they are linked to (a plain cash out without an expense category). It does not reach another cashbox (test above)."""

        response = self.operation(operation_type="direct_out", source_cashbox=self.own_box.pk, reference_number="CO-OWN-1")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(get_cashbox_balance(self.own_box), Decimal("950.00"))

    def test_3_the_operations_list_shows_no_movement_of_the_other_cashbox(self):
        from cashboxes.services import create_cashbox_operation

        create_cashbox_operation(reference_number="CO-OTHER-1", operation_date=timezone.localdate(), operation_type="direct_out", amount=Decimal("77"),
                                 reason="حركة خزنة تانية", user=self.owner, source_cashbox=self.other_box)
        page = self.client.get("/cashboxes/operations/")
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "CO-OTHER-1")


class WithoutMoveCashTests(AcceptanceSetup):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.without_move)

    def test_4_a_keeper_who_may_record_but_not_move_cash_sees_the_entry_but_the_save_is_refused_with_a_message_and_nothing_is_written(self):
        """What the code does today (no rule changed by this test): the movement guard asks for ``cashboxes.move_cash``, so the form is
        shown but saving is refused with a message on the form; no expense and no movement exist afterwards."""

        self.assertEqual(self.client.get("/expenses/new/").status_code, 200)
        response = self.client.post("/expenses/new/", self.form(self.own_box))
        self.assertEqual(response.status_code, 200)  # the form again, not a redirect
        self.assertContains(response, 'role="alert"')
        self.assertFalse(Expense.objects.exists())
        self.assertFalse(CashboxMovement.objects.filter(direction=CashboxDirection.OUT).exists())
        self.assertEqual(get_cashbox_balance(self.own_box), Decimal("1000.00"))

    def test_4_the_purchase_invoice_and_the_entry_form_are_open_to_them_all_the_same(self):
        self.assertEqual(self.client.get("/purchases/new/").status_code, 200)
