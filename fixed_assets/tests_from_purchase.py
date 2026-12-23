"""HG-159: the figures of the asset dialog on a purchase invoice. Nothing is saved here. Synthetic data, explicit amounts."""

import json
from datetime import date
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.urls import reverse

from audit.models import AuditLog
from hesba_testing.factories import make_item, make_supplier
from permissions.models import RoleCode
from projects.tests_contract import TODAY, ContractSetup, person
from purchases.models import PurchaseInvoice
from purchases.services import _purchase_line_allocations
from settings_core.capabilities import set_capability_enabled
from taxes.services import create_purchase_draft_with_tax

from .from_purchase import line_costs, plan, save_config
from .models import FixedAsset

URL = "fixed_assets:purchase_preview"
DATA = {"name": "خلاطة", "in_service_on": "2026-01-15", "life": "12", "life_unit": "months", "salvage_value": "0"}


class FakeProject:
    pk, code, name = 7, "P-7", "مشروع"


class PlanTests(SimpleTestCase):
    def go(self, cost="12000", quantity=1, **data):
        return plan(D(cost), D(quantity), {**DATA, **data}, projects=[FakeProject()])

    def test_the_example_twelve_thousand_over_twelve_months(self):
        result = self.go()
        self.assertEqual((result["monthly"], result["total"], result["months"]), (D("1000.00"), D("12000.00"), 12))
        self.assertEqual([result["schedule"][at]["month"] for at in (0, -1)], [date(2026, 1, 1), date(2026, 12, 1)])
        self.assertEqual(result["schedule"][-1]["book_value"], D("0.00"))
        self.assertIsNone(result["project"])

    def test_the_salvage_value_is_not_depreciated_and_years_are_twelve_months(self):
        result = self.go(salvage_value="2,000", life="2", life_unit="years")
        self.assertEqual((result["months"], result["monthly"], result["total"]), (24, D("416.66"), D("10000.00")))
        self.assertEqual(result["schedule"][-1]["book_value"], D("2000.00"))

    def test_units_are_separate_assets_that_add_back_to_the_line(self):
        result = self.go(cost="1000", quantity=3, tags=["A", "", "C"])
        self.assertEqual([(unit["cost"], unit["tag"]) for unit in result["units"]], [(D("333.33"), "A"), (D("333.33"), ""), (D("333.34"), "C")])
        self.assertEqual((result["cost"], result["total"]), (D("1000"), D("1000.00")))

    def test_the_project_carries_its_months_and_its_share_never_the_price(self):
        whole = self.go(project="7", project_from="2026-03-10", project_to="2026-05-20")["project"]  # 22 of 31 days, April, 20 of 31
        self.assertEqual((whole["months"], whole["total"], whole["rest"]), (3, D("2354.84"), D("9645.16")))
        full = self.go(project="7", project_from="2026-03-01", project_to="2026-05-31", project_share="50")["project"]
        self.assertEqual((full["total"], full["rest"]), (D("1500.00"), D("10500.00")))
        open_end = self.go(project="7", project_from="2026-11-01")["project"]
        self.assertEqual((open_end["months"], open_end["total"]), (2, D("2000.00")))
        outside = self.go(project="7", project_from="2030-01-01")
        self.assertEqual(outside["project"]["total"], 0)
        self.assertEqual(len(outside["warnings"]), 1)

    def test_what_is_refused(self):
        bad = ({"name": " "}, {"life": "0"}, {"life": "1.5"}, {"life": "601"}, {"life": "x"}, {"life": "NaN"}, {"salvage_value": "12000"}, {"salvage_value": "-1"},
               {"in_service_on": ""}, {"in_service_on": "2026-13-01"}, {"project": "8", "project_from": "2026-01-01"}, {"project": "7"},
               {"project": "7", "project_from": "2026-05-01", "project_to": "2026-04-01"}, {"project": "7", "project_from": "2026-05-01", "project_share": "101"})
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                self.go(**data)
        for quantity in ("1.5", "0", "101"):
            with self.subTest(quantity=quantity), self.assertRaises(ValidationError):
                self.go(quantity=quantity)


class PreviewTests(ContractSetup):
    def setUp(self):
        super().setUp()
        set_capability_enabled(self.profile, "fixed_assets", True, user=self.owner)
        save_config(self.owner, approver="writer")
        self.supplier = make_supplier(supplier_code="S-1", name="مورد تجريبي")
        self.mixer = make_item(item_code="MIX", item_name="خلاطة")
        self.cement = make_item(item_code="CEM", item_name="أسمنت")
        self.client.force_login(self.owner)

    def body(self, *lines, asset=None, line=0, **header):
        data = {"lang": "ar", "invoice_number": "PI-A", "invoice_date": TODAY.isoformat(), "supplier": self.supplier.pk, "receiving_location": self.store.pk,
                "discount_amount": "0", "tax_amount": "0", "paid_now": "0", "lines-TOTAL_FORMS": len(lines), "lines-INITIAL_FORMS": 0, "lines-MAX_NUM_FORMS": 20, "lines-MIN_NUM_FORMS": 0,
                "line": line, **header}
        for number, (item, quantity, price, discount) in enumerate(lines):
            data.update({f"lines-{number}-item": item.pk, f"lines-{number}-quantity": quantity, f"lines-{number}-unit_purchase_price": price, f"lines-{number}-line_discount_amount": discount})
        if asset is not None:
            data["asset"] = json.dumps({**DATA, "in_service_on": TODAY.isoformat(), **asset})
        return data

    def ask(self, *lines, asset=None, **kwargs):
        return self.client.post(reverse(URL), self.body(*lines, asset=asset or {}, **kwargs)).json()

    def counts(self):
        return PurchaseInvoice.objects.count(), FixedAsset.objects.count(), AuditLog.objects.count()

    def test_the_cost_is_pulled_from_the_line_after_every_discount(self):
        before = self.counts()
        answer = self.ask((self.mixer, 2, "6500", "1000"), (self.cement, 10, "80", "0"), discount_amount="1280")  # 12,000 + 800; a tenth off all
        self.assertEqual((answer["ok"], answer["cost"], answer["monthly"]), (True, "10,800.00", "900.00"))
        self.assertEqual([unit["cost"] for unit in answer["units"]], ["5,400.00", "5,400.00"])
        self.assertEqual(self.counts(), before)

    def test_the_cost_is_the_one_posting_uses_with_vat_and_without(self):
        def same(number, tax_amount):
            lines = [{"item": self.mixer, "quantity": D("3"), "unit_purchase_price": D("333.33"), "line_discount_amount": D("1.11")},
                     {"item": self.cement, "quantity": D("7"), "unit_purchase_price": D("13.37")}]
            header = {"invoice_number": f"PI-{number}", "invoice_date": TODAY, "supplier": self.supplier, "receiving_location": self.store,
                      "discount_amount": D("50.01"), "tax_amount": tax_amount}
            invoice = create_purchase_draft_with_tax(header, lines, self.owner)
            saved = list(invoice.lines.order_by("line_number"))
            theirs = _purchase_line_allocations(invoice, saved)
            self.assertEqual(line_costs(lines, discount=D("50.01"), tax_amount=tax_amount), [theirs[line.pk] for line in saved])

        same(1, D("0"))
        same(2, D("14.01"))  # typed by a shop that recovers no VAT: part of the cost
        set_capability_enabled(self.profile, "vat", True, user=self.owner)
        same(3, D("0"))
        answer = self.ask((self.mixer, 1, "12000", "0"))
        self.assertEqual((answer["cost"], answer["monthly"]), ("12,000.00", "1,000.00"))  # the recovered VAT is not in it
        page = self.body((self.mixer, 1, "12000", "0"), asset={})  # with VAT on, the real page has no tax box to send
        del page["tax_amount"]
        self.assertEqual(self.client.post(reverse(URL), page).json().get("cost"), "12,000.00")

    def test_the_project_is_one_of_the_open_ones(self):
        save_config(self.owner, approver="writer", basis="months")
        good = self.ask((self.mixer, 1, "12000", "0"), asset={"project": str(self.project.pk), "project_from": TODAY.isoformat(), "project_share": "25"})
        self.assertEqual((good["project"]["total"], good["project"]["rest"]), ("3,000.00", "9,000.00"))
        self.assertFalse(self.ask((self.mixer, 1, "12000", "0"), asset={"project": "999999", "project_from": TODAY.isoformat()})["ok"])

    def test_unfinished_lines_and_broken_input_get_a_plain_answer(self):
        self.assertFalse(self.ask((self.mixer, "", "12000", "0"))["ok"])
        self.assertFalse(self.ask((self.mixer, 1, "100", "0"), line=5)["ok"])
        self.assertFalse(self.ask((self.mixer, 1, "100", "0"), discount_amount="500")["ok"])
        for raw in ("[", "[]", '{"name": 5}'):
            data = self.body((self.mixer, 1, "100", "0"))
            data["asset"] = raw
            response = self.client.post(reverse(URL), data)
            self.assertEqual((response.status_code, response.json()["ok"]), (200, False))

    def test_an_asset_line_without_its_details_is_not_saved(self):
        before = self.counts()
        data = self.body((self.mixer, 1, "12000", "0"))
        data["lines-0-asset_treatment"] = "asset"
        self.assertContains(self.client.post(reverse("purchases:create"), data), "كمّلها للسطر ده")
        self.assertEqual(self.counts(), before)

    def test_an_ordinary_line_is_saved_as_before(self):
        data = self.body((self.cement, 2, "80", "0"))
        data["lines-0-asset_treatment"] = "consumable"
        self.assertEqual(self.client.post(reverse("purchases:create"), data).status_code, 302)
        self.assertEqual(PurchaseInvoice.objects.get().total_amount, D("160.00"))
        self.assertEqual(FixedAsset.objects.count(), 0)

    def test_empty_rows_do_not_stop_an_ordinary_invoice(self):
        data = self.body((self.cement, 2, "80", "0"))
        data["lines-TOTAL_FORMS"] = 3
        for number in range(3):
            data[f"lines-{number}-asset_treatment"] = "consumable"
            data[f"lines-{number}-asset_plan"] = ""
            data.setdefault(f"lines-{number}-item", "")
            data.setdefault(f"lines-{number}-line_discount_amount", "0")
        self.assertEqual(self.client.post(reverse("purchases:create"), data).status_code, 302)
        self.assertEqual(PurchaseInvoice.objects.get().lines.count(), 1)

    def test_a_stock_item_is_said_to_stay_out_of_stock(self):
        self.assertEqual(len(self.ask((self.mixer, 1, "12000", "0"))["warnings"]), 1)
        self.mixer.is_stock_tracked = False
        self.mixer.save()
        self.assertEqual(self.ask((self.mixer, 1, "12000", "0"))["warnings"], [])

    def test_whoever_writes_purchases_sees_it_and_nobody_else(self):
        for role, writes in ((RoleCode.ACCOUNTANT, False), (RoleCode.MANAGER, True), (RoleCode.STOCK_KEEPER, True), (RoleCode.CASHIER, False)):
            with self.subTest(role=role):
                self.client.force_login(person(role, f"pa_{role}"))
                page = self.client.get(reverse("purchases:create"))
                self.assertEqual((page.status_code, "data-asset-dialog" in page.content.decode()), (200 if writes else 403, writes))
                self.assertEqual(self.client.post(reverse(URL), self.body((self.mixer, 1, "100", "0"), asset={})).status_code, 200 if writes else 403)

    def test_the_dialog_speaks_both_languages(self):
        self.assertContains(self.client.get(reverse("purchases:create")), "بيانات الأصل والإهلاك")
        self.assertContains(self.client.get(reverse("purchases:create"), {"lang": "en"}), "Fixed asset and depreciation")
