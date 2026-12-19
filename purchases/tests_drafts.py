"""The contracting client, 11 Dec 2026: edit or delete a purchase draft, and the owner corrects a posted purchase invoice.

A draft moves nothing, so editing takes it out and saves the corrected one under its number, and deleting removes it.
A posted invoice is corrected by cancelling it (stock, cash and supplier-ledger rows reversed on its own date) and saving
and posting the corrected one with a new number, all in one transaction: if anything fails, the old one stays posted.
"""

from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from cashboxes.models import CashboxMovement
from hesba_testing.factories import make_cashbox, make_item, make_location, make_seeded_role, make_supplier, make_user, make_user_profile
from inventory.models import StockMovement
from permissions.models import RoleCode

from .models import PurchaseInvoice, SupplierLedgerEntry


class PurchaseEditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from reports.tests_dashboard import prepared_client

        prepared_client()
        cls.owner = make_user(username="pur_edit_owner")
        make_user_profile(user=cls.owner, role=make_seeded_role(RoleCode.OWNER))
        cls.supplier = make_supplier(supplier_code="S-PED")
        cls.location = make_location(location_code="L-PED", is_receiving_location=True)
        cls.cashbox = make_cashbox(cashbox_code="CB-PED")
        cls.item = make_item(item_code="IT-PED")
        cls.other = make_item(item_code="IT-PED2")

    def setUp(self):
        self.client.force_login(self.owner)

    def form_data(self, item=None, quantity="4", price="25", number="", paid="0", then=None):
        data = {"lang": "ar", "invoice_number": number, "invoice_date": timezone.localdate().isoformat(), "supplier": self.supplier.pk,
                "receiving_location": self.location.pk, "cashbox": self.cashbox.pk, "discount_amount": "0", "tax_amount": "0",
                "paid_now": paid, "notes": "", "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0",
                "lines-MAX_NUM_FORMS": "1000", "lines-0-item": (item or self.item).pk, "lines-0-quantity": quantity,
                "lines-0-unit_purchase_price": price, "lines-0-line_discount_amount": "0"}
        if then:
            data["then"] = then
        return data

    def new_invoice(self, **kwargs):
        response = self.client.post(reverse("purchases:create") + "?lang=ar", self.form_data(**kwargs))
        self.assertEqual(response.status_code, 302)
        return PurchaseInvoice.objects.latest("pk")

    def moves(self):
        return (StockMovement.objects.count(), CashboxMovement.objects.count(), SupplierLedgerEntry.objects.count())

    def stock(self, item):
        from inventory.services import get_item_stock_quantity

        return get_item_stock_quantity(item)

    def cash(self):
        rows = CashboxMovement.objects.filter(cashbox=self.cashbox)
        return sum((row.amount if row.direction == "in" else -row.amount for row in rows), Decimal("0"))

    def supplier_due(self):
        rows = SupplierLedgerEntry.objects.filter(supplier=self.supplier)
        return sum((row.due_increase - row.due_decrease for row in rows), Decimal("0"))

    # --- drafts ---------------------------------------------------------------------------------------------------

    def test_a_draft_offers_edit_and_delete(self):
        draft = self.new_invoice()
        page = self.client.get(f"/purchases/{draft.pk}/?lang=ar")
        self.assertContains(page, "data-edit-draft")
        self.assertContains(page, "data-delete-draft")
        form = self.client.get(f"/purchases/{draft.pk}/edit/?lang=ar")
        self.assertEqual(form.status_code, 200)
        self.assertEqual(form.context["form"].initial["invoice_number"], draft.invoice_number)
        self.assertContains(form, "تعديل المسودة")

    def test_editing_a_draft_keeps_its_number_and_moves_nothing(self):
        draft = self.new_invoice()
        before = self.moves()
        response = self.client.post(f"/purchases/{draft.pk}/edit/?lang=ar", self.form_data(self.other, "3", "40", number=draft.invoice_number))
        edited = PurchaseInvoice.objects.get(invoice_number=draft.invoice_number)
        self.assertRedirects(response, f"/purchases/{edited.pk}/?lang=ar", fetch_redirect_response=False)
        self.assertFalse(PurchaseInvoice.objects.filter(pk=draft.pk).exists())
        self.assertEqual((edited.status, edited.total_amount), ("draft", Decimal("120.00")))
        self.assertEqual([(line.item, line.quantity) for line in edited.lines.all()], [(self.other, Decimal("3.000"))])
        self.assertEqual(self.moves(), before)
        self.assertTrue(AuditLog.objects.filter(action="edit_purchase_draft").exists())

    def test_a_failed_draft_edit_leaves_the_draft_as_it_was(self):
        draft = self.new_invoice()
        with patch("purchases.views.create_purchase_draft_with_tax", side_effect=ValidationError("boom")):
            response = self.client.post(f"/purchases/{draft.pk}/edit/?lang=ar", self.form_data(self.other, number=draft.invoice_number))
        self.assertEqual(response.status_code, 200)
        draft.refresh_from_db()
        self.assertEqual([line.item for line in draft.lines.all()], [self.item])

    def test_deleting_a_draft_removes_it_and_is_audited(self):
        draft = self.new_invoice()
        response = self.client.post(f"/purchases/{draft.pk}/delete/", {"lang": "ar"})
        self.assertRedirects(response, "/purchases/?lang=ar", fetch_redirect_response=False)
        self.assertFalse(PurchaseInvoice.objects.filter(pk=draft.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action="delete_purchase_draft").exists())

    def test_a_get_does_not_delete(self):
        draft = self.new_invoice()
        self.client.get(f"/purchases/{draft.pk}/delete/")
        self.assertTrue(PurchaseInvoice.objects.filter(pk=draft.pk).exists())

    def test_a_posted_invoice_is_not_deleted_or_edited_as_a_draft(self):
        invoice = self.new_invoice(then="post")
        self.assertEqual(invoice.status, "posted")
        before = self.moves()
        self.client.post(f"/purchases/{invoice.pk}/delete/", {"lang": "ar"})
        self.client.post(f"/purchases/{invoice.pk}/edit/?lang=ar", self.form_data(self.other, number=invoice.invoice_number))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")
        self.assertEqual(self.moves(), before)

    # --- posted: the owner's correction ---------------------------------------------------------------------------

    def test_the_owner_corrects_a_posted_invoice_and_every_balance_follows(self):
        invoice = self.new_invoice(quantity="4", price="25", paid="40", then="post")
        self.assertEqual((self.stock(self.item), self.cash(), self.supplier_due()), (Decimal("4"), Decimal("-40"), Decimal("60")))
        page = self.client.get(f"/purchases/{invoice.pk}/?lang=ar")
        self.assertContains(page, "data-edit-posted")
        form = self.client.get(f"/purchases/{invoice.pk}/edit-posted/?lang=ar")
        self.assertContains(form, "data-edit-posted-note")
        self.assertEqual(form.context["form"].initial.get("invoice_number", ""), "")

        response = self.client.post(f"/purchases/{invoice.pk}/edit-posted/?lang=ar", self.form_data(self.item, "2", "30", paid="10"))
        corrected = PurchaseInvoice.objects.latest("pk")
        self.assertRedirects(response, f"/purchases/{corrected.pk}/?lang=ar", fetch_redirect_response=False)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "cancelled")
        self.assertNotEqual(corrected.invoice_number, invoice.invoice_number)
        self.assertEqual((corrected.status, corrected.total_amount), ("posted", Decimal("60.00")))
        self.assertEqual((self.stock(self.item), self.cash(), self.supplier_due()), (Decimal("2"), Decimal("-10"), Decimal("50")))
        log = AuditLog.objects.get(action="edit_posted_purchase_invoice")
        self.assertEqual((log.before_data.get("status"), log.after_data.get("status")), ("posted", "posted"))  # Codex on #523

    def test_a_failed_post_leaves_the_old_invoice_posted(self):
        invoice = self.new_invoice(paid="40", then="post")
        before = (self.moves(), self.stock(self.item), self.cash(), self.supplier_due())
        count = PurchaseInvoice.objects.count()
        with patch("purchases.services.post_purchase_invoice", side_effect=ValidationError("boom")):
            response = self.client.post(f"/purchases/{invoice.pk}/edit-posted/?lang=ar", self.form_data(self.item, "2", "30"))
        self.assertEqual(response.status_code, 200)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")
        self.assertEqual(PurchaseInvoice.objects.count(), count)
        self.assertEqual((self.moves(), self.stock(self.item), self.cash(), self.supplier_due()), before)

    def test_only_the_owner_corrects_a_posted_invoice(self):
        invoice = self.new_invoice(then="post")
        manager = make_user(username="pur_edit_manager")
        make_user_profile(user=manager, role=make_seeded_role(RoleCode.MANAGER))
        self.client.force_login(manager)
        self.assertNotContains(self.client.get(f"/purchases/{invoice.pk}/?lang=ar"), "data-edit-posted")
        self.assertEqual(self.client.get(f"/purchases/{invoice.pk}/edit-posted/?lang=ar").status_code, 403)
        self.assertEqual(self.client.post(f"/purchases/{invoice.pk}/edit-posted/?lang=ar", self.form_data(self.other)).status_code, 403)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")

    def test_an_invoice_with_a_return_is_not_corrected(self):
        from .services import create_purchase_return

        invoice = self.new_invoice(then="post")
        line = invoice.lines.get()
        create_purchase_return(return_number="PR-PED-1", return_date=timezone.localdate(), source_invoice_id=invoice.pk,
                               lines=[{"source_line": line, "quantity": 1}], reason="damaged", user=self.owner)
        response = self.client.get(f"/purchases/{invoice.pk}/edit-posted/?lang=ar")
        self.assertRedirects(response, f"/purchases/{invoice.pk}/?lang=ar", fetch_redirect_response=False)
        before = self.moves()
        self.client.post(f"/purchases/{invoice.pk}/edit-posted/?lang=ar", self.form_data(self.other))
        invoice.refresh_from_db()
        self.assertEqual((invoice.status, self.moves()), ("posted", before))

    def test_a_draft_is_not_sent_to_the_posted_edit(self):
        draft = self.new_invoice()
        response = self.client.get(f"/purchases/{draft.pk}/edit-posted/?lang=ar")
        self.assertRedirects(response, f"/purchases/{draft.pk}/?lang=ar", fetch_redirect_response=False)

    def test_a_failed_cancel_leaves_the_old_invoice_posted(self):
        # The cancel step refusing (a closed month, ...): the error shows on the form and nothing moves.
        invoice = self.new_invoice(quantity="4", paid="40", then="post")
        before = (self.moves(), self.stock(self.item), self.cash(), self.supplier_due())
        with patch("purchases.services.cancel_posted_purchase_invoice", side_effect=ValidationError("الشهر ده مقفول.")):
            response = self.client.post(f"/purchases/{invoice.pk}/edit-posted/?lang=ar", self.form_data(self.item, "2", "30"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "الشهر ده مقفول.")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")
        self.assertEqual((self.moves(), self.stock(self.item), self.cash(), self.supplier_due()), before)

    def test_where_cancelling_waits_for_approval_only_an_approver_corrects(self):
        from approvals.services import set_held_actions

        invoice = self.new_invoice(then="post")
        set_held_actions(["purchases.cancel_invoice"], self.owner)
        with patch("approvals.services.can_approve", return_value=False):
            self.assertNotContains(self.client.get(f"/purchases/{invoice.pk}/?lang=ar"), "data-edit-posted")
            response = self.client.post(f"/purchases/{invoice.pk}/edit-posted/?lang=ar", self.form_data(self.other))
        self.assertRedirects(response, f"/purchases/{invoice.pk}/?lang=ar", fetch_redirect_response=False)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")

    def test_the_corrected_invoice_says_which_one_it_replaces(self):
        invoice = self.new_invoice(then="post")
        form = self.client.get(f"/purchases/{invoice.pk}/edit-posted/?lang=ar")
        self.assertIn(f"بدل الفاتورة {invoice.invoice_number}", form.context["form"].initial["notes"])


class PurchaseOrderReceiptEditTests(TestCase):
    """An invoice that received goods on a purchase order is not corrected here: the order would lose the receipt."""

    def setUp(self):
        from orders.tests_purchase import PurchaseOrderSetup

        PurchaseOrderSetup.setUp(self)
        for name in ("order", "receive"):
            setattr(self, name, getattr(PurchaseOrderSetup, name).__get__(self))
        self.client.force_login(self.owner)

    def test_a_received_order_invoice_is_refused_and_the_order_keeps_its_receipt(self):
        from orders.models import OrderReceiptLine

        order = self.order()
        invoice = self.receive(order, {self.sugar.pk: "60"})
        receipts = list(OrderReceiptLine.objects.values_list("pk", "quantity"))
        self.assertNotContains(self.client.get(f"/purchases/{invoice.pk}/?lang=ar"), "data-edit-posted")
        response = self.client.post(f"/purchases/{invoice.pk}/edit-posted/?lang=ar", {"lang": "ar"})
        self.assertRedirects(response, f"/purchases/{invoice.pk}/?lang=ar", fetch_redirect_response=False)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")
        self.assertEqual(list(OrderReceiptLine.objects.values_list("pk", "quantity")), receipts)
        draft = self.receive(order, {self.tea.pk: "10"}, post=False)
        self.assertNotContains(self.client.get(f"/purchases/{draft.pk}/?lang=ar"), "data-edit-draft")
        self.assertRedirects(self.client.get(f"/purchases/{draft.pk}/edit/?lang=ar"), f"/purchases/{draft.pk}/?lang=ar", fetch_redirect_response=False)
