"""The client's request (11 Dec 2026): a cash movement names who it was with, and the cashbox report lists one cashbox's
movements one by one, ending on the same balance as its totals."""

from decimal import Decimal

from django.test import TestCase

from hesba_testing.factories import make_customer, make_user, posted_invoice_ready
from reports.selectors import cashbox_report, cashbox_statement
from reports.tests_dashboard import prepared_client
from sales.services import post_sales_invoice

from .models import Cashbox


class CashPartyTests(TestCase):
    def setUp(self):
        prepared_client()
        self.owner = make_user("cash_party_owner", is_superuser=True)
        self.client.force_login(self.owner)
        from hesba_testing.factories import open_test_shift

        open_test_shift(self.owner)
        self.invoice, _item, _location, self.cashbox = posted_invoice_ready(paid_now="60.00")
        self.invoice.customer.name = "مقاولات النور"
        self.invoice.customer.save()
        post_sales_invoice(self.invoice.pk, self.owner)

    def test_the_cashbox_page_and_movements_name_the_customer(self):
        page = self.client.get(f"/cashboxes/{self.cashbox.pk}/")
        self.assertContains(page, "data-cash-party")
        self.assertContains(page, "مقاولات النور")
        self.assertContains(self.client.get(f"/cashboxes/movements/?cashbox={self.cashbox.pk}"), "مقاولات النور")

    def test_the_report_lists_one_cashboxs_movements_with_a_running_balance(self):
        page = self.client.get(f"/reports/cashboxes/?cashbox={self.cashbox.pk}")
        self.assertContains(page, "data-cash-statement")
        self.assertContains(page, "مقاولات النور")
        self.assertContains(page, self.invoice.invoice_number)
        summary, rows = cashbox_statement(Cashbox.objects.get(pk=self.cashbox.pk))
        self.assertEqual(rows[-1]["balance"], summary["balance"])
        self.assertEqual(summary["balance"], cashbox_report(self.cashbox)[0]["balance"])
        self.assertEqual(rows[-1]["movement"].amount, Decimal("60.00"))

    def test_all_cashboxes_shows_totals_only(self):
        self.assertNotContains(self.client.get("/reports/cashboxes/"), "data-cash-statement")
