"""HG-152: a stock purchase invoice that goes straight to a project's site (projects.delivery)."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse

from hesba_testing.factories import make_item, make_supplier
from inventory.models import StockMovement
from inventory.services import get_item_location_stock_quantity
from permissions.models import RoleCode
from permissions.services import user_has_permission
from projects import costs, returns, services
from projects.delivery import on_site_refusal
from projects.models import ProjectDelivery, ProjectIssue, ProjectPurchase, ProjectStatus
from projects.tests_contract import TODAY, ContractSetup, gl, ledger_ok, person
from purchases.models import PurchaseInvoice
from purchases.services import cancel_posted_purchase_invoice, create_purchase_return, post_purchase_invoice


class DirectToSiteTests(ContractSetup):
    def setUp(self):
        super().setUp()
        self.supplier = make_supplier(supplier_code="S-DTS", name="مصنع الأسمنت")
        self.cement = make_item(item_code="CEM", item_name="أسمنت", is_stock_tracked=True)
        self.steel = make_item(item_code="STL", item_name="حديد", is_stock_tracked=True)
        self.service = make_item(item_code="RENT", item_name="إيجار ونش", is_stock_tracked=False)
        self.client.force_login(self.owner)
        self.url = reverse("purchases:create")

    def data(self, *rows, **extra):
        data = {"invoice_number": "", "invoice_date": TODAY.isoformat(), "supplier": str(self.supplier.pk), "receiving_location": str(self.store.pk),
                "discount_amount": "0", "paid_now": "0", "tax_amount": "0", "notes": "", "lang": "ar",
                "lines-TOTAL_FORMS": str(len(rows)), "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0", "lines-MAX_NUM_FORMS": "1000"}
        for n, (item, quantity, price) in enumerate(rows):
            data.update({f"lines-{n}-item": str(item.pk), f"lines-{n}-quantity": str(quantity), f"lines-{n}-unit_purchase_price": str(price),
                         f"lines-{n}-line_discount_amount": "0"})
        data.update(extra)
        return data

    def direct(self, *rows, **extra):
        return self.data(*rows, project=str(self.project.pk), direct_to_site="on", **extra)

    def on_hand(self, item):
        return get_item_location_stock_quantity(item, self.store)

    def materials(self):
        return services.summary(self.project)["materials"]

    def post_direct(self, *rows):
        response = self.client.post(self.url, self.direct(*rows, then="post"))
        self.assertEqual(response.status_code, 302)
        return PurchaseInvoice.objects.latest("pk")

    # -- the happy path -------------------------------------------------------------------------------------------------

    def test_the_draft_keeps_the_choice_and_nothing_moves_until_it_posts(self):
        self.assertEqual(self.client.post(self.url, self.direct((self.cement, 10, "80"))).status_code, 302)
        invoice = PurchaseInvoice.objects.get()
        delivery = ProjectDelivery.objects.get()
        self.assertEqual((invoice.status, delivery.project, delivery.delivered_at, delivery.voucher), ("draft", self.project, None, ""))
        self.assertFalse(ProjectPurchase.objects.exists())
        self.assertEqual((self.materials(), StockMovement.objects.count()), (D("0.00"), 0))

    def test_posting_receives_the_stock_and_issues_it_to_the_project_in_one_step(self):
        invoice = self.post_direct((self.cement, 10, "80"), (self.steel, 2, "30000"))
        self.assertEqual(invoice.status, "posted")
        delivery = ProjectDelivery.objects.get()
        self.assertEqual((delivery.voucher, delivery.delivered_at is not None), ("PI-P-0001-001", True))
        self.assertEqual((self.on_hand(self.cement), self.on_hand(self.steel)), (D("0.000"), D("0.000")))  # in, then out to the site
        self.assertEqual(ProjectIssue.objects.filter(project=self.project).count(), 2)
        self.assertEqual(self.materials(), D("60800.00"))  # the invoice's 800 + 60,000 at the average, which here is the invoice price
        self.assertEqual(gl("project_cost"), D("60800.00"))
        self.assertEqual(costs.purchases_cost(self.project), D("0.00"))  # the invoice itself is not a project purchase: nothing twice
        ledger_ok(self)

    def test_the_project_is_charged_at_the_store_average_not_the_invoice_price(self):
        from inventory.models import StockMovementType

        StockMovement.objects.create(movement_date=TODAY, movement_type=StockMovementType.PURCHASE_IN, item=self.cement, location=self.store,
                                     quantity=D("10"), unit_cost=D("60.00"), notes="opening")
        self.post_direct((self.cement, 10, "100"))
        self.assertEqual(self.on_hand(self.cement), D("10.000"))  # the 10 already there stay; the 10 bought went to the site
        self.assertEqual(self.materials(), D("800.00"))  # 10 × average 80.00 (10 at 60 and 10 at 100), not 10 × 100.00
        ledger_ok(self)

    def test_a_backdated_invoice_charges_the_month_of_the_invoice(self):
        from datetime import timedelta

        day = TODAY - timedelta(days=3)
        response = self.client.post(self.url, self.direct((self.cement, 5, "80"), invoice_date=day.isoformat(), then="post"))
        self.assertEqual(response.status_code, 302)
        operation = ProjectIssue.objects.get().operation
        self.assertEqual(operation.operation_date, day)

    # -- refusals before anything is made --------------------------------------------------------------------------------

    def assert_refused(self, text, data):
        response = self.client.post(self.url, data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, text)
        self.assertFalse(PurchaseInvoice.objects.exists() or ProjectDelivery.objects.exists())

    def test_a_mixed_invoice_is_refused_with_two_invoices_advised(self):
        self.assert_refused("اعمل فاتورتين", self.direct((self.cement, 10, "80"), (self.service, 1, "3000")))

    def test_services_only_and_no_project_are_refused(self):
        self.assert_refused("للخامات المخزنية بس", self.direct((self.service, 1, "3000")))
        data = self.direct((self.cement, 10, "80"))
        del data["project"]
        self.assert_refused("اختار المشروع الأول", data)

    def test_without_the_box_a_stock_invoice_on_a_project_is_still_refused(self):
        self.assert_refused("الخامات بتدخل المشروع من صرف خامات للموقع", self.data((self.cement, 10, "80"), project=str(self.project.pk),
                                                                          project_heading="materials"))

    def test_batch_serial_and_unauthorised_requests_are_refused_by_the_rule_itself(self):
        from projects.delivery import check_request

        row = {"item": self.cement, "quantity": D("1")}
        check_request(self.project, [row], self.owner)  # a plain stock line by the owner passes
        for tracked in ({"batch_no": "B1"}, {"expiry_date": TODAY}, {"serial_list": ["S1"]}):
            with self.subTest(tracked=tracked), self.assertRaisesMessage(ValidationError, "سيريال أو دفعة"):
                check_request(self.project, [dict(row, **tracked)], self.owner)
        cashier = person(RoleCode.CASHIER, "dts_cashier")
        self.assertFalse(user_has_permission(cashier, "projects.issue_to_site") or user_has_permission(cashier, "inventory.adjust_stock"))
        with self.assertRaisesMessage(ValidationError, "صلاحية صرف خامات للموقع"):
            check_request(self.project, [row], cashier)
        engineer = person(RoleCode.SITE_ENGINEER, "dts_engineer")
        check_request(self.project, [row], engineer)  # the site engineer's own stand-in is enough

    def test_a_closed_project_leaves_the_invoice_a_draft(self):
        self.client.post(self.url, self.direct((self.cement, 10, "80")))
        invoice = PurchaseInvoice.objects.get()
        self.project.status = ProjectStatus.DONE
        self.project.save(update_fields=["status"])
        response = self.client.post(reverse("purchases:post", args=[invoice.pk]))
        self.assertEqual(response.status_code, 302)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "draft")
        self.assertEqual((StockMovement.objects.count(), ProjectIssue.objects.count()), (0, 0))

    # -- reversal ---------------------------------------------------------------------------------------------------------

    def test_the_bare_cancellation_is_refused_while_the_materials_are_on_site(self):
        invoice = self.post_direct((self.cement, 10, "80"))
        self.assertIn("ارتجاع خامات من الموقع", on_site_refusal(invoice, "ar"))
        with self.assertRaisesMessage(ValidationError, "still on the site"):
            cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")
        line = invoice.lines.get()
        # a purchase return is not guarded: with nothing in the store it meets the engine's own stock refusal
        with self.assertRaisesMessage(ValidationError, "Not enough stock to return item"):
            create_purchase_return("PR-1", TODAY, invoice.pk, [{"source_line": line, "quantity": D("1")}], "x", self.owner)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")

    def test_cancelling_a_delivered_invoice_gives_the_site_issue_back_in_the_same_step(self):
        invoice = self.post_direct((self.cement, 10, "80"), (self.steel, 2, "30000"))
        response = self.client.post(reverse("purchases:cancel", args=[invoice.pk]), {"reason": "غلط"})
        self.assertEqual(response.status_code, 302)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "cancelled")
        self.assertEqual((self.on_hand(self.cement), self.on_hand(self.steel), self.materials()), (D("0.000"), D("0.000"), D("0.00")))
        self.assertEqual(gl("project_cost"), D("0.00"))
        self.assertIsNone(on_site_refusal(invoice, "ar"))
        ledger_ok(self)

    def test_correcting_a_delivered_invoice_replaces_the_delivery(self):
        from purchases import drafts

        invoice = self.post_direct((self.cement, 10, "80"))
        drafts.cancel_for_edit(invoice.pk, self.owner, 20)
        self.assertEqual((self.on_hand(self.cement), self.materials()), (D("0.000"), D("0.00")))
        again = self.post_direct((self.cement, 12, "80"))
        self.assertEqual((self.on_hand(self.cement), self.materials()), (D("0.000"), D("960.00")))
        self.assertNotEqual(again.pk, invoice.pk)
        ledger_ok(self)

    def test_cancelling_is_refused_once_some_came_back_and_when_the_canceller_may_not_reverse_stock(self):
        from projects.delivery import cancel_with_delivery

        invoice = self.post_direct((self.cement, 10, "80"))
        clerk = person(RoleCode.SITE_ENGINEER, "dts_cancel_eng")
        self.assertFalse(user_has_permission(clerk, "inventory.adjust_stock"))
        with self.assertRaisesMessage(ValidationError, "صلاحية عكس عمليات المخزن"):
            cancel_with_delivery(invoice.pk, clerk, "x")
        returns.return_materials(self.project, self.owner, location=self.store, lines=[{"item": self.cement, "quantity": "4"}])
        with self.assertRaises(ValidationError):  # a return was made from the site after the issue: it is reversed first, never skipped
            cancel_with_delivery(invoice.pk, self.owner, "x")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")
        self.assertEqual(self.materials(), D("480.00"))  # 6 still on the site

    def test_once_the_materials_are_back_the_invoice_can_be_cancelled_and_nothing_goes_negative(self):
        invoice = self.post_direct((self.cement, 10, "80"))
        returns.return_materials(self.project, self.owner, location=self.store, lines=[{"item": self.cement, "quantity": "10"}])
        self.assertIsNone(on_site_refusal(invoice, "ar"))
        self.assertEqual((self.materials(), self.on_hand(self.cement)), (D("0.00"), D("10.000")))
        cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")
        self.assertEqual((self.on_hand(self.cement), self.materials()), (D("0.000"), D("0.00")))
        ledger_ok(self)

    def test_materials_returned_to_another_warehouse_are_not_cancelled_into_a_negative_store(self):
        """Codex: delivered to the site, returned to a store other than the invoice's, then the invoice cancelled. The cancellation
        takes the units out of the invoice's own store, which the issue emptied: it would leave that store negative and the other
        store holding a cancelled invoice's stock. Refused with the way out; after a transfer back, the cancel is clean."""
        from hesba_testing.factories import make_location
        from inventory.models import StockMovementType
        from projects.delivery import cancel_with_delivery

        other = make_location(location_code="OTHER-WH")
        invoice = self.post_direct((self.cement, 10, "80"))
        returns.return_materials(self.project, self.owner, location=other, lines=[{"item": self.cement, "quantity": "10"}])
        before = StockMovement.objects.count()
        for cancel in (cancel_with_delivery, cancel_posted_purchase_invoice):
            with self.assertRaisesMessage(ValidationError, "came back to a store other than the invoice's"):
                cancel(invoice.pk, self.owner, "x")
        invoice.refresh_from_db()
        self.assertEqual((invoice.status, StockMovement.objects.count()), ("posted", before))
        self.assertIn("مخزن غير مخزن الفاتورة", on_site_refusal(invoice, "ar"))
        # the way out: move the quantity back to the invoice's store, then the cancel leaves every store at zero
        StockMovement.objects.create(movement_date=TODAY, movement_type=StockMovementType.TRANSFER_OUT, item=self.cement, location=other,
                                     quantity=D("10"), unit_cost=D("80"), created_by=self.owner)
        StockMovement.objects.create(movement_date=TODAY, movement_type=StockMovementType.TRANSFER_IN, item=self.cement, location=self.store,
                                     quantity=D("10"), unit_cost=D("80"), created_by=self.owner)
        cancel_with_delivery(invoice.pk, self.owner, "x")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "cancelled")
        self.assertEqual((self.on_hand(self.cement), get_item_location_stock_quantity(self.cement, other)), (D("0.000"), D("0.000")))
        ledger_ok(self)

    def test_a_fully_returned_delivery_cancels_through_the_wrapper_without_reversing_the_issue_again(self):
        invoice = self.post_direct((self.cement, 10, "80"))
        returns.return_materials(self.project, self.owner, location=self.store, lines=[{"item": self.cement, "quantity": "10"}])
        from projects.delivery import cancel_with_delivery

        cancel_with_delivery(invoice.pk, self.owner, "x")  # Codex on #535: the invoice screen, the correction and the approval use this
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "cancelled")
        self.assertEqual((self.on_hand(self.cement), self.materials()), (D("0.000"), D("0.00")))
        ledger_ok(self)

    def test_the_posting_service_delivers_a_marked_draft_without_the_screens(self):
        from projects.delivery import post_with_delivery

        self.client.post(self.url, self.direct((self.cement, 10, "80")))
        invoice = PurchaseInvoice.objects.get()
        self.assertEqual(ProjectIssue.objects.count(), 0)
        post_with_delivery(invoice.pk, self.owner)
        self.assertGreater(ProjectIssue.objects.count(), 0)
        self.assertEqual((self.on_hand(self.cement), self.materials()), (D("0.000"), D("800.00")))

    def test_a_partly_returned_delivery_still_holds_the_bare_cancellation(self):
        invoice = self.post_direct((self.cement, 10, "80"))
        returns.return_materials(self.project, self.owner, location=self.store, lines=[{"item": self.cement, "quantity": "4"}])
        with self.assertRaisesMessage(ValidationError, "still on the site"):
            cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")

    # -- what stays as it was ---------------------------------------------------------------------------------------------

    def test_an_invoice_with_no_delivery_posts_and_cancels_exactly_as_before(self):
        self.client.post(self.url, self.data((self.cement, 10, "80")))
        invoice = PurchaseInvoice.objects.get()
        post_purchase_invoice(invoice.pk, self.owner)
        self.assertEqual((self.on_hand(self.cement), self.materials(), ProjectIssue.objects.count()), (D("10.000"), D("0.00"), 0))
        cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")
        self.assertEqual(self.on_hand(self.cement), D("0.000"))

    def test_a_draft_with_the_choice_can_be_deleted(self):
        self.client.post(self.url, self.direct((self.cement, 10, "80")))
        invoice = PurchaseInvoice.objects.get()
        from purchases import drafts

        drafts.delete_purchase_draft(invoice.pk, self.owner)
        self.assertFalse(PurchaseInvoice.objects.exists() or ProjectDelivery.objects.exists())

    def test_what_came_back_from_the_site_can_go_back_to_the_supplier_on_a_running_project(self):
        invoice = self.post_direct((self.cement, 10, "80"))
        returns.return_materials(self.project, self.owner, location=self.store, lines=[{"item": self.cement, "quantity": "2"}])
        self.assertEqual(self.on_hand(self.cement), D("2.000"))
        create_purchase_return("PR-DMG", TODAY, invoice.pk, [{"source_line": invoice.lines.get(), "quantity": D("2")}], "تالف", self.owner)
        self.assertEqual(self.on_hand(self.cement), D("0.000"))
        self.assertEqual(self.materials(), D("640.00"))  # 8 still on the site × 80.00
        ledger_ok(self)

    def test_the_checkbox_is_on_the_form_in_both_languages_and_off_with_the_projects_module(self):
        self.assertContains(self.client.get(self.url), 'name="direct_to_site"')
        self.assertContains(self.client.get(self.url), "الخامات بتتسلّم للموقع مباشرة")
        self.assertContains(self.client.get(self.url, {"lang": "en"}), "Materials go straight to the site")
        from settings_core.models import FeatureFlag
        from settings_core.setup_services import module_flag_code

        FeatureFlag.objects.filter(code=module_flag_code("projects")).update(enabled=False)
        self.assertNotContains(self.client.get(self.url), 'name="direct_to_site"')

    def test_a_poster_without_the_site_permission_is_told_why_not_given_a_bare_403(self):
        from permissions.role_services import create_role

        self.client.post(self.url, self.direct((self.cement, 10, "80")))
        invoice = PurchaseInvoice.objects.get()
        role = create_role(name_ar="مشتريات", codes=["purchases.view_purchase_invoices", "purchases.create_purchase_invoice"], actor=self.owner)
        clerk = person(RoleCode.CASHIER, "dts_clerk")
        clerk.hesba_profile.role = role
        clerk.hesba_profile.save()
        self.assertFalse(user_has_permission(clerk, "projects.issue_to_site") or user_has_permission(clerk, "inventory.adjust_stock"))
        self.client.force_login(clerk)
        response = self.client.post(reverse("purchases:post", args=[invoice.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "صلاحية صرف خامات للموقع")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "draft")
        self.assertEqual((StockMovement.objects.count(), ProjectIssue.objects.count()), (0, 0))
