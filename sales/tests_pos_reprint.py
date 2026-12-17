"""R-BUTCHER-001: «اطبع آخر فاتورة» in the till's «اختيارات تانية» menu.

The till shows ``last_invoice`` only right after a sale (``?last=``). The sale is also kept in the session, so the cashier can reprint the
last receipt any time later. It prints no money and posts nothing: it is a link to the same receipt page the sale's own button opens.
"""

from django.test import TestCase

from permissions.models import RoleCode

from .models import SalesInvoice
from . import tests_pos
from .tests_pos import POS, person


class PosReprintLastTests(TestCase):
    sell = tests_pos.PosTests.sell  # the till's own fixture and sale helper, without running its tests again

    def setUp(self):
        from settings_core.models import ClientProfile
        from settings_core.setup_services import set_module_enabled

        tests_pos.PosTests.setUp(self)
        set_module_enabled(ClientProfile.get_active(), "pdf_printing", True)

    def test_the_menu_has_no_reprint_before_any_sale(self):
        self.assertNotContains(self.client.get(POS), "data-pos-reprint-last")

    def test_after_a_sale_the_menu_reprints_that_invoice_even_once_the_banner_is_gone(self):
        self.sell([(self.shirt, "1", "240.00")], tendered="240")
        invoice = SalesInvoice.objects.get()
        page = self.client.get(POS)  # a plain visit: no ?last=, so no banner
        self.assertNotContains(page, "data-pos-last>")
        self.assertContains(page, f'href="/print/sales/{invoice.pk}/?lang=ar&format=receipt&autoprint=1&next=pos" target="_blank" rel="noopener" data-pos-reprint-last')
        self.assertContains(page, "اطبع آخر فاتورة")
        self.assertContains(self.client.get(POS, {"lang": "en"}), "Print last invoice")

    def test_a_pay_and_print_sale_is_remembered_too_and_the_next_sale_replaces_it(self):
        self.sell([(self.shirt, "1", "240.00")], tendered="240", print_flag="1")
        first = SalesInvoice.objects.get()
        self.assertContains(self.client.get(POS), f"/print/sales/{first.pk}/")
        self.sell([(self.belt, "1", "120.00")], tendered="120")
        second = SalesInvoice.objects.exclude(pk=first.pk).get()
        page = self.client.get(POS)
        self.assertContains(page, f"/print/sales/{second.pk}/?lang=ar&format=receipt")
        self.assertNotContains(page, f"/print/sales/{first.pk}/?lang=ar&format=receipt&autoprint=1&next=pos\" target")

    def test_with_printing_switched_off_there_is_no_reprint(self):
        from settings_core.models import ClientProfile
        from settings_core.setup_services import set_module_enabled

        self.sell([(self.shirt, "1", "240.00")], tendered="240")
        set_module_enabled(ClientProfile.get_active(), "pdf_printing", False)
        self.assertNotContains(self.client.get(POS), "data-pos-reprint-last")

    def test_a_refused_sale_remembers_nothing(self):
        response = self.sell([(self.shirt, "50", "240.00")], tendered="100")  # more than the stock: refused
        self.assertFalse(SalesInvoice.objects.exists())
        self.assertNotContains(self.client.get(POS), "data-pos-reprint-last")
        self.assertEqual(response.status_code, 200)

    def test_someone_elses_invoice_id_in_the_session_shows_nothing(self):
        self.sell([(self.shirt, "1", "240.00")], tendered="240")
        invoice = SalesInvoice.objects.get()
        other = person(RoleCode.CASHIER, "pos_other")
        self.client.force_login(other)
        session = self.client.session
        session["pos_last_invoice"] = invoice.pk
        session.save()
        self.assertNotContains(self.client.get(POS), "data-pos-reprint-last")
