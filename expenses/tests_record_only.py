"""CUSTOMER-006: a site keeper whose role may record expenses (and purchase invoices) but not open the expenses register
still finds the entry form on the dashboard and in the menu, and can save an expense without landing on a page they may not see.

Everything is synthetic. The server-side checks are the ones that already existed (record permission, cashbox links, the movement guard);
these tests pin that the new doors do not loosen them."""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from cashboxes.access import set_users
from cashboxes.models import CashboxDirection, CashboxMovement
from hesba_testing.factories import make_cashbox, make_cashbox_movement, make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode
from permissions.role_services import create_role
from reports.navigation import nav_items
from reports.tests_dashboard import DASHBOARD, prepared_client

from .models import Expense, ExpenseCategory

MODULES = "customers,suppliers,items_services,sales_operations,purchases,cashboxes,reports,inventory,expenses"
KEEPER = ["cashboxes.record_expenses", "cashboxes.move_cash", "purchases.create_purchase_invoice", "master_data.manage_items"]


class RecordOnlySetup(TestCase):
    def setUp(self):
        prepared_client(activity="commercial", sub_activity="retail", modules=MODULES)
        self.owner = make_user(username="ro_owner")
        make_user_profile(user=self.owner, role=make_seeded_role(RoleCode.OWNER))
        self.keeper = make_user(username="ro_keeper")
        make_user_profile(user=self.keeper, role=create_role(name_ar="أمين عهدة", codes=KEEPER, actor=self.owner))
        self.viewer = make_user(username="ro_viewer")
        make_user_profile(user=self.viewer, role=create_role(name_ar="يشوف المصروفات", codes=KEEPER + ["cashboxes.view_expenses"], actor=self.owner))
        self.nobody = make_user(username="ro_nobody")
        make_user_profile(user=self.nobody, role=create_role(name_ar="مشتريات فقط", codes=["purchases.create_purchase_invoice"], actor=self.owner))
        self.own_box = make_cashbox(cashbox_code="CB-OWN", name_ar="عهدة الأمين")
        self.other_box = make_cashbox(cashbox_code="CB-OTH", name_ar="خزنة تانية")
        yesterday = timezone.localdate() - timezone.timedelta(days=1)
        for box in (self.own_box, self.other_box):
            make_cashbox_movement(box, CashboxDirection.IN, Decimal("1000"), movement_date=yesterday)
        set_users(self.own_box, [self.keeper], self.owner)
        self.category = ExpenseCategory.objects.filter(active=True).first()
        self.client.force_login(self.keeper)

    def form(self, cashbox):
        return {"lang": "ar", "expense_date": timezone.localdate().isoformat(), "category": self.category.pk, "cashbox": cashbox.pk,
                "amount": "150", "payee": "مورد", "description": "مصروف موقع"}


class EntryIsVisibleTests(RecordOnlySetup):
    def test_the_dashboard_offers_the_entry_form_to_the_keeper(self):
        page = self.client.get(DASHBOARD)
        self.assertContains(page, 'data-top-action="new_expense"')
        self.assertContains(page, 'data-top-action="new_purchase"')  # what they already saw, unchanged

    def test_the_menu_has_the_entry_and_no_register(self):
        keys = [item["key"] for item in nav_items(self.keeper, "ar", set(MODULES.split(",")))]
        self.assertIn("expense_entry", keys)
        self.assertNotIn("expenses", keys)

    def test_a_user_who_can_open_the_register_keeps_the_menu_and_dashboard_as_they_were(self):
        self.client.force_login(self.viewer)
        keys = [item["key"] for item in nav_items(self.viewer, "ar", set(MODULES.split(",")))]
        self.assertIn("expenses", keys)
        self.assertNotIn("expense_entry", keys)
        self.assertNotContains(self.client.get(DASHBOARD), 'data-top-action="new_expense"')

    def test_the_owner_is_unchanged(self):
        self.client.force_login(self.owner)
        keys = [item["key"] for item in nav_items(self.owner, "ar", set(MODULES.split(",")))]
        self.assertIn("expenses", keys)
        self.assertNotIn("expense_entry", keys)
        self.assertNotContains(self.client.get(DASHBOARD), 'data-top-action="new_expense"')

    def test_a_user_without_the_record_permission_gets_no_entry(self):
        self.client.force_login(self.nobody)
        keys = [item["key"] for item in nav_items(self.nobody, "ar", set(MODULES.split(",")))]
        self.assertNotIn("expense_entry", keys)
        self.assertNotContains(self.client.get(DASHBOARD), 'data-top-action="new_expense"')


class EntryStaysGuardedTests(RecordOnlySetup):
    def test_the_keeper_saves_from_their_own_cashbox_and_lands_on_a_page_they_may_open(self):
        response = self.client.post("/expenses/new/", self.form(self.own_box))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/expenses/new/"))
        self.assertEqual(self.client.get(response["Location"]).status_code, 200)
        self.assertEqual(Expense.objects.get().cashbox, self.own_box)

    def test_another_cashbox_is_refused_on_a_direct_post_and_nothing_moves(self):
        before = CashboxMovement.objects.count()
        response = self.client.post("/expenses/new/", self.form(self.other_box))
        self.assertNotEqual(response.status_code, 302)
        self.assertFalse(Expense.objects.exists())
        self.assertEqual(CashboxMovement.objects.count(), before)

    def test_the_form_offers_only_their_cashbox(self):
        page = self.client.get("/expenses/new/")
        self.assertContains(page, "عهدة الأمين")
        self.assertNotContains(page, "خزنة تانية")

    def test_the_register_stays_closed_to_them(self):
        self.assertEqual(self.client.get("/expenses/").status_code, 403)

    def test_without_the_record_permission_the_form_and_a_post_are_refused(self):
        self.client.force_login(self.nobody)
        self.assertEqual(self.client.get("/expenses/new/").status_code, 403)
        self.assertEqual(self.client.post("/expenses/new/", self.form(self.own_box)).status_code, 403)
        self.assertFalse(Expense.objects.exists())

    def test_the_many_screen_also_lands_on_a_page_they_may_open(self):
        response = self.client.get("/expenses/new/?many=1")
        self.assertEqual(response.status_code, 200)
