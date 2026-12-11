"""The contracting client (11 Dec 2026): the owner corrects a posted service purchase that is a project cost, with VAT on.

The corrected invoice keeps the project and its heading; the project's cost and the ledger count the corrected amount only.
"""

from decimal import Decimal as D

from django.urls import reverse

from hesba_testing.factories import make_item, make_supplier
from projects import costs, services
from projects.models import CostHeading, ProjectPurchase
from projects.tests_contract import TODAY, ContractSetup, ledger_ok
from purchases.models import PurchaseInvoice


class EditPostedProjectPurchaseTests(ContractSetup):
    def setUp(self):
        super().setUp()
        from settings_core.capabilities import set_capability_enabled
        from settings_core.models import ClientProfile

        set_capability_enabled(ClientProfile.get_active(), "vat", True, user=self.owner)
        self.supplier = make_supplier(supplier_code="S-PRJE", name="معدات الدلتا")
        self.service = make_item(item_code="RENT-E", item_name="إيجار ونش", is_stock_tracked=False)
        self.client.force_login(self.owner)

    def data(self, price, **extra):
        return {"invoice_number": "", "invoice_date": TODAY.isoformat(), "supplier": str(self.supplier.pk), "receiving_location": str(self.store.pk),
                "discount_amount": "0", "paid_now": "0", "notes": "", "lang": "ar", "project": str(self.project.pk),
                "project_heading": CostHeading.EQUIPMENT, "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0",
                "lines-MAX_NUM_FORMS": "1000", "lines-0-item": str(self.service.pk), "lines-0-quantity": "1", "lines-0-unit_purchase_price": price,
                "lines-0-line_discount_amount": "0", **extra}

    def test_the_corrected_invoice_keeps_the_project_and_counts_only_once(self):
        self.assertEqual(self.client.post(reverse("purchases:create"), self.data("3000", then="post")).status_code, 302)
        invoice = PurchaseInvoice.objects.get()
        self.assertEqual((invoice.status, costs.actual_by_heading(self.project)[CostHeading.EQUIPMENT]), ("posted", D("3000.00")))

        form = self.client.get(f"/purchases/{invoice.pk}/edit-posted/?lang=ar")
        self.assertEqual(form.status_code, 200)
        initial = form.context["form"].initial
        self.assertEqual((initial["project"], initial["project_heading"]), (self.project.pk, CostHeading.EQUIPMENT))
        self.assertNotIn("tax_amount", form.context["form"].fields)

        response = self.client.post(f"/purchases/{invoice.pk}/edit-posted/?lang=ar", self.data("2500"))
        self.assertEqual(response.status_code, 302)
        corrected = PurchaseInvoice.objects.exclude(pk=invoice.pk).get()
        invoice.refresh_from_db()
        self.assertEqual((invoice.status, corrected.status), ("cancelled", "posted"))
        link = ProjectPurchase.objects.get(invoice=corrected)
        self.assertEqual((link.project, link.heading), (self.project, CostHeading.EQUIPMENT))
        self.assertEqual(costs.actual_by_heading(self.project)[CostHeading.EQUIPMENT], D("2500.00"))
        self.assertEqual(services.summary(self.project)["purchases"], D("2500.00"))
        ledger_ok(self)
