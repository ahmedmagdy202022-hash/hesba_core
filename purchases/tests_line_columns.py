"""The saved purchase invoice shows each line's category, project and store. Display only. Synthetic data."""

import re
from decimal import Decimal as D

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from audit.models import AuditLog
from entities.models import Entity, EntityMembership
from entities.services import main_entity
from fixed_assets.tests_bought_assets import START, BoughtSetup
from hesba_testing.factories import make_item, make_location
from inventory.models import StockMovement
from master_data.models import Category
from permissions.models import RoleCode
from projects import costs
from projects.delivery import link as mark_delivery, post_with_delivery
from projects.models import CostHeading
from projects.tests_contract import ledger_ok, person
from purchases.models import PurchaseInvoice, SupplierLedgerEntry
from purchases.services import cancel_posted_purchase_invoice, create_purchase_draft, post_purchase_invoice
from settings_core.models import FeatureFlag
from settings_core.setup_services import module_flag_code

HEAD = {"ar": ["#", "الصنف", "التصنيف", "الكمية", "سعر الوحدة", "الخصم", "إجمالي السطر", "المشروع", "المخزن"],
        "en": ["#", "Item", "Category", "Quantity", "Unit price", "Discount", "Line total", "Project", "Store"]}


class LineColumnsTests(BoughtSetup):
    def setUp(self):
        super().setUp()
        self.materials = Category.objects.create(category_code="C-MAT", name_ar="خامات", name_en="Materials")
        self.cement.category = self.materials
        self.cement.save()
        self.hire = make_item(item_code="HIRE", item_name="إيجار ونش", is_stock_tracked=False)

    def make(self, number, *lines, store=None):
        return create_purchase_draft({"invoice_number": number, "invoice_date": START, "supplier": self.supplier, "receiving_location": store or self.store},
                                     [{"item": item, "quantity": D(quantity), "unit_purchase_price": D(price)} for item, quantity, price in lines], self.owner)

    def table(self, invoice, lang="ar", client=None):
        """(the headings, the rows) of the lines table, as text."""

        page = (client or self.client).get(reverse("purchases:detail", args=[invoice.pk]), {"lang": lang})
        self.assertEqual(page.status_code, 200)
        html = re.search(r"<table[^>]*data-invoice-lines.*?</table>", page.content.decode(), re.S)[0]
        cells = lambda tag, part: [" ".join(re.sub(r"<[^>]+>", " ", cell).split()) for cell in re.findall(rf"<{tag}[ >](.*?)</{tag}>", part.replace(f"<{tag}>", f"<{tag} >"), re.S)]
        clean = lambda values: [value.split(">", 1)[-1].strip() for value in values]
        return clean(cells("th", html)), [clean(cells("td", row)) for row in re.findall(r"<tr>(.*?)</tr>", html.split("<tbody>")[1], re.S)]

    def test_materials_sent_to_a_site_show_all_three_in_both_languages_whatever_the_status(self):
        invoice = self.make("PI-1", (self.cement, 10, "80"))
        mark_delivery(self.project, invoice, self.owner)
        want = {"ar": ["1", "أسمنت CEM", "خامات", "10", "80.00", "0.00", "800.00", self.project.name, str(self.store)]}
        want["en"] = [*want["ar"][:2], "Materials", *want["ar"][3:]]
        for lang in ("ar", "en"):
            self.assertEqual(self.table(invoice, lang), (HEAD[lang], [want[lang]]))  # a draft
        post_with_delivery(invoice.pk, self.owner)
        for lang in ("ar", "en"):
            self.assertEqual(self.table(invoice, lang), (HEAD[lang], [want[lang]]))

    def test_a_service_line_has_the_invoices_project_and_no_store(self):
        invoice = self.make("PI-1", (self.hire, 1, "3000"))
        post_purchase_invoice(invoice.pk, self.owner)
        costs.link_purchase(self.project, invoice, self.owner, heading=CostHeading.EQUIPMENT)
        head, rows = self.table(invoice)
        self.assertEqual(head, [name for name in HEAD["ar"] if name not in ("التصنيف", "المخزن")])  # nothing on it has either
        self.assertEqual(rows[0][-1], self.project.name)

    def test_an_invoice_with_no_project_or_category_gains_only_the_store(self):
        head, rows = self.table(self.make("PI-1", (self.mixer, 1, "50")))
        self.assertEqual(head, [name for name in HEAD["ar"] if name not in ("التصنيف", "المشروع")])
        self.assertEqual(rows[0][-1], str(self.store))

    def test_an_asset_line_shows_its_own_project_as_depreciation_only_beside_ordinary_lines(self):
        plan = self.plan(project=str(self.project.pk), project_from=START.isoformat(), project_share="50")
        invoice = self.bought((self.mixer, 1, "12000", plan), (self.cement, 10, "80", None))
        for lang, note in (("ar", "الإهلاك بس"), ("en", "depreciation only")):
            head, (asset, stock) = self.table(invoice, lang)
            self.assertEqual(head, HEAD[lang])
            self.assertEqual((asset[2], asset[-2:]), ("—", [f"{self.project.name} {note}", "—"]))
            self.assertEqual(stock[-2:], ["—", str(self.store)])

    def test_no_project_name_while_the_projects_module_is_off(self):
        invoice = self.make("PI-1", (self.cement, 1, "80"))
        mark_delivery(self.project, invoice, self.owner)
        FeatureFlag.objects.update_or_create(code=module_flag_code("projects"), defaults={"enabled": False})
        self.assertNotIn("المشروع", self.table(invoice)[0])

    def test_names_are_text_not_html(self):
        self.materials.name_ar = "<b>x</b>"
        self.materials.save()
        page = self.client.get(reverse("purchases:detail", args=[self.make("PI-1", (self.cement, 1, "80")).pk]))
        self.assertContains(page, "&lt;b&gt;x&lt;/b&gt;")

    def test_each_entity_opens_only_its_own_invoice_and_sees_only_its_own_store(self):
        branch = Entity.objects.create(code="BR", name_ar="فرع تجريبي")
        there = make_location(location_code="BR-1", name_ar="مخزن الفرع", entity=branch, is_receiving_location=True)
        mine, theirs = self.make("PI-MAIN", (self.cement, 1, "80")), self.make("PI-BR", (self.cement, 1, "80"), store=there)
        for entity, own, other, store, foreign in ((main_entity(), mine, theirs, self.store, there), (branch, theirs, mine, there, self.store)):
            user = person(RoleCode.MANAGER, f"lc_{entity.code}")
            EntityMembership.objects.filter(user=user).delete()
            EntityMembership.objects.create(user=user, entity=entity)
            self.client.force_login(user)
            self.assertEqual(self.table(own)[1][0][-1], str(store))
            self.assertNotContains(self.client.get(reverse("purchases:detail", args=[own.pk])), str(foreign))
            self.assertEqual(self.client.get(reverse("purchases:detail", args=[other.pk])).status_code, 404)

    def test_opening_it_writes_nothing_and_figures_stay(self):
        invoice = self.make("PI-1", (self.cement, 5, "100"))
        post_purchase_invoice(invoice.pk, self.owner)
        state = lambda: (PurchaseInvoice.objects.values().get(pk=invoice.pk), StockMovement.objects.count(), SupplierLedgerEntry.objects.count(), AuditLog.objects.count())
        before = state()
        self.table(invoice)
        self.assertEqual(state(), before)
        ledger_ok(self)
        cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")
        self.assertEqual(self.table(invoice)[1][0][2], "خامات")

    def test_a_category_adds_no_query_per_line(self):
        def cost(invoice):
            url = reverse("purchases:detail", args=[invoice.pk])
            self.client.get(url)
            with CaptureQueriesContext(connection) as queries:
                self.client.get(url)
            return sum("master_data_category" in query["sql"] or "purchaseassetline" in query["sql"] for query in queries)

        self.assertEqual(cost(self.make("PI-1", (self.cement, 1, "1"))), cost(self.make("PI-9", *[(self.cement, 1, "1")] * 9)))
