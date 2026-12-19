"""The contracting client's accountant (19 Dec 2026): the invoice, its print and the reports show the project it is posted on.

An invoice reaches a project in several ways (``projects.names``); each one is shown, and an invoice that belongs to none shows
nothing. Display only: no figure is read from the link.
"""

from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from hesba_testing.factories import make_item, make_supplier
from projects import costs, names
from projects.models import CostHeading, ProjectDelivery
from projects.tests_contract import ContractSetup
from purchases.models import PurchaseInvoice
from purchases.services import create_purchase_draft, post_purchase_invoice
from sales.models import SalesInvoice

TODAY = timezone.localdate()


class _Setup(ContractSetup):
    def setUp(self):
        super().setUp()
        self.supplier = make_supplier(supplier_code="S-PN", name="معدات الدلتا")
        self.service = make_item(item_code="RENT", item_name="إيجار ونش", is_stock_tracked=False)
        self.client.force_login(self.owner)

    def purchase(self, number):
        draft = create_purchase_draft({"invoice_number": number, "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store},
                                      [{"item": self.service, "quantity": D("1"), "unit_purchase_price": D("3000")}], self.owner)
        post_purchase_invoice(draft.pk, self.owner)
        return PurchaseInvoice.objects.get(pk=draft.pk)


class WhichProjectTests(_Setup):
    def test_each_way_an_invoice_reaches_a_project_is_found(self):
        linked = self.purchase("PN-LINKED")
        costs.link_purchase(self.project, linked, self.owner, heading=CostHeading.EQUIPMENT)
        self.assertEqual(names.project_names(linked), [self.project.name])

        delivered = self.purchase("PN-DELIVERED")
        ProjectDelivery.objects.create(project=self.project, invoice=delivered, created_by=self.owner)
        self.assertEqual(names.project_names(delivered), [self.project.name])

        sub = costs.save_subcontract(self.project, self.owner, {"supplier": self.supplier, "scope": "مباني", "value": "60000", "retention_rate": "10"})
        bill = costs.bill_subcontract(sub, self.owner, amount="20000", description="مستخلص 1")
        self.assertEqual(names.project_names(bill.invoice), [self.project.name])  # a subcontract bill is also a linked purchase: named once

        certificate = self.certify(concrete="10")
        self.assertEqual(names.project_names(certificate.invoice), [self.project.name])

        self.assertEqual(names.project_names(self.purchase("PN-FREE")), [])

    def test_an_invoice_of_no_project_has_none(self):
        free = self.purchase("PN-NONE")
        self.assertEqual(names.projects_of(free), [])


class ScreensPrintAndReportsTests(_Setup):
    def setUp(self):
        super().setUp()
        from settings_core.models import ClientProfile
        from settings_core.setup_services import set_module_enabled

        set_module_enabled(ClientProfile.get_active(), "pdf_printing", True, user=self.owner)  # printing is a module of its own
        self.linked = self.purchase("PN-LINKED")
        costs.link_purchase(self.project, self.linked, self.owner, heading=CostHeading.EQUIPMENT)
        self.delivered = self.purchase("PN-DELIVERED")
        ProjectDelivery.objects.create(project=self.project, invoice=self.delivered, created_by=self.owner)
        self.free = self.purchase("PN-FREE")
        self.certificate = self.certify(concrete="10")

    def test_the_purchase_invoice_page_names_its_project_whichever_way_it_got_there(self):
        for invoice in (self.linked, self.delivered):
            page = self.client.get(reverse("purchases:detail", args=[invoice.pk]))
            self.assertContains(page, "data-invoice-project")
            self.assertContains(page, self.project.name)
        self.assertNotContains(self.client.get(reverse("purchases:detail", args=[self.free.pk])), "data-invoice-project")

    def test_the_sales_invoice_page_names_the_project_of_a_certificate(self):
        page = self.client.get(reverse("sales:detail", args=[self.certificate.invoice_id]))
        self.assertContains(page, "data-invoice-project")
        self.assertContains(page, self.project.name)

    def test_the_printed_invoice_names_the_project(self):
        printed = self.client.get(reverse("printing:purchase_invoice", args=[self.delivered.pk]))
        self.assertContains(printed, "data-print-project")
        self.assertContains(printed, self.project.name)
        self.assertNotContains(self.client.get(reverse("printing:purchase_invoice", args=[self.free.pk])), "data-print-project")
        sales = self.client.get(reverse("printing:sales_invoice", args=[self.certificate.invoice_id]))
        self.assertContains(sales, "data-print-project")
        self.assertContains(sales, self.project.name)

    def test_the_purchase_and_sales_reports_name_the_project_without_a_query_per_row(self):
        report = self.client.get(reverse("reports:purchases"))
        self.assertEqual(report.status_code, 200)
        html = report.content.decode()
        for number in ("PN-LINKED", "PN-DELIVERED"):
            row = html[html.index(number):]
            self.assertIn(self.project.name, row[:row.index("</tr>")])
        free = html[html.index("PN-FREE"):]
        self.assertNotIn(self.project.name, free[:free.index("</tr>")])
        sales = self.client.get(reverse("reports:sales"))
        self.assertContains(sales, self.project.name)
        # one more invoice on the page must not add queries for its project links
        with self.assertNumQueries(self._queries(reverse("reports:purchases"))):
            self.client.get(reverse("reports:purchases"))

    def _queries(self, url):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as first:
            self.client.get(url)
        more = self.purchase("PN-MORE")
        ProjectDelivery.objects.create(project=self.project, invoice=more, created_by=self.owner)
        with CaptureQueriesContext(connection) as second:
            self.client.get(url)
        self.assertLessEqual(len(second), len(first) + 1, "a purchase row costs no query of its own")
        return len(second)

