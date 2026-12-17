"""«البيان» (the contracting client's request, 11 Dec 2026): what an invoice was for, as a column of the sales and
purchase lists, the invoice reports and a project's certificates."""

from django.test import TestCase

from hesba_testing.factories import add_purchase_line, make_draft_purchase_invoice, make_item, make_user, posted_invoice_ready, recalculate_purchase_totals
from reports.tests_dashboard import prepared_client

from .templatetags.hesba_docs import statement


class StatementColumnTests(TestCase):
    def setUp(self):
        prepared_client()
        self.owner = make_user("statement_owner", is_superuser=True)
        self.client.force_login(self.owner)

    def test_lines_name_the_invoice(self):
        invoice, item, *_ = posted_invoice_ready()
        line = invoice.lines.get()
        line.description = "توريد حديد تسليح"
        line.save()
        self.assertEqual(statement(invoice), "توريد حديد تسليح")
        for url in ("/sales/", "/reports/sales/"):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, "data-statement")
                self.assertContains(page, "توريد حديد تسليح")

    def test_many_lines_show_two_and_a_count_and_no_lines_shows_the_notes(self):
        purchase = make_draft_purchase_invoice(invoice_number="PI-STMT", notes="مصاريف نقل")
        self.assertEqual(statement(purchase), "مصاريف نقل")
        for code in ("ST-1", "ST-2", "ST-3"):
            add_purchase_line(purchase, make_item(code, item_name=f"صنف {code}"), 1, "10.00")
        recalculate_purchase_totals(purchase)
        self.assertEqual(statement(purchase), "صنف ST-1، صنف ST-2 +1")
        for url in ("/purchases/", "/reports/purchases/"):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), "صنف ST-1، صنف ST-2 +1")


from projects.tests_contract import ContractSetup  # noqa: E402


class CertificateStatementTests(ContractSetup):
    def test_a_certificates_lines_are_its_statement(self):
        self.client.force_login(self.owner)
        self.certify(concrete="40")
        page = self.client.get(f"/projects/{self.project.pk}/certificates/")
        self.assertContains(page, "data-statement")
        self.assertContains(page, "خرسانة مسلحة")
