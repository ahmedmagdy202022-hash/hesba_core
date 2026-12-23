"""«تقرير بنود المشتريات» (reports.purchase_lines): each posted purchase line with its share of the invoice, by item, category and
project. Explicit amounts, synthetic data."""

import json
import shutil
import subprocess
from datetime import timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase
from django.urls import reverse

from audit.models import AuditLog
from entities.current import SESSION_KEY
from entities.models import Entity, EntityMembership
from entities.services import main_entity
from hesba_testing.factories import make_item, make_location, make_supplier
from inventory.models import StockMovement
from master_data.models import Category
from permissions.models import RoleCode
from projects import costs, materials_report, services
from projects.delivery import link as mark_delivery, post_with_delivery
from projects.models import CostHeading
from projects.tests_contract import TODAY, ContractSetup, ledger_ok, person
from purchases.models import PurchaseInvoice, SupplierLedgerEntry
from purchases.services import cancel_posted_purchase_invoice, create_purchase_draft, create_purchase_return, post_purchase_invoice
from reports.purchase_lines import NONE, grouped, purchase_line_rows, totals

URL = "reports:purchase_lines"


class PurchaseLinesSetup(ContractSetup):
    def setUp(self):
        super().setUp()
        self.supplier = make_supplier(supplier_code="S-1", name="مورد تجريبي")
        self.materials = Category.objects.create(category_code="C-MAT", name_ar="خامات", name_en="Materials")
        self.tools = Category.objects.create(category_code="C-EQP", name_ar="معدات", name_en="Equipment")
        self.cement = make_item(item_code="CEM", item_name="أسمنت", category=self.materials)
        self.drill = make_item(item_code="DRL", item_name="شنيور", category=self.tools)
        self.hire = make_item(item_code="HIRE", item_name="إيجار ونش", is_stock_tracked=False)  # no category

    def draft(self, number, *lines, day=TODAY, store=None, **header):
        return create_purchase_draft({"invoice_number": number, "invoice_date": day, "supplier": self.supplier, "receiving_location": store or self.store, **header},
                                     [{"item": item, "quantity": D(quantity), "unit_purchase_price": D(price)} for item, quantity, price in lines], self.owner)

    def buy(self, number, *lines, **kwargs):
        invoice = self.draft(number, *lines, **kwargs)
        post_purchase_invoice(invoice.pk, self.owner)
        return PurchaseInvoice.objects.get(pk=invoice.pk)

    def give_back(self, number, invoice, **quantities):
        lines = {line.item.item_code: line for line in invoice.lines.select_related("item")}
        create_purchase_return(number, TODAY, invoice.pk, [{"source_line": lines[code], "quantity": D(quantity)} for code, quantity in quantities.items()], "سبب", self.owner)

    def net(self, **filters):
        return {row["item"].item_code: row["net_value"] for row in purchase_line_rows(**filters)}


class ValueTests(PurchaseLinesSetup):
    def test_a_filter_never_changes_a_lines_share_of_the_invoice_discount(self):
        # 1,000 + 3,000, invoice discount 400: the shares are 100 and 300, whichever line the filter leaves.
        self.buy("PI-1", (self.cement, 10, "100"), (self.drill, 1, "3000"), discount_amount=D("400"))
        self.assertEqual(self.net(), {"CEM": D("900.00"), "DRL": D("2700.00")})
        self.assertEqual(self.net(category=self.tools), {"DRL": D("2700.00")})
        self.assertEqual(self.net(item=self.cement), {"CEM": D("900.00")})
        self.assertEqual(totals(purchase_line_rows())["net_value"], D("3600.00"))

    def test_vat_stays_out_and_returns_come_off_their_own_line(self):
        from settings_core.capabilities import set_capability_enabled
        from taxes.models import ItemTaxRate, TaxRate
        from taxes.services import create_purchase_draft_with_tax

        set_capability_enabled(self.profile, "vat", True, user=self.owner)
        ItemTaxRate.objects.create(item=self.drill, tax_rate=TaxRate.objects.get(code="EXEMPT"))
        draft = create_purchase_draft_with_tax({"invoice_number": "PI-VAT", "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store,
                                                "discount_amount": D("40.00")},
                                               [{"item": self.cement, "quantity": D("3"), "unit_purchase_price": D("100.00")},
                                                {"item": self.drill, "quantity": D("1"), "unit_purchase_price": D("100.00")}], self.owner)
        post_purchase_invoice(draft.pk, self.owner)
        invoice = PurchaseInvoice.objects.get(pk=draft.pk)
        self.assertGreater(invoice.tax_amount, 0)
        self.assertEqual(totals(purchase_line_rows())["net_value"], D("360.00"))  # 400 less the 40 discount, no tax
        self.assertEqual(totals(purchase_line_rows())["net_value"], costs.net_purchase(invoice))
        self.give_back("PR-1", invoice, CEM="1")
        rows = {row["item"].item_code: row for row in purchase_line_rows()}
        self.assertEqual((rows["CEM"]["returned_quantity"], rows["CEM"]["net_quantity"]), (D("1"), D("2")))
        self.assertEqual(rows["DRL"]["returned_value"], D("0.00"))
        self.assertEqual(totals(purchase_line_rows())["net_value"], costs.net_purchase(invoice))
        self.give_back("PR-2", invoice, CEM="2", DRL="1")
        self.assertEqual(self.net(), {"CEM": D("0.00"), "DRL": D("0.00")})

    def test_a_typed_tax_returned_in_parts_ends_at_zero(self):
        invoice = self.buy("PI-T", (self.cement, 3, "33.33"), tax_amount=D("10.00"))
        self.assertEqual(self.net(), {"CEM": D("99.99")})
        for number in ("PR-A", "PR-B", "PR-C"):
            self.give_back(number, invoice, CEM="1")
        self.assertEqual(self.net(), {"CEM": D("0.00")})

    def test_it_reads_a_projects_direct_purchase_as_the_materials_report_does(self):
        sand = make_item(item_code="SAND", item_name="رمل", is_stock_tracked=False)
        gravel = make_item(item_code="GRV", item_name="زلط", is_stock_tracked=False)
        invoice = self.buy("PI-D", (sand, 7, "13.37"), (gravel, 3, "41.11"), discount_amount=D("9.99"), tax_amount=D("14.01"))
        costs.link_purchase(self.project, invoice, self.owner, heading=CostHeading.MATERIALS)
        self.give_back("PR-D", invoice, SAND="2")
        theirs = {line["item"].item_code: line["net_value"] for line in materials_report.by_item(materials_report.movements(self.project))}
        self.assertEqual(self.net(project=self.project), theirs)

    def test_only_posted_purchases_in_the_window_count(self):
        self.draft("PI-DRAFT", (self.cement, 1, "50"))
        cancel_posted_purchase_invoice(self.buy("PI-GONE", (self.cement, 1, "60")).pk, self.owner)
        self.buy("PI-OLD", (self.cement, 1, "70"), day=TODAY - timedelta(days=5))
        self.buy("PI-NEW", (self.cement, 1, "80"))
        self.assertEqual([row["invoice"].invoice_number for row in purchase_line_rows()], ["PI-NEW", "PI-OLD"])
        self.assertEqual([row["invoice"].invoice_number for row in purchase_line_rows(TODAY)], ["PI-NEW"])
        self.assertEqual([row["invoice"].invoice_number for row in purchase_line_rows(None, TODAY - timedelta(days=1))], ["PI-OLD"])


class FilterAndGroupTests(PurchaseLinesSetup):
    def test_a_parent_category_shows_its_children_and_uncategorised_lines_have_their_own_choice(self):
        child = Category.objects.create(category_code="C-MAT-1", name_ar="خامات أساسية", parent=self.materials)
        steel = make_item(item_code="STL", item_name="حديد", category=child)
        self.buy("PI-1", (self.cement, 1, "100"), (steel, 1, "200"), (self.drill, 1, "300"))
        self.buy("PI-2", (self.hire, 1, "400"))
        self.assertEqual(set(self.net(category=self.materials)), {"CEM", "STL"})
        self.assertEqual(set(self.net(category=child)), {"STL"})
        self.assertEqual(set(self.net(category=NONE)), {"HIRE"})
        self.assertEqual(set(self.net(kind="service")), {"HIRE"})
        self.assertEqual(set(self.net(kind="stock")), {"CEM", "STL", "DRL"})

    def linked_three_ways(self):
        costs.link_purchase(self.project, self.buy("PI-SRV", (self.hire, 1, "3000")), self.owner, heading=CostHeading.EQUIPMENT)
        delivered = self.draft("PI-DLV", (self.cement, 10, "80"))
        mark_delivery(self.project, delivered, self.owner)
        post_with_delivery(delivered.pk, self.owner)
        subcontract = costs.save_subcontract(self.project, self.owner, {"supplier": self.supplier, "scope": "مباني", "value": "60000", "retention_rate": "10"})
        bill = costs.bill_subcontract(subcontract, self.owner, amount="20000", description="مستخلص 1")
        post_purchase_invoice(bill.invoice_id, self.owner)
        self.buy("PI-STORE", (self.drill, 1, "500"))

    def test_every_way_an_invoice_reaches_a_project_is_found_once(self):
        self.linked_three_ways()
        rows = purchase_line_rows(project=self.project)
        self.assertEqual(sorted(row["net_value"] for row in rows), [D("800.00"), D("3000.00"), D("20000.00")])
        self.assertEqual({tuple(row["projects"]) for row in rows}, {(self.project,)})
        self.assertEqual(self.net(project=NONE), {"DRL": D("500.00")})
        other = services.save_project({"name": "مشروع تاني", "customer": self.customer}, self.owner)
        self.assertEqual(purchase_line_rows(project=other), [])

    def test_each_grouping_adds_up_to_the_same_total(self):
        self.linked_three_ways()
        rows = purchase_line_rows()
        for by in ("category", "item", "project"):
            with self.subTest(by=by):
                self.assertEqual(sum(group["net_value"] for group in grouped(rows, by)), D("24300.00"))
        by_project = {tuple(group["target"]): group["net_value"] for group in grouped(rows, "project")}
        self.assertEqual(by_project, {(self.project,): D("23800.00"), (): D("500.00")})

    def test_another_entitys_purchases_stay_out(self):
        branch = Entity.objects.create(code="BR", name_ar="فرع")
        self.buy("PI-BR", (self.cement, 1, "999"), store=make_location(location_code="BR-1", entity=branch, is_receiving_location=True))
        self.buy("PI-MAIN", (self.cement, 1, "100"))
        self.client.force_login(self.owner)
        session = self.client.session
        session[SESSION_KEY] = main_entity().pk
        session.save()
        page = self.client.get(reverse(URL))
        self.assertContains(page, "PI-MAIN")
        self.assertNotContains(page, "PI-BR")
        self.assertEqual(page.context["totals"]["net_value"], D("100.00"))

    def only_in_the_branch(self):
        """One item bought in the main entity, another bought in the branch and nowhere else."""

        branch = Entity.objects.create(code="BR", name_ar="فرع")
        self.secret = make_item(item_code="ONLY-BR", item_name="مضخة الفرع", category=self.tools)
        self.buy("PI-BR", (self.secret, 1, "999"), store=make_location(location_code="BR-1", entity=branch, is_receiving_location=True))
        self.buy("PI-MAIN", (self.cement, 1, "100"))
        return branch

    def work_in(self, entity):
        session = self.client.session
        session[SESSION_KEY] = entity.pk
        session.save()

    def test_an_item_bought_only_in_another_entity_is_not_on_offer(self):
        branch = self.only_in_the_branch()
        user = person(RoleCode.ACCOUNTANT, "pl_main_only")
        EntityMembership.objects.create(user=user, entity=main_entity(), is_default=True)
        self.client.force_login(user)
        for lang in ("ar", "en"):
            page = self.client.get(reverse(URL), {"lang": lang})
            self.assertEqual([item.item_code for item in page.context["items"]], ["CEM"])
            self.assertNotContains(page, self.secret.item_name)
        # Asking for it by its number reads exactly as a number that does not exist, on every form of the page.
        self.work_in(branch)  # not theirs: refused, they stay in the main entity
        for extra in ({}, {"group": "item"}, {"all": "1"}):
            asked = self.client.get(reverse(URL), {"item": self.secret.pk, **extra})
            unknown = self.client.get(reverse(URL), {"item": 999999, **extra})
            for page in (asked, unknown):
                self.assertNotContains(page, self.secret.item_name)
                self.assertNotContains(page, "PI-BR")
                self.assertEqual((page.context["item_id"], page.context["count"], page.context["totals"]["net_value"]), ("", 1, D("100.00")))

    def test_moving_to_the_other_entity_shows_its_items_and_the_group_shows_both(self):
        branch = self.only_in_the_branch()
        user = person(RoleCode.ACCOUNTANT, "pl_both")
        for entity in (main_entity(), branch):
            EntityMembership.objects.create(user=user, entity=entity, is_default=entity.is_main)
        self.client.force_login(user)
        self.work_in(branch)
        page = self.client.get(reverse(URL), {"item": self.secret.pk})
        self.assertEqual([item.item_code for item in page.context["items"]], ["ONLY-BR"])
        self.assertEqual((page.context["item_id"], page.context["totals"]["net_value"]), (str(self.secret.pk), D("999.00")))
        self.work_in(main_entity())
        self.assertEqual([item.item_code for item in self.client.get(reverse(URL)).context["items"]], ["CEM"])
        self.client.force_login(self.owner)  # the whole group
        self.assertEqual({item.item_code for item in self.client.get(reverse(URL)).context["items"]}, {"CEM", "ONLY-BR"})

    def test_only_a_posted_purchase_puts_an_item_on_offer(self):
        self.draft("PI-DRAFT", (self.cement, 1, "50"))
        cancel_posted_purchase_invoice(self.buy("PI-GONE", (self.hire, 1, "60")).pk, self.owner)
        self.buy("PI-1", (self.drill, 1, "70"))
        self.client.force_login(self.owner)
        self.assertEqual([item.item_code for item in self.client.get(reverse(URL)).context["items"]], ["DRL"])

    def test_the_shared_catalogues_are_offered_whole_but_show_no_purchase_of_another_entity(self):
        # HG-034: parties and categories are shared across the group, so all are on offer; choosing one never reaches the other entity's rows.
        branch = self.only_in_the_branch()
        other = make_supplier(supplier_code="S-2", name="مورد الفرع")
        PurchaseInvoice.objects.filter(invoice_number="PI-BR").update(supplier=other)
        self.client.force_login(self.owner)
        self.work_in(main_entity())
        for query in ({"supplier": other.pk}, {"category": self.tools.pk}):
            page = self.client.get(reverse(URL), query)
            self.assertIn(other, page.context["suppliers"])
            self.assertEqual((page.context["count"], page.context["totals"]["net_value"]), (0, D("0.00")))
        self.work_in(branch)
        self.assertEqual(self.client.get(reverse(URL), {"supplier": other.pk}).context["totals"]["net_value"], D("999.00"))


class WholeListTests(PurchaseLinesSetup):
    """What the print and Excel buttons read: every line at once (``?all=1``), on the same filters."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.owner)
        for n in range(1, 13):  # 24 lines: quantity n of cement at 10, and one drill at 5
            invoice = self.buy(f"PI-{n}", (self.cement, n, "10"), (self.drill, 1, "5"))
        self.give_back("PR-1", invoice, CEM="2")

    def read(self, **query):
        page = self.client.get(reverse(URL), query)
        rows = page.context["page"].object_list
        return page, len(rows), sum(row["quantity"] for row in rows), sum(row["net_value"] for row in rows)

    def test_every_line_comes_once_with_the_reports_own_quantities_and_total(self):
        page, count, quantity, net = self.read(per="10", page="2")
        self.assertEqual((count, page.context["count"]), (10, 24))
        page, count, quantity, net = self.read(per="10", page="2", all="1")
        self.assertEqual((count, quantity, net), (24, D("90"), D("820.00")))  # 78 + 12; 780 + 60 less the 20 returned
        self.assertEqual(net, page.context["totals"]["net_value"])
        html = page.content.decode()
        self.assertEqual(html.count("data-purchase-line="), 24)
        self.assertIn('data-all-rows="24"', html)
        self.assertNotIn("page=2", html.split("data-purchase-lines")[1])

    def test_it_keeps_the_filters(self):
        page, count, quantity, net = self.read(per="10", all="1", item=self.cement.pk)
        self.assertEqual((count, quantity, net), (12, D("78"), D("760.00")))
        self.assertIn('data-all-rows="12"', page.content.decode())

    def test_past_the_limit_the_page_stays_a_page_so_the_buttons_can_tell(self):
        with patch("reports.purchase_lines_views.ALL_ROWS_LIMIT", 23):
            page, count, _, _ = self.read(per="10", all="1")
        self.assertEqual((count, page.context["count"]), (10, 24))

    def test_an_empty_report_opens_whole_too(self):
        page = self.client.get(reverse(URL), {"all": "1", "date_to": "2000-01-01"})
        self.assertEqual((page.status_code, page.context["count"]), (200, 0))

    def test_the_buttons_take_the_whole_list_and_never_a_short_one(self):
        with open(finders.find("hesba/js/report_tools.js"), encoding="utf-8") as script:
            tools = script.read()
        self.assertIn("if (count !== Number(table.dataset.allRows)) throw", tools)
        self.assertEqual(tools.count(".catch(incomplete)"), 2)

    def test_one_answer_holds_the_summary_and_its_own_rows_when_the_data_moves(self):
        """The buttons take summary and rows from one ``?all=1`` answer, so that answer must agree with itself, whatever was on screen."""

        before, _, _, net_before = self.read(per="10")
        self.buy("PI-LATE", (self.cement, 5, "10"))
        self.give_back("PR-LATE", PurchaseInvoice.objects.get(invoice_number="PI-11"), CEM="1")
        page, count, quantity, net = self.read(per="10", all="1")
        self.assertEqual((before.context["count"], count, page.context["count"]), (24, 25, 25))
        self.assertEqual((net, page.context["totals"]["net_value"]), (D("860.00"), D("860.00")))  # 820 + 50 - 10
        self.assertEqual(sum(group["net_value"] for group in page.context["summary"]), net)
        self.assertEqual(sum(group["lines"] for group in page.context["summary"]), count)

    def test_the_file_and_the_paper_never_mix_the_screen_with_a_later_reading(self):
        with open(finders.find("hesba/js/report_tools.js"), encoding="utf-8") as script:
            tools = script.read()
        self.assertIn("return { root: root, rows: [], changed: figures(root) !== figures(main) };", tools)
        self.assertIn("tablesIn(source.root, false)", tools)
        self.assertIn("filterPairs(source.root)", tools)
        self.assertEqual(tools.count("newer(source);"), 2)


class SpreadsheetTextTests(SimpleTestCase):
    """What somebody typed as a name or a description reaches a spreadsheet as text, never as a formula. Harmless samples only."""

    def literal(self, *texts):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        with open(finders.find("hesba/js/report_tools.js"), encoding="utf-8") as script:
            tools = script.read()
        body = tools[tools.index("  var INVISIBLE"):tools.index("  /* end literal */")]
        run = subprocess.run([node, "-e", body + "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(literal)))", json.dumps(texts)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_text_that_starts_like_a_formula_is_held_as_text(self):
        texts = ("=1+1", "=SUM(A1:A2)", "+1+1", "-1+1", "@SUM(1)", "-أسمنت", "+ توريد", "-5 قطع", "=", "\u200f=1+1", "\u00a0=1+1", "\uff1d1+1", "-1,2;3")
        self.assertEqual(self.literal(*texts), ["'" + text for text in texts])

    def test_a_formula_after_a_semicolon_is_held_too(self):
        self.assertEqual(self.literal("أسمنت;=1+1", "a; -b", "أ; ب"), ["أسمنت;'=1+1", "a;' -b", "أ; ب"])

    def test_numbers_and_ordinary_text_are_untouched(self):
        texts = ("-1,234.50", "-5", "+5.2%", "-0.00", "1,000.00", "-", "—", "", "أسمنت - 50 كجم", "PI-001", "2026-12-23", "1,000.00 (2)", "شركة النور = فرع", "+201000000000")
        self.assertEqual(self.literal(*texts), list(texts))


class ScreenTests(PurchaseLinesSetup):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.owner)

    def test_the_row_shows_item_category_quantity_rate_value_project_and_store(self):
        delivered = self.draft("PI-DLV", (self.cement, 10, "80"))
        mark_delivery(self.project, delivered, self.owner)
        post_with_delivery(delivered.pk, self.owner)
        page = self.client.get(reverse(URL))
        html = page.content.decode()
        row = html[html.index("data-purchase-line="):]
        row = row[:row.index("</tr>")]
        for text in ("PI-DLV", "أسمنت", "خامات", "مخزني", "<td>10</td>", "80.00", "800.00", self.project.name, "المخزن الرئيسي"):
            self.assertIn(text, row)
        self.assertContains(page, "الفئة (سعر الوحدة)")
        self.assertContains(self.client.get(reverse("report_hub")), reverse(URL))

    def test_the_filters_are_kept_and_unknown_values_are_ignored(self):
        self.buy("PI-1", (self.cement, 1, "100"), (self.drill, 1, "300"))
        page = self.client.get(reverse(URL), {"category": self.tools.pk, "group": "item", "lang": "en"})
        self.assertContains(page, f'<option value="{self.tools.pk}" selected>Equipment</option>', html=True)
        self.assertContains(page, 'data-purchase-summary="item"')
        self.assertContains(page, "Purchase lines report")
        self.assertEqual(page.context["totals"]["net_value"], D("300.00"))
        bad = self.client.get(reverse(URL), {"category": "x", "item": "none", "supplier": "none", "project": "99999", "kind": "x", "group": "x", "date_from": "x"})
        self.assertEqual((bad.status_code, bad.context["count"]), (200, 2))

    def test_who_may_open_it(self):
        for role, status in ((RoleCode.ACCOUNTANT, 200), (RoleCode.MANAGER, 200), (RoleCode.CASHIER, 403), (RoleCode.STOCK_KEEPER, 403), (RoleCode.SITE_ENGINEER, 403)):
            with self.subTest(role=role):
                self.client.force_login(person(role, f"pl_{role}"))
                self.assertEqual(self.client.get(reverse(URL)).status_code, status)

    def test_projects_are_not_shown_when_the_module_is_off(self):
        from settings_core.models import FeatureFlag
        from settings_core.setup_services import module_flag_code

        costs.link_purchase(self.project, self.buy("PI-1", (self.hire, 1, "100")), self.owner)
        FeatureFlag.objects.update_or_create(code=module_flag_code("projects"), defaults={"enabled": False})
        page = self.client.get(reverse(URL), {"group": "project", "project": self.project.pk})
        self.assertNotContains(page, self.project.name)
        self.assertContains(page, 'data-purchase-summary="category"')

    def test_reading_it_writes_nothing_and_the_books_stay_whole(self):
        self.buy("PI-1", (self.cement, 5, "100"))
        before = (StockMovement.objects.count(), SupplierLedgerEntry.objects.count(), AuditLog.objects.count(), services.summary(self.project))
        self.client.get(reverse(URL))
        self.assertEqual((StockMovement.objects.count(), SupplierLedgerEntry.objects.count(), AuditLog.objects.count(), services.summary(self.project)), before)
        ledger_ok(self)

    def test_more_invoices_do_not_mean_more_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def cost():
            self.client.get(reverse(URL))  # warm the per-process caches
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse(URL))
            return len(queries)

        self.give_back("PR-0", self.buy("PI-0", (self.cement, 2, "10"), (self.drill, 1, "20")), CEM="1")
        few = cost()
        for n in range(1, 6):
            self.give_back(f"PR-{n}", self.buy(f"PI-{n}", (self.cement, 2, "10"), (self.drill, 1, "20")), CEM="1")
        self.assertEqual(cost(), few)
