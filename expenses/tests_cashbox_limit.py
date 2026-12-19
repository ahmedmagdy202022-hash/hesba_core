"""HG-153/154: a user linked to a cashbox (on the cashbox's own form) works with that cashbox only and keeps their role and screens as they are."""

from decimal import Decimal as D

from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from cashboxes.access import allowed_cashbox_ids, set_users
from cashboxes.models import CashboxDirection, CashboxMovement, CashboxOperationType
from cashboxes.services import create_cashbox_operation
from hesba_testing.factories import make_cashbox, make_item, make_location, make_supplier
from purchases.models import PurchaseInvoice
from purchases.services import create_purchase_draft, post_purchase_invoice, record_supplier_payment

from . import custody
from .models import ExpenseCustody
from .tests_custody import CustodySetup

TODAY = timezone.localdate()
CODES = ["cashboxes.view_expenses", "cashboxes.record_expenses", "cashboxes.move_cash", "purchases.view_purchase_invoices",
         "purchases.create_purchase_invoice", "cashboxes.view_cashboxes"]


class CashboxLimitTests(CustodySetup):
    def setUp(self):
        super().setUp()
        from permissions.role_services import create_role

        role = create_role(name_ar="محاسب", codes=CODES, actor=self.owner)
        self.custodian.hesba_profile.role = role
        self.custodian.hesba_profile.save()
        # setUp gave the original, fenced custody; replace it with a link to the cashbox (HG-154)
        self.client.force_login(self.owner)
        custody.take_back(ExpenseCustody.objects.get().pk, self.owner)
        set_users(self.custody_box, [self.custodian], self.owner)
        self.assertFalse(ExpenseCustody.objects.exists())
        self.assertEqual(allowed_cashbox_ids(self.custodian, fresh=True), frozenset([self.custody_box.pk]))
        self.supplier = make_supplier(supplier_code="S-LIM", name="مورد الحدود")
        self.store = make_location(location_code="LIM", is_default=True)
        self.item = make_item(item_code="LIM-1", item_name="صنف", is_stock_tracked=True)
        self.client.force_login(self.custodian)

    def draft(self, user, cashbox, paid="100", number="PI-LIM"):
        return create_purchase_draft({"invoice_number": number, "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store,
                                      "cashbox": cashbox, "paid_now": D(paid)},
                                     [{"item": self.item, "quantity": D("1"), "unit_purchase_price": D("100")}], user)

    def purchase_form(self, cashbox):
        return {"invoice_number": "", "invoice_date": TODAY.isoformat(), "supplier": str(self.supplier.pk), "receiving_location": str(self.store.pk),
                "cashbox": str(cashbox.pk), "discount_amount": "0", "paid_now": "100", "tax_amount": "0", "notes": "", "lang": "ar",
                "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0", "lines-MAX_NUM_FORMS": "1000",
                "lines-0-item": str(self.item.pk), "lines-0-quantity": "1", "lines-0-unit_purchase_price": "100", "lines-0-line_discount_amount": "0"}

    # -- what the user keeps ----------------------------------------------------------------------------------------------

    def test_the_user_is_not_fenced_to_the_expenses_register(self):
        self.assertEqual(self.client.get("/purchases/").status_code, 200)
        self.assertEqual(self.client.get("/cashboxes/").status_code, 200)

    def test_every_cashbox_list_and_picker_offers_only_their_cashbox(self):
        form = self.client.get(reverse("purchases:create"))
        self.assertContains(form, "عهدة الموقع")
        self.assertNotContains(form, "الخزنة الكبيرة")
        listing = self.client.get("/cashboxes/")
        self.assertContains(listing, "عهدة الموقع")
        self.assertNotContains(listing, "الخزنة الكبيرة")

    def test_a_purchase_paid_from_their_cashbox_posts_and_pays_from_it(self):
        response = self.client.post(reverse("purchases:create"), dict(self.purchase_form(self.custody_box), then="post"))
        self.assertEqual(response.status_code, 302)
        invoice = PurchaseInvoice.objects.get()
        self.assertEqual(invoice.status, "posted")
        self.assertEqual(CashboxMovement.objects.filter(purchase_invoice=invoice).get().cashbox, self.custody_box)

    # -- what is refused, with no movement -------------------------------------------------------------------------------

    def test_a_tampered_form_naming_another_cashbox_is_refused(self):
        before = CashboxMovement.objects.count()
        response = self.client.post(reverse("purchases:create"), dict(self.purchase_form(self.main_box), then="post"))
        self.assertEqual(response.status_code, 200)  # the form again, with its error
        self.assertFalse(PurchaseInvoice.objects.exists())
        self.assertEqual(CashboxMovement.objects.count(), before)

    def test_the_services_refuse_another_cashbox_for_every_flow_they_use(self):
        before = CashboxMovement.objects.count()
        draft = self.draft(self.custodian, self.main_box)  # a draft moves no money
        with self.assertRaises(PermissionDenied):
            post_purchase_invoice(draft.pk, self.custodian)
        with self.assertRaises(PermissionDenied):
            record_supplier_payment("SP-LIM", TODAY, self.supplier, self.main_box, D("50"), self.custodian)
        with self.assertRaises(PermissionDenied):  # nor a transfer out of their box
            create_cashbox_operation("TR-LIM", TODAY, CashboxOperationType.TRANSFER, D("10"), "نقل", self.custodian,
                                     source_cashbox=self.custody_box, destination_cashbox=self.main_box)
        self.assertEqual(CashboxMovement.objects.count(), before)
        self.assertEqual(PurchaseInvoice.objects.get().status, "draft")

    def test_a_draft_made_by_the_owner_cannot_be_posted_by_them_into_another_cashbox(self):
        draft = self.draft(self.owner, self.main_box, number="PI-OWN")
        with self.assertRaises(PermissionDenied):
            post_purchase_invoice(draft.pk, self.custodian)
        self.assertEqual(PurchaseInvoice.objects.get().status, "draft")

    def test_their_own_cashbox_works_in_the_services(self):
        record_supplier_payment("SP-OK", TODAY, self.supplier, self.custody_box, D("50"), self.custodian)
        self.assertEqual(CashboxMovement.objects.filter(cashbox=self.custody_box, direction=CashboxDirection.OUT).count(), 1)

    # -- history screens and the register (Codex on #536) --------------------------------------------------------------

    def give_history_role(self):
        from permissions.role_services import create_role

        role = create_role(name_ar="محاسب خزن", codes=CODES + ["cashboxes.view_finance"], actor=self.owner)
        self.custodian.hesba_profile.role = role
        self.custodian.hesba_profile.save()

    def test_the_movement_and_operation_history_shows_their_cashbox_only(self):
        self.give_history_role()
        record_supplier_payment("SP-MINE", TODAY, self.supplier, self.custody_box, D("50"), self.custodian)
        record_supplier_payment("SP-THEIRS", TODAY, self.supplier, self.main_box, D("70"), self.owner)
        other = make_cashbox(cashbox_code="CB-OTH", name_ar="خزنة تانية")
        create_cashbox_operation("TR-THEIRS", TODAY, CashboxOperationType.TRANSFER, D("10"), "نقل", self.owner,
                                 source_cashbox=self.main_box, destination_cashbox=other)
        create_cashbox_operation("TR-MINE", TODAY, CashboxOperationType.TRANSFER, D("10"), "نقل", self.owner,
                                 source_cashbox=self.main_box, destination_cashbox=self.custody_box)
        movements = self.client.get(reverse("cashboxes:movements"))
        self.assertEqual({m.cashbox_id for m in movements.context["page"].object_list}, {self.custody_box.pk})
        asked = self.client.get(reverse("cashboxes:movements"), {"cashbox": self.main_box.pk})  # asking for another box finds nothing
        self.assertEqual(len(asked.context["page"].object_list), 0)
        operations = self.client.get(reverse("cashboxes:operations"))
        refs = {o.reference_number for o in operations.context["page"].object_list}
        self.assertIn("TR-MINE", refs)
        self.assertNotIn("TR-THEIRS", refs)
        self.client.force_login(self.owner)  # the owner still sees all of it
        self.assertGreater(len(self.client.get(reverse("cashboxes:movements")).context["page"].object_list), 1)
        self.assertEqual(len({o.reference_number for o in self.client.get(reverse("cashboxes:operations")).context["page"].object_list} & {"TR-MINE", "TR-THEIRS"}), 2)

    def test_the_register_offers_cancelling_to_a_one_cashbox_user_only(self):
        page = self.client.get("/expenses/")
        self.assertTrue(page.context["can_cancel"])  # their role records expenses, and a cashbox link keeps that role's cancel
        set_users(self.custody_box, [], self.owner)
        custody.give(self.custodian, self.custody_box, self.owner)  # the original, fenced custody
        self.assertFalse(self.client.get("/expenses/").context["can_cancel"])

    # -- who is not limited ----------------------------------------------------------------------------------------------

    def test_the_owner_is_unaffected(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse("purchases:create"))
        self.assertContains(page, "عهدة الموقع")
        self.assertContains(page, "الخزنة الكبيرة")
        record_supplier_payment("SP-OWN", TODAY, self.supplier, self.main_box, D("50"), self.owner)
        self.assertTrue(CashboxMovement.objects.filter(cashbox=self.main_box, direction=CashboxDirection.OUT).exists())

    def test_unlinking_the_user_restores_normal_access(self):
        set_users(self.custody_box, [], self.owner)
        record_supplier_payment("SP-FREE", TODAY, self.supplier, self.main_box, D("50"), self.custodian)
        page = self.client.get(reverse("purchases:create"))
        self.assertContains(page, "الخزنة الكبيرة")
        self.assertEqual(self.client.get("/purchases/").status_code, 200)

    def test_the_limit_does_not_leak_into_the_next_request(self):
        from entities.current import cashbox_limit

        self.client.get("/purchases/")
        self.assertIsNone(cashbox_limit())

    def test_the_default_custody_is_still_the_fenced_one(self):
        set_users(self.custody_box, [], self.owner)
        fenced = custody.give(self.custodian, self.custody_box, self.owner)
        self.assertEqual(fenced.mode, "fenced")
        self.assertEqual(self.client.get("/purchases/").status_code, 302)  # sent back to the register

    def test_what_the_user_meets_when_a_document_sits_on_another_cashbox(self):
        """Observed, not hidden: the guard fails closed with a plain 403 (PermissionDenied); nothing is posted or cancelled."""

        draft = self.draft(self.owner, self.main_box, number="PI-OTHER")
        response = self.client.post(reverse("purchases:post", args=[draft.pk]))
        self.assertEqual(response.status_code, 403)
        draft.refresh_from_db()
        self.assertEqual(draft.status, "draft")
        posted = self.draft(self.owner, self.main_box, number="PI-OTHER-2")
        post_purchase_invoice(posted.pk, self.owner)
        before = CashboxMovement.objects.count()
        response = self.client.post(reverse("purchases:cancel", args=[posted.pk]), {"reason": "غلط"})
        self.assertEqual(response.status_code, 403)
        posted.refresh_from_db()
        self.assertEqual(posted.status, "posted")
        self.assertEqual(CashboxMovement.objects.count(), before)
