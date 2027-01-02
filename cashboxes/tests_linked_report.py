"""BACKLOG-005 #7: a user linked to a cashbox (HG-154) who holds «تقرير الخزن» sees that cashbox in the report and no other.

Synthetic data only. This pins what already holds, so a later change to the report cannot widen it."""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from cashboxes.access import set_users
from cashboxes.models import CashboxDirection
from hesba_testing.factories import make_cashbox, make_cashbox_movement, make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode
from permissions.role_services import create_role
from reports.tests_dashboard import prepared_client

MODULES = "customers,suppliers,items_services,sales_operations,purchases,cashboxes,reports,inventory,expenses"
CODES = ["reports.view_cashbox_report", "cashboxes.view_cashboxes", "cashboxes.record_expenses", "cashboxes.move_cash",
         "purchases.create_purchase_invoice"]


class LinkedCashboxReportTests(TestCase):
    def setUp(self):
        prepared_client(activity="commercial", sub_activity="retail", modules=MODULES)
        self.owner = make_user(username="lr_owner")
        make_user_profile(user=self.owner, role=make_seeded_role(RoleCode.OWNER))
        self.keeper = make_user(username="lr_keeper")
        make_user_profile(user=self.keeper, role=create_role(name_ar="أمين عهدة", codes=CODES, actor=self.owner))
        self.own = make_cashbox(cashbox_code="CB-LR1", name_ar="عهدة الأمين")
        self.other = make_cashbox(cashbox_code="CB-LR2", name_ar="خزنة الشركة الكبيرة")
        day = timezone.localdate() - timezone.timedelta(days=1)
        make_cashbox_movement(self.own, CashboxDirection.IN, Decimal("111"), movement_date=day)
        make_cashbox_movement(self.other, CashboxDirection.IN, Decimal("98765"), movement_date=day)
        set_users(self.own, [self.keeper], self.owner)
        self.client.force_login(self.keeper)

    def test_the_report_lists_only_the_linked_cashbox(self):
        page = self.client.get("/reports/cashboxes/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "عهدة الأمين")
        self.assertNotContains(page, "خزنة الشركة الكبيرة")
        self.assertNotContains(page, "98,765")

    def test_asking_for_another_cashbox_by_id_shows_nothing_of_it(self):
        page = self.client.get(f"/reports/cashboxes/?cashbox={self.other.pk}")
        self.assertNotContains(page, "خزنة الشركة الكبيرة")
        self.assertNotContains(page, "98,765")

    def test_the_own_cashbox_statement_opens(self):
        page = self.client.get(f"/reports/cashboxes/?cashbox={self.own.pk}")
        self.assertContains(page, "عهدة الأمين")
        self.assertContains(page, "111")

    def test_the_owner_still_sees_both(self):
        self.client.force_login(self.owner)
        page = self.client.get("/reports/cashboxes/")
        self.assertContains(page, "عهدة الأمين")
        self.assertContains(page, "خزنة الشركة الكبيرة")

