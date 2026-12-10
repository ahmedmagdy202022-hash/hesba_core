"""Ahmed, 10 Dec 2026: a sales draft can be edited or deleted (a client asked how to fix a draft's lines).

A draft moves nothing (no stock, cashbox or ledger row), so editing it takes the old draft out and saves the corrected one
under the same number, in one transaction; deleting removes it. Both are refused once the invoice is posted or cancelled,
or while something else leans on the draft (a restaurant order, an approval waiting, ...).
"""

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from cashboxes.models import CashboxMovement
from hesba_testing.factories import make_customer, make_item, make_location, make_seeded_role, make_user, make_user_profile
from inventory.models import StockMovement
from inventory.services import adjust_stock
from inventory.models import StockAdjustmentDirection
from permissions.models import RoleCode

from .models import CustomerLedgerEntry, SalesInvoice, SalesLine


class DraftEditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from reports.tests_dashboard import prepared_client

        prepared_client()
        cls.owner = make_user(username="draft_owner")
        make_user_profile(user=cls.owner, role=make_seeded_role(RoleCode.OWNER))
        cls.customer = make_customer(customer_code="C-DRF")
        cls.location = make_location(location_code="L-DRF", is_selling_location=True, is_receiving_location=True)
        cls.item = make_item(item_code="IT-DRF", default_sale_price="50")
        cls.other = make_item(item_code="IT-DRF2", default_sale_price="40")
        for item in (cls.item, cls.other):
            adjust_stock(f"OPEN-{item.item_code}", timezone.localdate(), item, cls.location, StockAdjustmentDirection.IN, Decimal("10"), "opening",
                         cls.owner, unit_cost=Decimal("20"))

    def setUp(self):
        self.client.force_login(self.owner)

    def form_data(self, item=None, quantity="2", price="50", number="", then=None):
        data = {"lang": "ar", "invoice_number": number, "invoice_date": timezone.localdate().isoformat(), "customer": self.customer.pk,
                "selling_location": self.location.pk, "discount_amount": "0", "tax_amount": "0", "paid_now": "0",
                "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0", "lines-0-item": (item or self.item).pk, "lines-0-quantity": quantity,
                "lines-0-unit_sale_price": price}
        if then:
            data["then"] = then
        return data

    def new_draft(self):
        self.client.post(reverse("sales:create") + "?lang=ar", self.form_data())
        return SalesInvoice.objects.latest("pk")

    def moves(self):
        return (StockMovement.objects.count(), CashboxMovement.objects.count(), CustomerLedgerEntry.objects.count())

    def test_a_draft_offers_edit_and_delete(self):
        draft = self.new_draft()
        page = self.client.get(f"/sales/{draft.pk}/?lang=ar")
        self.assertContains(page, "data-edit-draft")
        self.assertContains(page, "data-delete-draft")
        self.assertContains(page, "تعديل المسودة")
        form = self.client.get(f"/sales/{draft.pk}/edit/?lang=ar")
        self.assertEqual(form.status_code, 200)
        self.assertEqual(form.context["form"].initial["invoice_number"], draft.invoice_number)
        self.assertEqual([(row["item"], row["quantity"]) for row in form.context["line_formset"].initial], [(self.item, Decimal("2.000"))])
        self.assertContains(form, "تعديل المسودة")

    def test_editing_keeps_the_number_recomputes_and_moves_nothing(self):
        draft = self.new_draft()
        before = self.moves()
        response = self.client.post(f"/sales/{draft.pk}/edit/?lang=ar", self.form_data(self.other, "3", "40", number=draft.invoice_number))
        edited = SalesInvoice.objects.get(invoice_number=draft.invoice_number)
        self.assertRedirects(response, f"/sales/{edited.pk}/?lang=ar", fetch_redirect_response=False)
        self.assertFalse(SalesInvoice.objects.filter(pk=draft.pk).exists())
        self.assertEqual(edited.status, "draft")
        self.assertEqual(edited.total_amount, Decimal("120.00"))
        self.assertEqual(list(edited.lines.values_list("item_id", "quantity")), [(self.other.pk, Decimal("3.000"))])
        self.assertFalse(SalesLine.objects.filter(invoice_id=draft.pk).exists())
        self.assertEqual(self.moves(), before)  # still a draft: no stock, cash or customer-ledger row
        log = AuditLog.objects.get(action="edit_sales_draft")
        self.assertEqual((log.object_id, log.before_data["id"], log.after_data["id"]), (str(edited.pk), draft.pk, edited.pk))
        self.assertEqual(log.actor, self.owner)

    def test_a_failed_edit_leaves_the_draft_as_it_was(self):
        draft = self.new_draft()
        response = self.client.post(f"/sales/{draft.pk}/edit/?lang=ar", dict(self.form_data(number=draft.invoice_number), paid_now="5000"))
        self.assertEqual(response.status_code, 200)  # the form again, with the message
        kept = SalesInvoice.objects.get(pk=draft.pk)
        self.assertEqual((kept.status, kept.total_amount, kept.lines.count()), ("draft", Decimal("100.00"), 1))
        self.assertFalse(AuditLog.objects.filter(action="edit_sales_draft").exists())

    def test_another_invoices_number_is_still_refused(self):
        first, second = self.new_draft(), self.new_draft()
        response = self.client.post(f"/sales/{second.pk}/edit/?lang=ar", self.form_data(number=first.invoice_number))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors.get("invoice_number"))
        self.assertTrue(SalesInvoice.objects.filter(pk=second.pk).exists())

    def test_deleting_a_draft(self):
        draft = self.new_draft()
        before = self.moves()
        response = self.client.post(f"/sales/{draft.pk}/delete/", {"lang": "ar"})
        self.assertRedirects(response, "/sales/?lang=ar", fetch_redirect_response=False)
        self.assertFalse(SalesInvoice.objects.filter(pk=draft.pk).exists())
        self.assertFalse(SalesLine.objects.filter(invoice_id=draft.pk).exists())
        self.assertEqual(self.moves(), before)
        log = AuditLog.objects.get(action="delete_sales_draft")
        self.assertEqual((log.object_id, log.before_data["invoice_number"]), (str(draft.pk), draft.invoice_number))

    def test_delete_needs_a_post(self):
        draft = self.new_draft()
        self.client.get(f"/sales/{draft.pk}/delete/")
        self.assertTrue(SalesInvoice.objects.filter(pk=draft.pk).exists())

    def test_a_posted_invoice_is_neither_edited_nor_deleted(self):
        from hesba_testing.factories import open_test_shift

        from .services import post_sales_invoice

        open_test_shift(self.owner)
        draft = self.new_draft()
        post_sales_invoice(draft.pk, self.owner)
        page = self.client.get(f"/sales/{draft.pk}/?lang=ar")
        self.assertNotContains(page, "data-edit-draft")
        self.assertNotContains(page, "data-delete-draft")
        self.assertRedirects(self.client.get(f"/sales/{draft.pk}/edit/?lang=ar"), f"/sales/{draft.pk}/?lang=ar", fetch_redirect_response=False)
        self.client.post(f"/sales/{draft.pk}/edit/?lang=ar", self.form_data(self.other, "1", "1", number=draft.invoice_number))
        self.client.post(f"/sales/{draft.pk}/delete/", {"lang": "ar"})
        kept = SalesInvoice.objects.get(pk=draft.pk)
        self.assertEqual((kept.status, kept.total_amount), ("posted", Decimal("100.00")))

    def test_a_draft_a_restaurant_order_leans_on_is_kept(self):
        from entities.models import Entity
        from restaurant.models import Order

        draft = self.new_draft()
        Order.objects.create(number="R-DRF-1", invoice=draft, opened_by=self.owner, entity=Entity.objects.first())
        self.assertNotContains(self.client.get(f"/sales/{draft.pk}/?lang=ar"), "data-delete-draft")
        self.client.post(f"/sales/{draft.pk}/delete/", {"lang": "ar"})
        self.client.post(f"/sales/{draft.pk}/edit/?lang=ar", self.form_data(self.other, number=draft.invoice_number))
        self.assertEqual(SalesInvoice.objects.get(pk=draft.pk).lines.get().item, self.item)

    def test_a_draft_waiting_for_an_approval_is_kept(self):
        from approvals.models import ApprovalRequest

        draft = self.new_draft()
        ApprovalRequest.objects.create(action="sales.cancel_invoice", object_id=draft.pk, requested_by=self.owner)
        self.client.post(f"/sales/{draft.pk}/delete/", {"lang": "ar"})
        self.assertTrue(SalesInvoice.objects.filter(pk=draft.pk).exists())

    def test_editing_and_deleting_need_the_sales_permission(self):
        draft = self.new_draft()
        viewer = make_user(username="draft_viewer")
        make_user_profile(user=viewer, role=make_seeded_role(RoleCode.STOCK_KEEPER))  # sees stock, does not sell
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(f"/sales/{draft.pk}/edit/").status_code, 403)
        self.assertEqual(self.client.post(f"/sales/{draft.pk}/delete/", {"lang": "ar"}).status_code, 403)
        self.assertTrue(SalesInvoice.objects.filter(pk=draft.pk).exists())

    def test_edit_then_post_posts_the_corrected_invoice(self):
        from hesba_testing.factories import open_test_shift

        open_test_shift(self.owner)
        draft = self.new_draft()
        self.client.post(f"/sales/{draft.pk}/edit/?lang=ar", self.form_data(self.other, "3", "40", number=draft.invoice_number, then="post"))
        edited = SalesInvoice.objects.get(invoice_number=draft.invoice_number)
        self.assertEqual(edited.status, "posted")
        self.assertEqual(StockMovement.objects.filter(item=self.other).exclude(movement_type="adjustment_in").count(), 1)

    def test_a_second_press_finds_the_draft_gone_and_gets_a_message(self):
        from django.core.exceptions import ValidationError

        from .drafts import delete_sales_draft

        draft = self.new_draft()
        delete_sales_draft(draft.pk, self.owner)
        with self.assertRaises(ValidationError):
            delete_sales_draft(draft.pk, self.owner)
        response = self.client.post(f"/sales/{draft.pk}/delete/", {"lang": "ar"})
        self.assertEqual(response.status_code, 404)  # the view's own lookup: nothing to act on
