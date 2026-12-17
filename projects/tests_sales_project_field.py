"""The contracting client (11 Dec 2026): the project is chosen on the sales invoice itself, through the project page's own
link (customer and entity checked there). A draft keeps it when edited and loses it when deleted."""

from decimal import Decimal as D

from django.urls import reverse

from hesba_testing.factories import make_customer, make_item
from projects.models import ProjectInvoice
from projects.tests_contract import TODAY, ContractSetup
from sales.models import SalesInvoice


class _SalesFormSetup(ContractSetup):
    def setUp(self):
        super().setUp()
        self.item = make_item(item_code="SRV", item_name="أعمال إضافية", is_stock_tracked=False)
        self.client.force_login(self.owner)

    def data(self, customer=None, project=None, quantity="1", number=""):
        return {"lang": "ar", "invoice_number": number, "invoice_date": TODAY.isoformat(), "customer": (customer or self.customer).pk,
                "selling_location": self.store.pk, "discount_amount": "0", "tax_amount": "0", "paid_now": "0",
                "project": project.pk if project else "", "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0",
                "lines-0-item": self.item.pk, "lines-0-quantity": quantity, "lines-0-unit_sale_price": "5000"}



class SalesFormProjectTests(_SalesFormSetup):
    def test_the_form_offers_the_project(self):
        self.assertContains(self.client.get(reverse("sales:create")), 'name="project"')

    def test_an_invoice_saved_with_a_project_belongs_to_it(self):
        self.client.post(reverse("sales:create") + "?lang=ar", self.data(project=self.project))
        invoice = SalesInvoice.objects.latest("pk")
        self.assertEqual(ProjectInvoice.objects.get(invoice=invoice).project, self.project)
        self.assertContains(self.client.get(f"/sales/{invoice.pk}/"), "data-invoice-project")

    def test_another_customers_invoice_is_refused_and_nothing_saved(self):
        other = make_customer(customer_code="C-OTHER", name="عميل تاني")
        before = SalesInvoice.objects.count()
        response = self.client.post(reverse("sales:create") + "?lang=ar", self.data(customer=other, project=self.project))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SalesInvoice.objects.count(), before)

    def test_a_draft_keeps_its_project_when_edited_and_loses_it_when_deleted(self):
        self.client.post(reverse("sales:create") + "?lang=ar", self.data(project=self.project))
        draft = SalesInvoice.objects.latest("pk")
        page = self.client.get(f"/sales/{draft.pk}/edit/?lang=ar")
        self.assertEqual(page.context["form"].initial["project"], self.project.pk)
        self.client.post(f"/sales/{draft.pk}/edit/?lang=ar", self.data(project=self.project, quantity="2", number=draft.invoice_number))
        edited = SalesInvoice.objects.get(invoice_number=draft.invoice_number)
        self.assertEqual(edited.total_amount, D("10000.00"))
        self.assertEqual(ProjectInvoice.objects.get(invoice=edited).project, self.project)
        self.client.post(f"/sales/{edited.pk}/delete/", {"lang": "ar"})
        self.assertFalse(SalesInvoice.objects.filter(pk=edited.pk).exists())
        self.assertFalse(ProjectInvoice.objects.filter(invoice_id=edited.pk).exists())

    def test_a_certificates_draft_is_still_held(self):
        certificate = self.certify(concrete="10")
        self.client.post(f"/sales/{certificate.invoice_id}/delete/", {"lang": "ar"})
        self.assertTrue(SalesInvoice.objects.filter(pk=certificate.invoice_id).exists())


class EditPostedProjectInvoiceTests(_SalesFormSetup):
    """The client's own setup: contracting, VAT on, an invoice on a project, edited by the owner after posting."""

    def setUp(self):
        super().setUp()
        from settings_core.models import ClientProfile
        from settings_core.capabilities import set_capability_enabled

        set_capability_enabled(ClientProfile.get_active(), "vat", True, user=self.owner)
        from hesba_testing.factories import open_test_shift

        open_test_shift(self.owner)

    def test_the_owner_edits_a_posted_project_invoice_and_it_stays_on_the_project(self):
        from sales.drafts import posted_edit_problems
        from sales.forms import SalesLineFormSet
        from sales.services import post_sales_invoice

        data = self.data(project=self.project)
        data.pop("tax_amount")
        self.client.post(reverse("sales:create") + "?lang=ar", data)
        old = SalesInvoice.objects.latest("pk")
        post_sales_invoice(old.pk, self.owner)
        old.refresh_from_db()
        self.assertEqual(posted_edit_problems(old, SalesLineFormSet.max_num), [])
        self.assertContains(self.client.get(f"/sales/{old.pk}/"), "data-edit-posted")
        data = self.data(project=self.project, quantity="2")
        data.pop("tax_amount")
        self.client.post(f"/sales/{old.pk}/edit-posted/?lang=ar", data)
        new = SalesInvoice.objects.latest("pk")
        old.refresh_from_db()
        self.assertEqual((old.status, new.status), ("cancelled", "posted"))
        self.assertGreater(new.tax_amount, 0)
        self.assertEqual(ProjectInvoice.objects.get(invoice=new).project, self.project)
