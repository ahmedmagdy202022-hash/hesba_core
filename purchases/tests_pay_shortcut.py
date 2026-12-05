"""«سدّد» on a posted purchase invoice: a link to the payment screens that already exist, with what each can safely prefill."""

from decimal import Decimal as D

from django.test import Client
from django.urls import reverse

from hesba_testing.factories import make_item, make_supplier
from permissions.models import RoleCode
from projects import costs, subcontracting
from projects.models import ProjectStatus, SubcontractPayment
from purchases.models import PurchaseInvoice, SupplierPayment
from purchases.services import cancel_posted_purchase_invoice, create_purchase_draft, post_purchase_invoice
from projects.tests_contract import TODAY, ContractSetup, person


class PayShortcutTests(ContractSetup):
    def setUp(self):
        super().setUp()
        self.supplier = make_supplier(supplier_code="S-PAY", name="معدات الدلتا", opening_balance=D("500.00"))
        self.service = make_item(item_code="RENT", item_name="إيجار ونش", is_stock_tracked=False)
        self.subcontract = costs.save_subcontract(self.project, self.owner, {"supplier": make_supplier(supplier_code="S-SUB", name="مؤسسة الأمل"), "scope": "مباني",
                                                                             "value": "60000", "retention_rate": "10"})
        self.client.force_login(self.owner)

    def invoice(self, number="PI-PAY", post=True):
        draft = create_purchase_draft({"invoice_number": number, "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store},
                                      [{"item": self.service, "quantity": D("1"), "unit_purchase_price": D("3000")}], self.owner)
        if post:
            post_purchase_invoice(draft.pk, self.owner)
        return PurchaseInvoice.objects.get(pk=draft.pk)

    def detail(self, invoice, client=None, lang="ar"):
        return (client or self.client).get(reverse("purchases:detail", args=[invoice.pk]), {"lang": lang})

    def sc_bill(self, amount="20000", post=True):
        bill = costs.bill_subcontract(self.subcontract, self.owner, amount=amount, description="مستخلص 1")
        if post:
            post_purchase_invoice(bill.invoice_id, self.owner)
        return bill

    def test_an_ordinary_invoice_opens_the_supplier_payment_form_with_the_supplier_and_no_amount(self):
        invoice = self.invoice()
        page = self.detail(invoice)
        self.assertContains(page, "data-purchase-pay")
        self.assertContains(page, "سدّد")
        self.assertContains(self.detail(invoice, lang="en"), "Pay</a>")
        url = page.context["pay_url"]
        self.assertTrue(url.startswith(reverse("purchases:payment_create") + f"?supplier={self.supplier.pk}"))
        form_page = self.client.get(url)
        self.assertEqual(form_page.status_code, 200)
        initial = form_page.context["form"].initial
        self.assertEqual(initial.get("supplier"), str(self.supplier.pk))
        self.assertNotIn("amount", initial)  # remaining_due is fixed at posting: never suggested
        self.assertEqual(form_page.context["due"], D("3500.00"))  # the supplier's balance (500 opening + 3000 bill) is shown by the form itself

    def test_hidden_on_drafts_and_cancelled_invoices(self):
        draft = self.invoice("PI-D", post=False)
        self.assertNotContains(self.detail(draft), "data-purchase-pay")
        posted = self.invoice("PI-C")
        cancel_posted_purchase_invoice(posted.pk, self.owner, "mistake")
        self.assertNotContains(self.detail(posted), "data-purchase-pay")

    def test_hidden_without_the_supplier_payment_permission(self):
        invoice = self.invoice()
        keeper = person(RoleCode.STOCK_KEEPER, "cf4_keeper")  # reads purchase invoices, may not pay suppliers
        other = Client()
        other.force_login(keeper)
        page = self.detail(invoice, client=other)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "data-purchase-pay")
        self.assertEqual(other.get(reverse("purchases:payment_create")).status_code, 403)

    def test_a_subcontractor_bill_opens_its_subcontracts_payment_form_with_the_net_payable(self):
        bill = self.sc_bill("20000")  # retention 10% held: net payable 18,000.00, not the invoice's 20,000.00
        invoice = PurchaseInvoice.objects.get(pk=bill.invoice_id)
        page = self.detail(invoice)
        self.assertContains(page, "data-purchase-pay")
        url = page.context["pay_url"]
        self.assertTrue(url.startswith(reverse("projects:subcontract", args=[self.project.pk, self.subcontract.pk])))
        self.assertIn(f"pay={bill.pk}", url)
        form_page = self.client.get(url)
        self.assertContains(form_page, 'name="amount" value="18000.00"')
        self.assertContains(form_page, "data-sub-pay-prefill")
        self.assertContains(form_page, '<option value="payment" selected>')
        # paying it from that form is the subcontract page's own payment: its «اتدفع من المستخلصات» figure counts it
        cashbox = self.cashbox
        done = self.client.post(url.split("#")[0], {"action": "pay", "kind": "payment", "cashbox": str(cashbox.pk), "amount": "18000.00", "payment_date": TODAY.isoformat(), "lang": "ar"})
        self.assertEqual(done.status_code, 302)
        self.assertEqual(subcontracting.figures(self.subcontract)["paid"], D("18000.00"))
        self.assertEqual(SubcontractPayment.objects.count(), 1)
        self.assertEqual(SupplierPayment.objects.get().amount, D("18000.00"))

    def test_the_subcontract_page_ignores_a_pay_prefill_it_may_not_use(self):
        draft = self.sc_bill("1000", post=False)
        url = reverse("projects:subcontract", args=[self.project.pk, self.subcontract.pk])
        self.assertNotContains(self.client.get(url, {"pay": draft.pk}), "data-sub-pay-prefill")  # a draft bill: nothing to pay yet
        self.assertNotContains(self.client.get(url, {"pay": "abc"}), "data-sub-pay-prefill")
        posted = self.sc_bill("2000")
        engineer_free = person(RoleCode.ACCOUNTANT, "cf4_accountant")  # may pay suppliers
        other = Client()
        other.force_login(engineer_free)
        self.assertContains(other.get(url, {"pay": posted.pk}), 'name="amount" value="1800.00"')
        reader = Client()
        reader.force_login(person(RoleCode.STOCK_KEEPER, "cf4_reader"))
        self.assertNotContains(reader.get(url, {"pay": posted.pk}), "data-sub-pay-prefill")  # may read, may not pay: no form, no prefill

    def test_a_subcontractor_bill_on_a_closed_project_offers_no_link(self):
        bill = self.sc_bill("20000")
        self.project.status = ProjectStatus.DONE
        self.project.save()
        page = self.detail(PurchaseInvoice.objects.get(pk=bill.invoice_id))
        self.assertNotContains(page, "data-purchase-pay")

    # The «سدّد» prefill on a subcontractor bill is the least of: the bill's net, what is still unpaid on the subcontract, and the supplier's balance.
    def open_form(self, bill):
        url = reverse("projects:subcontract", args=[self.project.pk, self.subcontract.pk])
        return self.client.get(url, {"pay": bill.pk})

    def pay(self, amount):
        subcontracting.pay(self.subcontract, self.owner, kind="payment", cashbox=self.cashbox, amount=amount)

    def test_a_partly_paid_bill_prefills_only_the_remainder(self):
        bill = self.sc_bill("20000")  # net payable 18,000.00
        self.pay("10000")
        page = self.open_form(bill)
        self.assertContains(page, 'name="amount" value="8000.00"')
        self.assertContains(page, "data-sub-pay-prefill")
        self.assertContains(page, "الباقي من صافي المستخلص")

    def test_a_fully_paid_bill_prefills_nothing(self):
        bill = self.sc_bill("20000")
        self.pay("18000")
        page = self.open_form(bill)
        self.assertNotContains(page, "data-sub-pay-prefill")
        self.assertNotContains(page, 'name="amount" value="18000.00"')
        self.assertContains(page, 'name="amount" value=""')

    def test_after_a_posted_return_the_prefill_keeps_the_standing_retention(self):
        from parties.services import balance
        from purchases.services import create_purchase_return

        bill = self.sc_bill("20000")
        invoice = PurchaseInvoice.objects.get(pk=bill.invoice_id)
        create_purchase_return("PR-CF4", TODAY, invoice.pk, [{"source_line": invoice.lines.get(), "quantity": D("0.5")}], "نص الأعمال", self.owner)
        owed = balance("supplier", self.subcontract.supplier)
        self.assertEqual(owed, D("10000.00"))  # the bill's 20,000 less the returned half
        page = self.open_form(bill)
        # 10,000 of work stands; 10% of it (1,000) stays held as retention, so 9,000 is payable, not the balance's 10,000.
        self.assertContains(page, 'name="amount" value="9000.00"')
        self.assertNotContains(page, 'name="amount" value="10000.00"')

    def test_a_payment_made_from_the_plain_supplier_screen_also_caps_it(self):
        from purchases.services import record_supplier_payment

        bill = self.sc_bill("20000")
        record_supplier_payment("SP-CF4", TODAY, self.subcontract.supplier, self.cashbox, D("15000"), self.owner)
        # The balance is 5,000, but 2,000 of it is the retention still held: only 3,000 is payable.
        page = self.open_form(bill)
        self.assertContains(page, 'name="amount" value="3000.00"')
        self.assertNotContains(page, 'name="amount" value="5000.00"')
