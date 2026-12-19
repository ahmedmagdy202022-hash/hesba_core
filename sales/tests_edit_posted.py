"""The contracting client (11 Dec 2026): the owner edits a posted invoice. It is cancelled the usual way and a corrected
invoice is saved and posted with a new number, in one transaction; stock, cash and the customer's account follow."""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from audit.models import AuditLog
from cashboxes.models import CashboxMovement
from hesba_testing.factories import make_cashbox, make_customer, make_item, make_location, make_seeded_role, make_user, make_user_profile, open_test_shift
from inventory.models import StockAdjustmentDirection
from inventory.services import adjust_stock, get_item_stock_quantity
from permissions.models import RoleCode

from .models import CustomerLedgerEntry, SalesInvoice
from .services import post_sales_invoice


def cash_balance(cashbox):
    total = Decimal("0")
    for movement in CashboxMovement.objects.filter(cashbox=cashbox):
        total += movement.amount if movement.direction == "in" else -movement.amount
    return total


class EditPostedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from reports.tests_dashboard import prepared_client

        prepared_client()
        cls.owner = make_user(username="edit_owner")
        make_user_profile(user=cls.owner, role=make_seeded_role(RoleCode.OWNER))
        cls.manager = make_user(username="edit_manager")
        make_user_profile(user=cls.manager, role=make_seeded_role(RoleCode.MANAGER))
        cls.customer = make_customer(customer_code="C-EDP")
        cls.location = make_location(location_code="L-EDP", is_selling_location=True, is_receiving_location=True)
        cls.cashbox = make_cashbox(cashbox_code="CB-EDP")
        cls.item = make_item(item_code="IT-EDP", default_sale_price="50")
        adjust_stock("OPEN-EDP", timezone.localdate(), cls.item, cls.location, StockAdjustmentDirection.IN, Decimal("10"), "opening", cls.owner,
                     unit_cost=Decimal("20"))

    def setUp(self):
        open_test_shift(self.owner)
        self.client.force_login(self.owner)

    def data(self, quantity="2", paid="100"):
        return {"lang": "ar", "invoice_number": "", "invoice_date": timezone.localdate().isoformat(), "customer": self.customer.pk,
                "selling_location": self.location.pk, "cashbox": self.cashbox.pk, "discount_amount": "0", "tax_amount": "0", "paid_now": paid,
                "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0", "lines-0-item": self.item.pk, "lines-0-quantity": quantity,
                "lines-0-unit_sale_price": "50"}

    def posted(self):
        self.client.post("/sales/new/?lang=ar", self.data())
        invoice = SalesInvoice.objects.latest("pk")
        post_sales_invoice(invoice.pk, self.owner)
        invoice.refresh_from_db()
        return invoice

    def ledger(self):
        total = Decimal("0")
        for entry in CustomerLedgerEntry.objects.filter(customer=self.customer):
            total += entry.due_increase - entry.due_decrease
        return total

    def test_the_owner_corrects_a_posted_invoice_and_every_balance_follows(self):
        old = self.posted()
        self.assertContains(self.client.get(f"/sales/{old.pk}/"), "data-edit-posted")
        page = self.client.get(f"/sales/{old.pk}/edit-posted/?lang=ar")
        self.assertContains(page, "data-edit-posted-note")
        response = self.client.post(f"/sales/{old.pk}/edit-posted/?lang=ar", self.data(quantity="3", paid="150"))
        new = SalesInvoice.objects.latest("pk")
        self.assertRedirects(response, f"/sales/{new.pk}/?lang=ar", fetch_redirect_response=False)
        old.refresh_from_db()
        self.assertEqual((old.status, new.status), ("cancelled", "posted"))
        self.assertNotEqual(new.invoice_number, old.invoice_number)
        self.assertEqual(new.total_amount, Decimal("150.00"))
        self.assertEqual(get_item_stock_quantity(self.item), Decimal("7"))  # 10 − 3, the old 2 came back
        self.assertEqual(cash_balance(self.cashbox), Decimal("150.00"))
        self.assertEqual(self.ledger(), Decimal("0.00"))  # paid in full, both times
        log = AuditLog.objects.get(action="edit_posted_sales_invoice")
        self.assertEqual((log.before_data["id"], log.after_data["id"]), (old.pk, new.pk))
        self.assertEqual((log.before_data.get("status"), log.after_data.get("status")), ("posted", "posted"))  # Codex on #514

    def test_a_failed_post_leaves_the_old_invoice_posted(self):
        old = self.posted()
        before = (get_item_stock_quantity(self.item), cash_balance(self.cashbox), self.ledger(), SalesInvoice.objects.count())
        response = self.client.post(f"/sales/{old.pk}/edit-posted/?lang=ar", self.data(quantity="500", paid="0"))  # not in stock
        self.assertEqual(response.status_code, 200)
        old.refresh_from_db()
        self.assertEqual(old.status, "posted")
        self.assertEqual((get_item_stock_quantity(self.item), cash_balance(self.cashbox), self.ledger(), SalesInvoice.objects.count()), before)
        self.assertFalse(AuditLog.objects.filter(action="edit_posted_sales_invoice").exists())

    def test_only_the_owner(self):
        old = self.posted()
        self.client.force_login(self.manager)
        self.assertNotContains(self.client.get(f"/sales/{old.pk}/"), "data-edit-posted")
        self.assertEqual(self.client.get(f"/sales/{old.pk}/edit-posted/").status_code, 403)
        self.assertEqual(self.client.post(f"/sales/{old.pk}/edit-posted/?lang=ar", self.data(quantity="1")).status_code, 403)
        old.refresh_from_db()
        self.assertEqual(old.status, "posted")

    def test_a_manager_is_told_on_the_page_that_the_owner_corrects_a_posted_invoice(self):
        old = self.posted()
        self.assertNotContains(self.client.get(f"/sales/{old.pk}/"), "data-owner-corrects-posted")  # the owner has the button
        self.client.force_login(self.manager)
        page = self.client.get(f"/sales/{old.pk}/?lang=ar")
        self.assertContains(page, "data-owner-corrects-posted")
        self.assertContains(page, "اطلب من المالك")

    def test_an_invoice_with_a_return_is_refused(self):
        from .services import create_sales_return

        old = self.posted()
        line = old.lines.get()
        create_sales_return(return_number="SR-EDP", return_date=timezone.localdate(), source_invoice_id=old.pk,
                            lines=[{"source_line": line, "quantity": Decimal("1")}], reason="رجّع واحدة", user=self.owner)
        self.assertNotContains(self.client.get(f"/sales/{old.pk}/"), "data-edit-posted")
        self.client.post(f"/sales/{old.pk}/edit-posted/?lang=ar", self.data(quantity="1"))
        old.refresh_from_db()
        self.assertEqual(old.status, "posted")

    def test_a_draft_or_cancelled_invoice_is_not_edited_here(self):
        self.client.post("/sales/new/?lang=ar", self.data())
        draft = SalesInvoice.objects.latest("pk")
        self.assertRedirects(self.client.get(f"/sales/{draft.pk}/edit-posted/?lang=ar"), f"/sales/{draft.pk}/?lang=ar", fetch_redirect_response=False)

    def test_where_cancelling_waits_for_approval_only_an_approver_corrects(self):
        from unittest.mock import patch

        from approvals.services import set_held_actions

        invoice = self.posted()
        set_held_actions(["sales.cancel_invoice"], self.owner)
        with patch("approvals.services.can_approve", return_value=False):
            self.assertNotContains(self.client.get(f"/sales/{invoice.pk}/?lang=ar"), "data-edit-posted")
            response = self.client.post(f"/sales/{invoice.pk}/edit-posted/?lang=ar", self.data())
        self.assertRedirects(response, f"/sales/{invoice.pk}/?lang=ar", fetch_redirect_response=False)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")
