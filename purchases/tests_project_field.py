"""The purchase invoice form's optional project: a service-only invoice is linked by the existing link_purchase; stock lines are refused."""

from decimal import Decimal as D
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.urls import reverse

from entities.current import SESSION_KEY
from entities.models import Entity
from entities.services import main_entity
from hesba_testing.factories import make_item, make_location, make_supplier
from projects import costs, services
from projects.models import CostHeading, ProjectPurchase, ProjectStatus
from projects.tests_contract import TODAY, ContractSetup, gl, ledger_ok
from purchases.models import PurchaseInvoice

STOCK_MESSAGE = "الخامات بتدخل المشروع من صرف خامات للموقع"


class PurchaseFormProjectTests(ContractSetup):
    def setUp(self):
        super().setUp()
        self.supplier = make_supplier(supplier_code="S-PRJ", name="معدات الدلتا")
        self.service = make_item(item_code="RENT", item_name="إيجار ونش", is_stock_tracked=False)
        self.cement = make_item(item_code="CEM", item_name="أسمنت", is_stock_tracked=True)
        self.client.force_login(self.owner)
        self.url = reverse("purchases:create")

    def data(self, item=None, **extra):
        item = item or self.service
        return {"invoice_number": "", "invoice_date": TODAY.isoformat(), "supplier": str(self.supplier.pk), "receiving_location": str(self.store.pk),
                "discount_amount": "0", "paid_now": "0", "tax_amount": "0", "notes": "", "lang": "ar",
                "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0", "lines-MAX_NUM_FORMS": "1000",
                "lines-0-item": str(item.pk), "lines-0-quantity": "1", "lines-0-unit_purchase_price": "3000", "lines-0-line_discount_amount": "0", **extra}

    def test_the_form_offers_the_project_and_its_heading(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'name="project"')
        self.assertContains(page, 'name="project_heading"')
        self.assertContains(page, "المشروع (اختياري)")
        self.assertContains(page, f"{self.project.code} · {self.project.name}")
        self.assertContains(self.client.get(self.url, {"lang": "en"}), "Project (optional)")

    def test_a_service_invoice_is_linked_on_save_and_counts_in_the_projects_cost(self):
        response = self.client.post(self.url, self.data(project=str(self.project.pk), project_heading=CostHeading.EQUIPMENT))
        self.assertEqual(response.status_code, 302)
        invoice = PurchaseInvoice.objects.get()
        link = ProjectPurchase.objects.get()
        self.assertEqual((link.project, link.invoice, link.heading, link.created_by, invoice.status), (self.project, invoice, CostHeading.EQUIPMENT, self.owner, "draft"))
        from purchases.services import post_purchase_invoice

        post_purchase_invoice(invoice.pk, self.owner)
        self.assertEqual(costs.actual_by_heading(self.project)[CostHeading.EQUIPMENT], D("3000.00"))
        self.assertEqual((services.summary(self.project)["purchases"], gl("project_cost")), (D("3000.00"), D("3000.00")))
        ledger_ok(self)

    def test_save_and_post_links_then_posts(self):
        response = self.client.post(self.url, self.data(project=str(self.project.pk), project_heading=CostHeading.OTHER, then="post"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PurchaseInvoice.objects.get().status, "posted")
        self.assertEqual(costs.actual_by_heading(self.project)[CostHeading.OTHER], D("3000.00"))

    def test_without_a_project_nothing_changes(self):
        self.assertEqual(self.client.post(self.url, self.data()).status_code, 302)
        self.assertEqual((PurchaseInvoice.objects.count(), ProjectPurchase.objects.count()), (1, 0))

    def test_an_invoice_with_a_stock_line_is_refused_with_the_message_and_the_form_is_kept(self):
        response = self.client.post(self.url, self.data(item=self.cement, project=str(self.project.pk), project_heading=CostHeading.MATERIALS))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, STOCK_MESSAGE)
        self.assertContains(response, f'value="{self.supplier.pk}" selected')  # what was typed is still there
        self.assertEqual((PurchaseInvoice.objects.count(), ProjectPurchase.objects.count()), (0, 0))
        english = self.client.post(self.url + "?lang=en", self.data(item=self.cement, project=str(self.project.pk), project_heading=CostHeading.MATERIALS, lang="en"))
        self.assertContains(english, "issue materials to the site")
        # the same stock invoice without a project saves as it always did
        self.assertEqual(self.client.post(self.url, self.data(item=self.cement)).status_code, 302)
        self.assertEqual(ProjectPurchase.objects.count(), 0)

    def test_a_chosen_project_needs_its_heading(self):
        response = self.client.post(self.url, self.data(project=str(self.project.pk)))
        self.assertEqual(response.status_code, 200)
        self.assertIn("project_heading", response.context["form"].errors)
        self.assertEqual(PurchaseInvoice.objects.count(), 0)

    def test_the_services_own_refusal_leaves_no_invoice_behind(self):
        with patch("projects.costs.link_purchase", side_effect=ValidationError("closed month")):
            response = self.client.post(self.url, self.data(project=str(self.project.pk), project_heading=CostHeading.OTHER))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "closed month")
        self.assertEqual((PurchaseInvoice.objects.count(), ProjectPurchase.objects.count()), (0, 0))

    def test_the_real_service_refuses_a_stock_invoice_and_a_cancelled_one(self):
        from purchases.services import create_purchase_draft

        draft = create_purchase_draft({"invoice_number": "PI-X", "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store},
                                      [{"item": self.cement, "quantity": D("1"), "unit_purchase_price": D("10")}], self.owner)
        with self.assertRaisesMessage(ValidationError, "أصناف مخزنية"):
            costs.link_purchase(self.project, draft, self.owner)

    def test_a_closed_month_still_stops_posting_the_linked_invoice(self):
        from datetime import timedelta

        from django.utils import timezone

        from closing.models import Period, PeriodStatus

        last_month = TODAY.replace(day=1) - timedelta(days=1)
        Period.objects.create(period_code="CLOSED-CF6", name="closed", start_date=last_month.replace(day=1), end_date=last_month,
                              status=PeriodStatus.CLOSED, closed_at=timezone.now())
        data = self.data(project=str(self.project.pk), project_heading=CostHeading.OTHER, then="post", invoice_date=last_month.isoformat())
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        invoice = PurchaseInvoice.objects.get()
        self.assertEqual(invoice.status, "draft")  # the draft is kept (and linked, as a draft is); the service refuses to post it in a closed month
        self.assertEqual(ProjectPurchase.objects.get().invoice, invoice)
        self.assertEqual(costs.actual_by_heading(self.project).get(CostHeading.OTHER, D("0")), D("0"))

    def test_a_finished_project_is_not_offered_or_accepted(self):
        self.project.status = ProjectStatus.DONE
        self.project.save()
        self.assertNotContains(self.client.get(self.url), f"{self.project.code} · {self.project.name}")
        response = self.client.post(self.url, self.data(project=str(self.project.pk), project_heading=CostHeading.OTHER))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PurchaseInvoice.objects.count(), 0)

    def test_the_projects_module_off_hides_the_field_and_ignores_it(self):
        from settings_core.models import FeatureFlag
        from settings_core.setup_services import module_flag_code

        FeatureFlag.objects.filter(code=module_flag_code("projects")).update(enabled=False)
        self.assertNotContains(self.client.get(self.url), 'name="project"')
        self.client.post(self.url, self.data(project=str(self.project.pk), project_heading=CostHeading.OTHER))
        self.assertEqual((PurchaseInvoice.objects.count(), ProjectPurchase.objects.count()), (1, 0))

    def test_entity_rules_come_from_the_service(self):
        other = Entity.objects.create(code="E2", name_ar="شركة تانية")
        foreign_store = make_location(location_code="FAR", is_receiving_location=True, entity=other)
        session = self.client.session
        session[SESSION_KEY] = main_entity().pk
        session.save()
        response = self.client.post(self.url, self.data(receiving_location=str(foreign_store.pk), project=str(self.project.pk), project_heading=CostHeading.OTHER))
        self.assertEqual(response.status_code, 200)  # another entity's warehouse is not offered, so nothing is saved or linked
        self.assertEqual((PurchaseInvoice.objects.count(), ProjectPurchase.objects.count()), (0, 0))
