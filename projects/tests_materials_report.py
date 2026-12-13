"""The contracting client (11 Dec 2026): «تقرير خامات المشروع». Issues, returns and direct «خامات» purchases, item by
item and movement by movement, agreeing with the project's own materials cost; values only for the profit right."""

from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse

from hesba_testing.factories import make_item
from purchases.services import create_purchase_draft, create_purchase_return, post_purchase_invoice

from . import costs, materials_report, returns
from .models import CostHeading
from .tests_contract import TODAY, person
from .tests_returns import ReturnSetup
from permissions.models import RoleCode


class MaterialsReportTests(ReturnSetup):
    def setUp(self):
        super().setUp()
        self.buy("PI-CEM-1", "100", "80.00")
        self.issue("30")
        self.give_back("5")
        self.sand = make_item(item_code="SAND", item_name="رمل (متر)", is_stock_tracked=False)
        self.direct = create_purchase_draft({"invoice_number": "PI-SAND-1", "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store},
                                            [{"item": self.sand, "quantity": D("12"), "unit_purchase_price": D("150.00")}], self.owner)
        post_purchase_invoice(self.direct.pk, self.owner)
        costs.link_purchase(self.project, self.direct, self.owner, heading=CostHeading.MATERIALS)
        create_purchase_return("PR-SAND-1", TODAY, self.direct.pk, [{"source_line": self.direct.lines.get(), "quantity": D("2")}], "زيادة", self.owner)

    def test_by_item_and_movement_by_movement(self):
        rows = materials_report.movements(self.project)
        self.assertEqual(sorted(row["kind"] for row in rows), ["issue", "purchase", "purchase_return", "return"])
        lines = {line["item"].item_code: line for line in materials_report.by_item(rows)}
        cement, sand = lines["CEM"], lines["SAND"]
        self.assertEqual((cement["issued_qty"], cement["returned_qty"], cement["bought_qty"], cement["net_qty"]), (D("30"), D("5"), D("0"), D("25")))
        self.assertEqual((cement["issued_value"], cement["returned_value"], cement["net_value"]), (D("2400.00"), D("400.00"), D("2000.00")))
        self.assertEqual((sand["bought_qty"], sand["net_qty"], sand["bought_value"]), (D("10"), D("10"), D("1500.00")))
        # The issued part is exactly the project's materials cost.
        self.assertEqual(cement["net_value"], returns.materials_cost(self.project))
        self.assertEqual(materials_report.totals(materials_report.by_item(rows))["net_value"], D("3500.00"))

    def test_a_discounted_purchase_fully_returned_nets_to_zero_and_agrees_with_the_cost_card(self):
        """Codex on #518: the purchase and its return on one basis (the cost card's: before tax, after the discount)."""

        gravel = make_item(item_code="GRV", item_name="زلط", is_stock_tracked=False)
        bought = create_purchase_draft({"invoice_number": "PI-GRV-1", "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store,
                                        "discount_amount": D("10.00")},
                                       [{"item": gravel, "quantity": D("1"), "unit_purchase_price": D("100.00")}], self.owner)
        post_purchase_invoice(bought.pk, self.owner)
        costs.link_purchase(self.project, bought, self.owner, heading=CostHeading.MATERIALS)
        create_purchase_return("PR-GRV-1", TODAY, bought.pk, [{"source_line": bought.lines.get(), "quantity": D("1")}], "رجع كله", self.owner)
        rows = materials_report.movements(self.project)
        line = {line["item"].item_code: line for line in materials_report.by_item(rows)}["GRV"]
        self.assertEqual((line["net_qty"], line["net_value"]), (D("0"), D("0.00")))
        self.assertEqual(materials_report.totals(materials_report.by_item(rows))["net_value"], costs.actual_by_heading(self.project)[CostHeading.MATERIALS])

    def test_two_vat_rates_and_a_discount_fully_returned_leave_nothing_per_item(self):
        """Codex on #521: the purchase lines share the invoice the way their returns do, so each item nets to zero."""

        from settings_core.capabilities import set_capability_enabled
        from settings_core.models import ClientProfile
        from taxes.models import ItemTaxRate, TaxRate
        from taxes.services import create_purchase_draft_with_tax

        set_capability_enabled(ClientProfile.get_active(), "vat", True, user=self.owner)
        taxed = make_item(item_code="TX14", item_name="بلاط", is_stock_tracked=False)
        exempt = make_item(item_code="TX0", item_name="رمل معفي", is_stock_tracked=False)
        ItemTaxRate.objects.create(item=exempt, tax_rate=TaxRate.objects.get(code="EXEMPT"))
        bought = create_purchase_draft_with_tax({"invoice_number": "PI-VAT-1", "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store,
                                                 "discount_amount": D("10.00")},
                                                [{"item": taxed, "quantity": D("1"), "unit_purchase_price": D("100.00")},
                                                 {"item": exempt, "quantity": D("1"), "unit_purchase_price": D("100.00")}], self.owner)
        post_purchase_invoice(bought.pk, self.owner)
        costs.link_purchase(self.project, bought, self.owner, heading=CostHeading.MATERIALS)
        create_purchase_return("PR-VAT-1", TODAY, bought.pk, [{"source_line": line, "quantity": D("1")} for line in bought.lines.order_by("line_number")],
                               "رجع كله", self.owner)
        rows = materials_report.movements(self.project)
        lines = {line["item"].item_code: line for line in materials_report.by_item(rows)}
        self.assertEqual((lines["TX14"]["net_value"], lines["TX0"]["net_value"]), (D("0.00"), D("0.00")))
        self.assertEqual(materials_report.totals(materials_report.by_item(rows))["net_value"], costs.actual_by_heading(self.project)[CostHeading.MATERIALS])

    def test_a_typed_invoice_tax_without_vat_stays_out_of_the_value(self):
        """Codex on #521: VAT off, 100 + a typed tax of 14: the material is 100, as on the cost card, and a full return nets 0."""

        brick = make_item(item_code="BRK", item_name="طوب", is_stock_tracked=False)
        bought = create_purchase_draft({"invoice_number": "PI-BRK-1", "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store,
                                        "tax_amount": D("14.00")},
                                       [{"item": brick, "quantity": D("2"), "unit_purchase_price": D("50.00")}], self.owner)
        post_purchase_invoice(bought.pk, self.owner)
        costs.link_purchase(self.project, bought, self.owner, heading=CostHeading.MATERIALS)

        def brick_line():
            rows = materials_report.movements(self.project)
            return {line["item"].item_code: line for line in materials_report.by_item(rows)}["BRK"], rows

        line, rows = brick_line()
        self.assertEqual(line["bought_value"], D("100.00"))
        self.assertEqual(materials_report.totals(materials_report.by_item(rows))["net_value"], costs.actual_by_heading(self.project)[CostHeading.MATERIALS])
        create_purchase_return("PR-BRK-1", TODAY, bought.pk, [{"source_line": bought.lines.get(), "quantity": D("2")}], "رجع كله", self.owner)
        line, rows = brick_line()
        self.assertEqual((line["net_qty"], line["net_value"]), (D("0"), D("0.00")))
        self.assertEqual(materials_report.totals(materials_report.by_item(rows))["net_value"], costs.actual_by_heading(self.project)[CostHeading.MATERIALS])

    def test_the_window_and_the_item_filter(self):
        self.assertEqual(materials_report.movements(self.project, date_from=TODAY + timedelta(days=1)), [])
        only_sand = materials_report.movements(self.project, item=self.sand)
        self.assertEqual({row["item"].pk for row in only_sand}, {self.sand.pk})

    def test_a_purchase_under_another_heading_is_not_a_material(self):
        self.project.purchases.update(heading=CostHeading.EQUIPMENT)
        self.assertNotIn("SAND", {line["item"].item_code for line in materials_report.by_item(materials_report.movements(self.project))})

    def test_the_screens(self):
        self.client.force_login(self.owner)
        url = reverse("projects:materials", args=[self.project.pk])
        page = self.client.get(url)
        self.assertContains(page, "data-materials-net")
        self.assertContains(page, 'data-movement-kind="purchase_return"')
        self.assertContains(self.client.get(url, {"print": "1"}), "data-print")
        detail = self.client.get(reverse("projects:detail", args=[self.project.pk]))
        self.assertContains(detail, "data-materials-report")
        # A «خامات» purchase is a purchase on the cost card, never «مقاولو الباطن» (found while recording the client video).
        self.assertContains(detail, 'data-figure="purchases">مشتريات')
        self.assertNotContains(detail, "مقاولو الباطن 1")
        self.assertContains(self.client.get(reverse("projects:materials_all")), f'data-materials-project="{self.project.pk}"')
        self.assertContains(self.client.get(reverse("report_hub")), reverse("projects:materials_all"))

    def test_a_site_engineer_sees_quantities_not_values(self):
        engineer = person(RoleCode.SITE_ENGINEER, "mat_engineer")
        self.client.force_login(engineer)
        page = self.client.get(reverse("projects:materials", args=[self.project.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "data-net-qty")
        self.assertNotContains(page, "data-materials-net")
        # The same door as the project page itself: whoever cannot open the project cannot open its materials.
        for role in (RoleCode.CASHIER, RoleCode.STOCK_KEEPER):
            self.client.force_login(person(role, f"mat_{role}"))
            self.assertEqual(self.client.get(reverse("projects:materials", args=[self.project.pk])).status_code,
                             self.client.get(reverse("projects:detail", args=[self.project.pk])).status_code)
