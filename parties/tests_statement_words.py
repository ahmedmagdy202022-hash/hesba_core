"""The statement's two money columns read in the party's own words; display only, every figure stays as the ledger has it."""

from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse

from printing.share import make_token

from .services import statement
from .tests import TODAY, PartySetup
from purchases.services import create_purchase_draft, post_purchase_invoice, record_supplier_payment
from sales.services import record_customer_payment

CUSTOMER = {"ar": ("مدين (المستحق عليه)", "دائن (المدفوع)"), "en": ("Debit (due from them)", "Credit (paid)")}
SUPPLIER = {"ar": ("المستحق له", "المدفوع (ومرتجعات)"), "en": ("Due to them", "Paid (and returns)")}
OLD = ("مدين (عليه)", "دائن (له)", "Debit (owes)")


class StatementWordsTests(PartySetup):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.owner)
        self.sale("SI-1", 40, "10", "200.00")
        record_customer_payment("CP-1", TODAY - timedelta(days=30), self.customer, self.cashbox, D("300.00"), self.owner)
        purchase = create_purchase_draft({"invoice_number": "PI-1", "invoice_date": TODAY - timedelta(days=12), "supplier": self.supplier, "receiving_location": self.location,
                                          "cashbox": self.cashbox, "paid_now": D("100.00")}, [{"item": self.item, "quantity": D("10"), "unit_purchase_price": D("60.00")}], self.owner)
        post_purchase_invoice(purchase.pk, self.owner)
        record_supplier_payment("SP-1", TODAY - timedelta(days=2), self.supplier, self.cashbox, D("250.00"), self.owner)

    def check(self, page, words):
        for text in words:
            self.assertContains(page, text)
        for text in OLD:
            self.assertNotContains(page, text)

    def test_the_customer_card_and_print_say_due_from_them_and_paid(self):
        for lang in ("ar", "en"):
            with self.subTest(lang=lang):
                self.check(self.client.get(reverse("parties:card", args=["customer", self.customer.pk]), {"lang": lang}), CUSTOMER[lang])
                self.check(self.client.get(reverse("parties:statement", args=["customer", self.customer.pk]), {"lang": lang}), CUSTOMER[lang])

    def test_the_supplier_card_and_print_say_due_to_them_and_paid_and_returns(self):
        for lang in ("ar", "en"):
            with self.subTest(lang=lang):
                self.check(self.client.get(reverse("parties:card", args=["supplier", self.supplier.pk]), {"lang": lang}), SUPPLIER[lang])
                self.check(self.client.get(reverse("parties:statement", args=["supplier", self.supplier.pk]), {"lang": lang}), SUPPLIER[lang])

    def test_the_public_customer_share_page_uses_the_customer_words(self):
        self.client.logout()
        page = self.client.get(reverse("share_document", args=[make_token("customer_statement", self.customer.pk)]))
        self.assertEqual(page.status_code, 200)
        self.check(page, CUSTOMER["ar"])

    def test_no_figure_changes(self):
        cust, supp = statement("customer", self.customer), statement("supplier", self.supplier)
        self.assertEqual((cust["opening"], cust["closing"]), (D("150.00"), D("650.00")))
        self.assertEqual((supp["opening"], supp["closing"]), (D("400.00"), D("650.00")))
        print_page = self.client.get(reverse("parties:statement", args=["supplier", self.supplier.pk]))
        self.assertContains(print_page, "250.00")
        self.assertContains(print_page, "650.00")
        self.assertEqual([(r["entry"].entry_type, r["increase"], r["decrease"]) for r in supp["rows"]][-1], ("supplier_payment", D("0.00"), D("250.00")))
