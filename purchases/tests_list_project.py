"""The «المشروع» column on «فواتير الشراء»: read from the existing project link, only while the projects module is on."""

from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from hesba_testing.factories import make_cashbox, make_customer, make_item, make_location, make_seeded_role, make_supplier, make_user, make_user_profile
from permissions.models import RoleCode
from projects import costs, services
from projects.models import CostHeading
from purchases.models import PurchaseInvoice
from purchases.services import create_purchase_draft, post_purchase_invoice
from reports.tests_dashboard import prepared_client

TODAY = timezone.localdate()
MODULES = "customers,suppliers,items_services,sales_operations,purchases,cashboxes,reports,inventory,expenses,projects"


def person(role_code, username):
    user = make_user(username=username)
    make_user_profile(user=user, role=make_seeded_role(role_code))
    return user


class PurchasesListProjectTests(TestCase):
    def setUp(self):
        prepared_client(activity="contracting", sub_activity="general", modules=MODULES)
        self.owner = person(RoleCode.OWNER, "plp_owner")
        self.store = make_location(location_code="STORE", is_default=True)
        make_cashbox(cashbox_code="MAIN", is_default=True)
        self.project = services.save_project({"name": "عمارة النور", "customer": make_customer(customer_code="C-OWNER", name="شركة النور")}, self.owner)
        self.supplier = make_supplier(supplier_code="S-1", name="معدات الدلتا")
        self.service = make_item(item_code="RENT", item_name="إيجار ونش", is_stock_tracked=False)
        self.client.force_login(self.owner)

    def invoice(self, number):
        draft = create_purchase_draft({"invoice_number": number, "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store},
                                      [{"item": self.service, "quantity": D("1"), "unit_purchase_price": D("3000")}], self.owner)
        post_purchase_invoice(draft.pk, self.owner)
        return PurchaseInvoice.objects.get(pk=draft.pk)

    def page(self):
        return self.client.get(reverse("purchases:list"))

    def test_a_linked_bill_and_a_subcontractor_bill_show_their_project_and_others_stay_empty(self):
        linked = self.invoice("PI-LINKED")
        costs.link_purchase(self.project, linked, self.owner, heading=CostHeading.EQUIPMENT)
        self.invoice("PI-FREE")
        sub = costs.save_subcontract(self.project, self.owner, {"supplier": self.supplier, "scope": "مباني", "value": "60000", "retention_rate": "10"})
        bill = costs.bill_subcontract(sub, self.owner, amount="20000", description="مستخلص 1")
        page = self.page()
        self.assertContains(page, "<th>المشروع</th>", html=True)
        rows = {row.invoice_number: row for row in page.context["page"].object_list}
        label = f"{self.project.code}</bdi> · {self.project.name}"
        html = page.content.decode()
        self.assertEqual(html.count(label), 2)  # the linked service bill and the SC bill
        self.assertContains(page, reverse("projects:detail", args=[self.project.pk]))
        self.assertEqual(rows[bill.invoice.invoice_number].project_purchase.project, self.project)
        free_row = html[html.index("PI-FREE"):]
        free_row = free_row[:free_row.index("</tr>")]
        self.assertNotIn(self.project.name, free_row)
        self.assertIn("data-purchase-project>—</td>", free_row)

    def test_the_column_is_hidden_when_the_projects_module_is_off(self):
        costs.link_purchase(self.project, self.invoice("PI-LINKED"), self.owner, heading=CostHeading.EQUIPMENT)
        from settings_core.models import FeatureFlag
        from settings_core.setup_services import module_flag_code

        FeatureFlag.objects.filter(code=module_flag_code("projects")).update(enabled=False)
        page = self.page()
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "<th>المشروع</th>", html=True)
        self.assertNotContains(page, "data-purchase-project")
        self.assertNotContains(page, self.project.name)

    def test_the_query_count_does_not_grow_with_the_rows(self):
        costs.link_purchase(self.project, self.invoice("PI-1"), self.owner, heading=CostHeading.EQUIPMENT)
        self.page()  # warm caches (profile, permissions)
        first = self.count_queries()
        for number in ("PI-2", "PI-3", "PI-4"):
            self.invoice(number)
        costs.link_purchase(self.project, self.invoice("PI-5"), self.owner, heading=CostHeading.OTHER)
        self.assertEqual(self.page().context["page"].paginator.count, 5)
        self.assertEqual(self.count_queries(), first)

    def count_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as captured:
            self.page()
        return len(captured)


class ProjectLinkPhoneTests(TestCase):
    def test_the_project_link_sits_above_the_rows_title_overlay_on_a_phone(self):
        from django.contrib.staticfiles import finders

        with open(finders.find("hesba/css/lists.css"), encoding="utf-8") as handle:
            css = handle.read()
        # the title link's ::after covers the whole row; a link in the meta line (the project) is lifted above it, as action cells are
        self.assertIn('table[data-list-rows] td[data-row="title"] a::after{content:"";position:absolute;inset:0}', css)
        self.assertIn('table[data-list-rows] td[data-row="meta"][data-purchase-project] a{position:relative;z-index:1;color:var(--hs-teal-deep)}', css)
