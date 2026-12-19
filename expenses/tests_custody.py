"""The contracting client, 11 Dec 2026: a custody user («مستخدم عهدة») records expenses from their own custody cashbox only.

The custodian is built the way the owner would build them: a custom role with only «عرض المصروفات» and «تسجيل المصروفات»
and «تسجيل حركة خزنة فعلية», which an expense needs to leave a cashbox (``permissions.role_services.create_role``), then a custody given on the owner's «العُهد» page.
"""

from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from approvals.models import ApprovalRequest
from audit.models import AuditLog
from cashboxes.models import CashboxDirection, CashboxMovement
from cashboxes.services import get_cashbox_balance
from hesba_testing.factories import make_cashbox, make_cashbox_movement, make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode

from .models import Expense, ExpenseCategory, ExpenseCustody
from .services import cancel_expense, record_expense


class CustodySetup(TestCase):
    def setUp(self):
        from permissions.role_services import create_role
        from reports.tests_dashboard import prepared_client

        prepared_client(activity="contracting", sub_activity="general", modules="customers,suppliers,items_services,sales_operations,purchases,cashboxes,reports,inventory,expenses,projects,employees_technicians")
        self.owner = make_user(username="cust_owner")
        make_user_profile(user=self.owner, role=make_seeded_role(RoleCode.OWNER))
        role = create_role(name_ar="عهدة", codes=["cashboxes.view_expenses", "cashboxes.record_expenses", "cashboxes.move_cash"], actor=self.owner)
        self.custodian = make_user(username="cust_site")
        make_user_profile(user=self.custodian, role=role)
        self.custody_box = make_cashbox(cashbox_code="CB-CUST", name_ar="عهدة الموقع")
        self.main_box = make_cashbox(cashbox_code="CB-MAIN", name_ar="الخزنة الكبيرة")
        for box, amount in ((self.custody_box, "1000"), (self.main_box, "50000")):
            make_cashbox_movement(box, CashboxDirection.IN, Decimal(amount), movement_date=timezone.localdate() - timezone.timedelta(days=1))
        self.category = ExpenseCategory.objects.filter(active=True).first()
        self.client.force_login(self.owner)
        response = self.client.post("/expenses/custody/", {"user": self.custodian.pk, "cashbox": self.custody_box.pk, "lang": "ar"})
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.custodian)

    def form(self, cashbox=None, amount="200"):
        return {"lang": "ar", "expense_date": timezone.localdate().isoformat(), "category": self.category.pk,
                "cashbox": (cashbox or self.custody_box).pk, "amount": amount, "payee": "مورد رمل", "description": "نقل رمل"}

    def moves(self):
        return CashboxMovement.objects.count()


class CustodyGivenTests(CustodySetup):
    def test_the_owner_gives_and_takes_back_and_both_are_audited(self):
        custody = ExpenseCustody.objects.get()
        self.assertEqual((custody.user, custody.cashbox, custody.created_by), (self.custodian, self.custody_box, self.owner))
        self.client.force_login(self.owner)
        page = self.client.get("/expenses/custody/")
        self.assertContains(page, "data-custody-row")
        self.assertContains(page, "عهدة الموقع")
        self.client.post("/expenses/custody/", {"do": "take_back", "custody": custody.pk})
        self.assertFalse(ExpenseCustody.objects.exists())
        self.assertEqual(set(AuditLog.objects.filter(module="expenses").values_list("action", flat=True)) & {"give_custody", "take_back_custody"},
                         {"give_custody", "take_back_custody"})
        self.client.force_login(self.custodian)
        self.assertEqual(self.client.get("/expenses/custody/").status_code, 403)

    def test_the_owner_and_the_manager_manage_custodies_and_nobody_else_and_the_owner_never_gets_one(self):
        """HG-155: the manager (who manages cashboxes) gives and takes back custodies like the owner; a user who does not stays out."""

        self.assertEqual(self.client.get("/expenses/").status_code, 200)
        self.assertNotContains(self.client.get("/expenses/"), "data-custody-link")  # the custodian's own register
        clerk = make_user(username="cust_clerk")  # may record expenses, does not manage cashboxes
        make_user_profile(user=clerk, role=make_seeded_role(RoleCode.CASHIER))
        self.client.force_login(clerk)
        self.assertEqual(self.client.get("/expenses/custody/").status_code, 403)
        self.assertEqual(self.client.post("/expenses/custody/", {"user": clerk.pk, "cashbox": self.main_box.pk}).status_code, 403)
        self.assertFalse(ExpenseCustody.objects.filter(user=clerk).exists())
        manager = make_user(username="cust_manager")
        make_user_profile(user=manager, role=make_seeded_role(RoleCode.MANAGER))
        self.client.force_login(manager)
        self.assertContains(self.client.get("/expenses/"), "data-custody-link")
        self.assertEqual(self.client.get("/expenses/custody/").status_code, 200)
        self.client.post("/expenses/custody/", {"user": clerk.pk, "cashbox": self.main_box.pk, "lang": "ar"})
        given = ExpenseCustody.objects.get(user=clerk)
        self.assertEqual(given.created_by, manager)
        self.client.post("/expenses/custody/", {"do": "take_back", "custody": given.pk})
        self.assertFalse(ExpenseCustody.objects.filter(user=clerk).exists())
        self.client.force_login(self.owner)
        self.client.post("/expenses/custody/", {"user": self.owner.pk, "cashbox": self.main_box.pk})
        self.assertFalse(ExpenseCustody.objects.filter(user=self.owner).exists())

    def test_another_entitys_cashbox_cannot_be_given(self):
        from entities.current import SESSION_KEY
        from entities.models import Entity
        from entities.services import main_entity

        main_entity()
        branch = Entity.objects.create(code="BR-C", name_ar="فرع", kind="branch")
        theirs = make_cashbox(cashbox_code="CB-BR", name_ar="خزنة الفرع", entity=branch)
        other = make_user(username="cust_other")
        make_user_profile(user=other, role=make_seeded_role(RoleCode.CASHIER))
        self.client.force_login(self.owner)
        session = self.client.session
        session[SESSION_KEY] = main_entity().pk
        session.save()
        response = self.client.post("/expenses/custody/", {"user": other.pk, "cashbox": theirs.pk})
        self.assertEqual(response.status_code, 404)
        self.assertFalse(ExpenseCustody.objects.filter(user=other).exists())


class CustodianTests(CustodySetup):
    def test_a_custody_in_another_entity_is_where_the_custodian_works(self):
        """Codex on #513: the session held entity A; the custody is in B. The register shows B's custody expenses."""

        from entities.current import SESSION_KEY
        from entities.models import Entity
        from entities.services import main_entity

        main = main_entity()
        branch = Entity.objects.create(code="BR-K", name_ar="فرع", kind="branch")
        box = make_cashbox(cashbox_code="CB-BRK", name_ar="عهدة الفرع", entity=branch)
        make_cashbox_movement(box, CashboxDirection.IN, Decimal("500"), movement_date=timezone.localdate() - timezone.timedelta(days=1))
        ExpenseCustody.objects.filter(user=self.custodian).update(cashbox=box)
        self.client.force_login(self.custodian)
        session = self.client.session
        session[SESSION_KEY] = main.pk
        session.save()
        response = self.client.post("/expenses/new/", dict(self.form(cashbox=box, amount="40"), description="شاي موقع الفرع"))
        self.assertLess(response.status_code, 400)
        self.assertTrue(Expense.objects.filter(cashbox=box, description="شاي موقع الفرع").exists())
        self.assertContains(self.client.get("/expenses/"), "شاي موقع الفرع")

    def test_records_from_the_custody_cashbox_and_sees_its_balance(self):
        page = self.client.get("/expenses/new/")
        self.assertEqual(list(page.context["form"].fields["cashbox"].queryset), [self.custody_box])
        response = self.client.post("/expenses/new/", self.form())
        self.assertEqual(response.status_code, 302)
        expense = Expense.objects.get()
        self.assertEqual((expense.cashbox, expense.amount, expense.created_by), (self.custody_box, Decimal("200.00"), self.custodian))
        self.assertEqual(get_cashbox_balance(self.custody_box), Decimal("800.00"))
        listing = self.client.get("/expenses/")
        self.assertContains(listing, "data-custody-balance")
        self.assertEqual(listing.context["custody_balance"], Decimal("800.00"))

    def test_another_cashbox_is_refused_in_the_form_and_in_the_service(self):
        before = self.moves()
        response = self.client.post("/expenses/new/", self.form(cashbox=self.main_box))
        self.assertEqual(response.status_code, 200)
        self.assertEqual((Expense.objects.count(), self.moves()), (0, before))
        with self.assertRaises(PermissionDenied):
            record_expense(category=self.category, cashbox=self.main_box, amount=Decimal("10"), expense_date=timezone.localdate(),
                           description="x", user=self.custodian)
        self.assertEqual(get_cashbox_balance(self.main_box), Decimal("50000.00"))

    def test_more_than_the_custody_holds_is_refused(self):
        before = self.moves()
        response = self.client.post("/expenses/new/", self.form(amount="1500"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual((Expense.objects.count(), self.moves()), (0, before))

    def test_cannot_cancel_and_no_approval_request_is_made(self):
        from approvals.services import set_held_actions

        set_held_actions(["expenses.cancel"], self.owner)
        self.client.post("/expenses/new/", self.form())
        expense = Expense.objects.get()
        self.assertNotContains(self.client.get("/expenses/"), "op-row-cancel")
        self.assertEqual(self.client.post(f"/expenses/{expense.pk}/cancel/", {"reason": "غلط", "lang": "ar"}).status_code, 403)
        with self.assertRaises(PermissionDenied):
            cancel_expense(expense.pk, reversal_date=timezone.localdate(), reason="غلط", user=self.custodian)
        expense.refresh_from_db()
        self.assertTrue(expense.is_posted)
        self.assertFalse(ApprovalRequest.objects.exists())
        self.client.force_login(self.owner)  # the owner still can
        cancel_expense(expense.pk, reversal_date=timezone.localdate(), reason="غلط", user=self.owner)
        self.assertEqual(get_cashbox_balance(self.custody_box), Decimal("1000.00"))

    def test_the_register_shows_only_the_custody_and_no_company_figures(self):
        record_expense(category=self.category, cashbox=self.main_box, amount=Decimal("700"), expense_date=timezone.localdate(),
                       description="إيجار المكتب", user=self.owner)
        self.client.post("/expenses/new/", self.form())
        page = self.client.get("/expenses/")
        self.assertEqual([e.cashbox for e in page.context["page"].object_list], [self.custody_box])
        self.assertEqual(page.context["total"], Decimal("200.00"))
        self.assertEqual(list(page.context["cashboxes"]), [self.custody_box])
        self.assertNotContains(page, "الخزنة الكبيرة")
        self.assertNotContains(page, "إيجار المكتب")
        self.assertNotContains(page, "data-expense-outside")
        self.assertEqual((page.context["outside_payroll"], page.context["outside_bank_fees"]), (0, 0))
        self.assertEqual(self.client.get("/expenses/", {"cashbox": self.main_box.pk}).context["total"], 0)

    def test_every_other_screen_is_closed(self):
        for path in ("/dashboard/", "/cashboxes/", f"/cashboxes/{self.main_box.pk}/", "/reports/cashboxes/", "/payroll/", "/projects/workers/",
                     "/sales/", "/purchases/", "/expenses/categories/", "/expenses/custody/", "/fixed-assets/", "/start/", "/search/?q=x"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertIn(response.status_code, (302, 403))
                if response.status_code == 302:
                    self.assertTrue(response["Location"].startswith("/expenses/"), response["Location"])
        before = self.moves()
        for path in ("/cashboxes/operations/new/", f"/expenses/categories/{self.category.pk}/toggle/", "/projects/workers/"):
            with self.subTest(post=path):
                self.assertEqual(self.client.post(path, {"amount": "10"}).status_code, 403)
        self.assertEqual(self.moves(), before)
        self.category.refresh_from_db()
        self.assertTrue(self.category.active)

    def test_the_menu_is_the_expenses_register_alone(self):
        from reports.navigation import nav_items

        modules = {"customers", "suppliers", "sales_operations", "purchases", "cashboxes", "reports", "inventory", "expenses", "projects", "employees_technicians"}
        self.assertEqual([item["key"] for item in nav_items(self.custodian, "ar", modules)], ["expenses"])
        self.assertIn("expenses", [item["key"] for item in nav_items(self.owner, "ar", modules)])
        self.assertGreater(len(nav_items(self.owner, "ar", modules)), 1)

    def test_taking_the_custody_back_opens_the_role_again(self):
        self.assertEqual(self.client.get("/cashboxes/").status_code, 302)
        ExpenseCustody.objects.all().delete()
        # the fence is gone; what is left is the role's own answer (no «عرض الخزن» here: 403, not a redirect)
        self.assertEqual(self.client.get("/cashboxes/").status_code, 403)
        self.assertEqual(self.client.get("/expenses/categories/").status_code, 200)


class OwnerReviewTests(CustodySetup):
    def test_the_owner_sees_every_expense_and_filters_by_who_recorded_it(self):
        self.client.post("/expenses/new/", self.form())
        self.client.force_login(self.owner)
        record_expense(category=self.category, cashbox=self.main_box, amount=Decimal("700"), expense_date=timezone.localdate(),
                       description="إيجار المكتب", user=self.owner)
        page = self.client.get("/expenses/")
        self.assertEqual(page.context["total"], Decimal("900.00"))
        self.assertContains(page, "data-recorded-by")
        self.assertContains(page, "data-custody-link")
        mine = self.client.get("/expenses/", {"recorder": self.custodian.pk})
        self.assertEqual([e.created_by for e in mine.context["page"].object_list], [self.custodian])
        by_box = self.client.get("/expenses/", {"cashbox": self.custody_box.pk})
        self.assertEqual(by_box.context["total"], Decimal("200.00"))
