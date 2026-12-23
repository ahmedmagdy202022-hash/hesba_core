"""HG-159: a fixed asset bought on a purchase invoice, from the draft to the ledger. Synthetic data, explicit amounts."""

import json
import threading
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from cashboxes.models import CashboxOperation
from closing.models import Period, PeriodStatus
from entities.models import Entity
from hesba_testing.factories import make_item, make_location, make_supplier
from inventory.models import StockMovement
from ledger.reports import control_balance, trial_balance
from ledger.statements import cash_flow, income_statement
from permissions.models import Permission, Role, RoleCode, RolePermission
from projects import services as project_services
from projects.costs import actual_by_heading, link_purchase
from projects.models import CostHeading
from projects.tests_contract import ContractSetup, ledger_ok, person
from purchases.models import PurchaseInvoice, PurchaseReturn, SupplierLedgerEntry
from purchases.services import cancel_posted_purchase_invoice, cancel_purchase_return, create_purchase_return, post_purchase_invoice
from reports.purchase_lines import purchase_line_rows
from settings_core.capabilities import set_capability_enabled
from settings_core.models import SystemSetting

from . import from_purchase, purchase_posting
from .models import AssetStatus, AssetUse, FixedAsset, PurchaseAssetLine
from .project_use import add_use, change_use, project_cost
from .purchase_views import as_typed
from .services import accumulated, cancel_asset, depreciation_between, dispose_asset

NOW = timezone.localdate()


def months_ago(count, day=1):
    at = NOW.replace(day=1)
    for _ in range(count):
        at = (at - timedelta(days=1)).replace(day=1)
    return at.replace(day=day)


START = months_ago(3)


class SplitTests(SimpleTestCase):
    MONTH = date(2026, 4, 1)  # thirty days

    def share(self, *uses, amount="1000"):
        return from_purchase.split(D(amount), self.MONTH, uses)

    def test_one_day_is_one_day_and_a_full_month_only_when_the_company_chose_it(self):
        day = date(2026, 4, 10)
        self.assertEqual(self.share(("a", 100, day, day, "days")), {"a": D("33.33")})
        self.assertEqual(self.share(("a", 100, day, day, "months")), {"a": D("1000.00")})
        self.assertEqual(self.share(("a", 50, self.MONTH, None, "days")), {"a": D("500.00")})
        self.assertEqual(self.share(("a", 100, date(2026, 5, 1), None, "days")), {})

    def test_the_parts_never_come_to_more_than_the_month(self):
        parts = self.share(*[(name, D("33.33"), self.MONTH, None, "days") for name in "abc"], amount="0.05")
        self.assertLessEqual(sum(parts.values()), D("0.05"))
        whole = self.share(("a", 100, self.MONTH, date(2026, 4, 15), "days"), ("b", 100, date(2026, 4, 16), None, "days"), amount="100.01")
        self.assertEqual(sum(whole.values()), D("100.01"))
        with self.assertRaises(ValueError):
            self.share(("a", 100, self.MONTH, None, "days"), ("b", 1, self.MONTH, None, "days"))


class BoughtSetup(ContractSetup):
    mode = "writer"

    def setUp(self):
        super().setUp()
        self.prepare()

    def prepare(self):
        set_capability_enabled(self.profile, "fixed_assets", True, user=self.owner)
        if self.mode:
            from_purchase.save_config(self.owner, approver=self.mode)
        self.supplier = make_supplier(supplier_code="S-1", name="مورد تجريبي")
        self.mixer = make_item(item_code="MIX", item_name="خلاطة")
        self.cement = make_item(item_code="CEM", item_name="أسمنت")
        self.cashbox.opening_balance = D("100000.00")
        self.cashbox.save()
        self.client.force_login(self.owner)

    def data(self, *lines, day=START, **header):
        body = {"lang": "ar", "invoice_number": "", "invoice_date": day.isoformat(), "supplier": self.supplier.pk, "receiving_location": self.store.pk,
                "discount_amount": "0", "tax_amount": "0", "paid_now": "0", "lines-TOTAL_FORMS": len(lines), "lines-INITIAL_FORMS": 0, "lines-MAX_NUM_FORMS": 20, "lines-MIN_NUM_FORMS": 0, **header}
        for number, (item, quantity, price, plan) in enumerate(lines):
            body.update({f"lines-{number}-item": item.pk, f"lines-{number}-quantity": quantity, f"lines-{number}-unit_purchase_price": price, f"lines-{number}-line_discount_amount": "0",
                         f"lines-{number}-asset_treatment": "consumable" if plan is None else "asset", f"lines-{number}-asset_plan": json.dumps(plan) if plan else ""})
        return body

    def plan(self, day=START, **extra):
        return {"name": "خلاطة 350", "category": "equipment", "in_service_on": day.isoformat(), "life": "12", "life_unit": "months", "salvage_value": "0", **extra}

    def seen(self, body, line=0):
        """What the dialog does: ask for the figures, and keep their seal on the line."""

        plan = json.loads(body[f"lines-{line}-asset_plan"])
        answer = self.client.post(reverse("fixed_assets:purchase_preview"), {**body, "line": line, "asset": json.dumps(plan)}).json()
        self.assertTrue(answer["ok"], answer)
        body[f"lines-{line}-asset_plan"] = json.dumps({**plan, "seal": answer["seal"]})
        return body

    def save(self, body, url=None):
        response = self.client.post(url or reverse("purchases:create"), body)
        if response.status_code != 302:
            context = response.context
            self.fail((context["form"].errors, context["line_formset"].errors, context["line_formset"].non_form_errors()))
        return PurchaseInvoice.objects.get(pk=int(response.url.split("/purchases/")[1].split("/")[0]))

    def draft(self, *lines, **header):
        lines = lines or ((self.mixer, 1, "12000", self.plan()),)
        body = self.data(*lines, **header)
        for number, line in enumerate(lines):
            if line[3]:
                self.seen(body, number)
        return self.save(body)

    def bought(self, *lines, **header):
        return post_purchase_invoice(self.draft(*lines, **header).pk, self.owner)

    def close(self, month, status=PeriodStatus.CLOSED):
        last = (month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        period, _ = Period.objects.update_or_create(start_date=month, end_date=last, defaults={"period_code": f"C{month}", "name": "c", "status": status})
        return period

    def books_ok(self):
        ledger_ok(self)
        self.assertTrue(cash_flow()["reconciles"])

    def amount(self, control):
        trial_balance()
        return control_balance(control)


class WriterTests(BoughtSetup):
    def test_the_whole_path_from_the_form_to_the_ledger(self):
        invoice = self.draft((self.mixer, 2, "6000", self.plan(tags=["A-1", "A-2"])), (self.cement, 10, "80", None), paid_now="800", cashbox=self.cashbox.pk)
        row = PurchaseAssetLine.objects.get()
        self.assertEqual((row.approved_by, row.approved_mode), (self.owner, "writer"))
        self.assertEqual((FixedAsset.objects.count(), StockMovement.objects.count()), (0, 0))  # a draft makes nothing
        operations = CashboxOperation.objects.count()
        post_purchase_invoice(invoice.pk, self.owner)
        assets = list(FixedAsset.objects.order_by("purchase_unit"))
        self.assertEqual([(one.cost, one.tag, one.purchase_unit, one.useful_months) for one in assets], [(D("6000.00"), "A-1", 1, 12), (D("6000.00"), "A-2", 2, 12)])
        self.assertEqual([one.item for one in StockMovement.objects.all()], [self.cement])  # the machines never enter stock
        self.assertEqual(CashboxOperation.objects.count(), operations)  # the invoice pays, not the asset
        self.assertEqual(SupplierLedgerEntry.objects.count(), 1)
        self.assertEqual((self.amount("fixed_assets"), self.amount("inventory")), (D("12000.00"), D("800.00")))
        self.assertEqual(self.amount("accumulated_depreciation"), D("-4000.00"))  # four months started, 1,000 each for the two
        self.assertEqual((self.amount("general_expenses"), self.amount("suspense")), (0, 0))
        self.books_ok()
        self.assertContains(self.client.get(f"/purchases/{invoice.pk}/"), assets[0].code)
        self.assertEqual({one["kind"] for one in purchase_line_rows()}, {"asset", "stock"})
        self.assertContains(self.client.get(reverse("fixed_assets:list")), f'data-asset-row="{assets[0].code}"')
        self.assertContains(self.client.get(reverse("fixed_assets:detail", args=[assets[0].pk])), invoice.invoice_number)

    def test_posting_again_never_makes_a_second_asset(self):
        invoice = self.bought()
        with self.assertRaises(ValidationError):
            post_purchase_invoice(invoice.pk, self.owner)
        asset = FixedAsset.objects.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            FixedAsset.objects.create(code="X", name="x", in_service_on=START, cost=1, useful_months=1, created_by=self.owner, purchase_line=asset.purchase_line, purchase_unit=1)

    def test_a_failure_while_the_assets_are_made_posts_nothing(self):
        invoice = self.draft((self.mixer, 2, "6000", self.plan()), (self.cement, 10, "80", None))
        with mock.patch("fixed_assets.purchase_posting.register_asset", side_effect=[mock.DEFAULT, RuntimeError]), self.assertRaises((RuntimeError, ValueError)):
            post_purchase_invoice(invoice.pk, self.owner)
        invoice.refresh_from_db()
        self.assertEqual((invoice.status, FixedAsset.objects.count(), StockMovement.objects.count(), SupplierLedgerEntry.objects.count()), ("draft", 0, 0, 0))

    def test_a_change_behind_the_approval_stops_posting(self):
        def line_price(row):
            row.line.unit_purchase_price, row.line.line_total_amount = D("13000"), D("13000")
            row.line.save()
            PurchaseInvoice.objects.filter(pk=row.line.invoice_id).update(subtotal=D("13000"), total_amount=D("13000"), remaining_due=D("13000"))

        def invoice_date(row):
            PurchaseInvoice.objects.filter(pk=row.line.invoice_id).update(invoice_date=START - timedelta(days=1))

        changes = {"life": lambda row: PurchaseAssetLine.objects.filter(pk=row.pk).update(useful_months=24), "salvage": lambda row: PurchaseAssetLine.objects.filter(pk=row.pk).update(salvage_value=5),
                   "start": lambda row: PurchaseAssetLine.objects.filter(pk=row.pk).update(in_service_on=START + timedelta(days=1)),
                   "project": lambda row: PurchaseAssetLine.objects.filter(pk=row.pk).update(project=self.project, project_from=START), "price": line_price, "date": invoice_date}
        for name, change in changes.items():
            with self.subTest(name), transaction.atomic():
                invoice = self.draft()
                change(PurchaseAssetLine.objects.select_related("line").get(line__invoice=invoice))
                with self.assertRaisesMessage(ValidationError, "changed after they were approved"):
                    post_purchase_invoice(invoice.pk, self.owner)
                transaction.set_rollback(True)

    def test_figures_the_writer_did_not_see_are_not_an_approval(self):
        body = self.seen(self.data((self.mixer, 1, "12000", self.plan())))
        body["lines-0-unit_purchase_price"] = "15000"  # changed after the dialog
        invoice = self.save(body)
        self.assertEqual(PurchaseAssetLine.objects.get().approved_seal, "")
        with self.assertRaisesMessage(ValidationError, "need approval"):
            post_purchase_invoice(invoice.pk, self.owner)
        self.assertContains(self.client.get(f"/purchases/{invoice.pk}/"), "data-approve-asset")

    def test_an_edit_keeps_the_approval_only_when_nothing_changed(self):
        invoice = self.draft()
        page = self.client.get(f"/purchases/{invoice.pk}/edit/")
        plan = json.loads(page.context["line_formset"].forms[0].initial["asset_plan"])
        same = self.save(self.data((self.mixer, 1, "12000", plan), invoice_number=invoice.invoice_number), f"/purchases/{invoice.pk}/edit/")
        self.assertTrue(PurchaseAssetLine.objects.get(line__invoice=same).approved_seal)
        changed = self.save(self.data((self.mixer, 1, "12500", plan), invoice_number=invoice.invoice_number), f"/purchases/{same.pk}/edit/")
        self.assertEqual(PurchaseAssetLine.objects.get(line__invoice=changed).approved_seal, "")

    def test_a_draft_with_an_asset_is_deleted_whole(self):
        invoice = self.draft()
        self.assertEqual(self.client.post(reverse("purchases:delete", args=[invoice.pk])).status_code, 302)
        self.assertEqual((PurchaseInvoice.objects.count(), PurchaseAssetLine.objects.count()), (0, 0))

    def test_no_other_record_takes_the_invoice_as_its_cost(self):
        from manufacturing import maintenance, quality
        from manufacturing.models import WorkCentre

        type(self.mixer).objects.filter(pk=self.mixer.pk).update(is_stock_tracked=False)
        self.mixer.refresh_from_db()
        invoice = self.bought()
        self.assertNotContains(self.client.get(reverse("projects:subcontracts", args=[self.project.pk])), invoice.invoice_number)
        job = maintenance.open_job(WorkCentre.objects.create(code="MIX", name_ar="الخلاط", name_en="Mixer"), self.owner, kind="planned")
        with self.assertRaisesMessage(ValidationError, "أصل ثابت"):
            maintenance.link_bill(job, self.owner, invoice_number=invoice.invoice_number)
        type(self.mixer).objects.filter(pk=self.mixer.pk).update(is_stock_tracked=True)
        type(self.store).objects.filter(pk=self.store.pk).update(location_code=quality.hold_code(self.store.entity_id))
        line = PurchaseInvoice.objects.get(pk=invoice.pk).lines.get()
        self.assertTrue(quality.is_hold_place(line.invoice.receiving_location))
        self.assertIsNone(quality.purchase_subject(line))

    def test_an_old_page_cannot_turn_an_asset_into_stock(self):
        invoice = self.draft()
        body = self.data((self.mixer, 1, "12000", None), invoice_number=invoice.invoice_number)
        del body["lines-0-asset_treatment"], body["lines-0-asset_plan"]
        self.assertContains(self.client.post(f"/purchases/{invoice.pk}/edit/", body), "افتح صفحة الفاتورة تاني")
        self.assertEqual(PurchaseAssetLine.objects.get().line.invoice_id, invoice.pk)

    def test_what_an_asset_invoice_may_not_be(self):
        lines = ((self.mixer, 1, "12000", self.plan()),)
        for header, said in (({"project": self.project.pk, "project_heading": "equipment"}, "مش بتتربط كلها بمشروع"), ({"project": self.project.pk, "direct_to_site": "on"}, "تتسلّم للموقع"), ({"tax_amount": "14"}, "ضريبة بالإيد")):
            with self.subTest(header):
                self.assertContains(self.client.post(reverse("purchases:create"), self.data(*lines, **header)), said)
        early = self.data((self.mixer, 1, "12000", self.plan(day=START - timedelta(days=1))))
        self.assertContains(self.client.post(reverse("purchases:create"), early), "يوم الفاتورة أو بعده")
        self.assertEqual(PurchaseInvoice.objects.count(), 0)
        invoice = self.draft()
        self.mixer.is_stock_tracked = False
        self.mixer.save()
        with self.assertRaisesMessage(ValidationError, "أصل ثابت"):
            link_purchase(self.project, invoice, self.owner)

    def test_the_owners_limit_and_switching_off(self):
        from_purchase.save_config(self.owner, approver="writer", limit="5,000")
        low = self.client.post(reverse("purchases:create"), self.data((self.mixer, 1, "4999", self.plan())))
        self.assertContains(low, "أقل من حد الأصل")
        invoice = self.draft()
        from_purchase.save_config(self.owner, approver="")
        with self.assertRaisesMessage(ValidationError, "switched off"):
            post_purchase_invoice(invoice.pk, self.owner)

    def test_a_project_closed_after_the_approval_stops_posting(self):
        invoice = self.draft((self.mixer, 1, "12000", self.plan(project=self.project.pk, project_from=START.isoformat(), project_share="50")))
        type(self.project).objects.filter(pk=self.project.pk).update(status="cancelled")
        with self.assertRaisesMessage(ValidationError, "no longer open"):
            post_purchase_invoice(invoice.pk, self.owner)
        self.assertEqual((FixedAsset.objects.count(), SupplierLedgerEntry.objects.count()), (0, 0))

    def test_changing_who_approves_asks_again(self):
        invoice = self.draft()
        from_purchase.save_config(self.owner, approver="accountant")
        with self.assertRaisesMessage(ValidationError, "changed who approves"):
            post_purchase_invoice(invoice.pk, self.owner)

    def test_the_store_keeper_approves_the_invoice_they_write_and_nothing_else(self):
        keeper = person(RoleCode.STOCK_KEEPER, "hg_keeper")
        self.client.force_login(keeper)
        self.draft()
        self.assertEqual(PurchaseAssetLine.objects.get().approved_by, keeper)
        self.assertEqual(self.client.get(reverse("fixed_assets:list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("fixed_assets:purchase_setting")).status_code, 403)

    def test_a_closed_month_is_never_charged(self):
        invoice = self.draft()
        self.close(START, PeriodStatus.OPEN)
        self.close(months_ago(2))
        with self.assertRaisesMessage(ValidationError, "closed month"):
            post_purchase_invoice(invoice.pk, self.owner)
        self.assertEqual(FixedAsset.objects.count(), 0)


    def test_a_change_of_store_in_the_same_branch_asks_again(self):
        invoice = self.draft()
        row = PurchaseAssetLine.objects.get()
        url = reverse("purchases:edit", args=[invoice.pk])
        kept = as_typed(row, sealed=True)
        other = make_location(location_code="ST-2", name_ar="مخزن تاني", entity=self.store.entity)
        same = self.save(self.data((self.mixer, 1, "12000", kept), invoice_number=invoice.invoice_number), url=url)
        self.assertEqual(PurchaseAssetLine.objects.get().approved_by, self.owner)  # nothing changed: it is still approved
        moved = self.save(self.data((self.mixer, 1, "12000", kept), invoice_number=invoice.invoice_number, receiving_location=other.pk), url=reverse("purchases:edit", args=[same.pk]))
        self.assertEqual(PurchaseAssetLine.objects.get().approved_seal, "")
        with self.assertRaises(ValidationError):
            post_purchase_invoice(moved.pk, self.owner)
        again = self.draft()
        PurchaseInvoice.objects.filter(pk=again.pk).update(receiving_location=other)  # behind the form's back
        with self.assertRaisesMessage(ValidationError, "changed after"):
            post_purchase_invoice(again.pk, self.owner)
        self.assertEqual(FixedAsset.objects.count(), 0)

    def test_a_new_limit_binds_what_is_not_posted_and_nothing_older(self):
        old = self.bought()
        waiting = self.draft((self.mixer, 2, "12000", self.plan()))
        before = (self.amount("fixed_assets"), accumulated(FixedAsset.objects.get(), NOW))
        from_purchase.save_config(self.owner, approver="writer", limit="12000.01")
        with self.assertRaisesMessage(ValidationError, "Line 1: the unit cost is below the company's fixed-asset limit now (12,000.01)"):
            post_purchase_invoice(waiting.pk, self.owner)
        self.assertEqual((self.amount("fixed_assets"), accumulated(FixedAsset.objects.get(), NOW)), before)
        old.refresh_from_db()
        self.assertEqual(old.status, "posted")
        answer = self.client.post(f"/purchases/{waiting.pk}/post/", {"lang": "ar"}, follow=True)
        self.assertContains(answer, "أقل من حد الأصل الثابت الحالي (12,000.01)")
        from_purchase.save_config(self.owner, approver="writer", limit="12000")
        post_purchase_invoice(waiting.pk, self.owner)
        self.assertEqual(FixedAsset.objects.count(), 3)

    def test_figures_no_column_can_hold_are_refused_and_never_an_error_page(self):
        body = self.data((self.mixer, 1, "12000", self.plan()))
        ask = lambda **extra: self.client.post(reverse("fixed_assets:purchase_preview"), {**body, "line": 0, "asset": json.dumps(self.plan(**extra))})
        bad = ("1e5", "1E+999999", "-1e999999", "9" * 13, "9" * 400, "NaN", "Infinity", "-Infinity", "0x10", "1_000", "--1", ".", "")
        for field in ("life", "salvage_value"):
            for value in bad:
                if value or field == "life":
                    answer = ask(**{field: value})
                    self.assertEqual((answer.status_code, answer.json()["ok"]), (200, False), (field, value))
        for value in bad[:-1] + ("0", "0.99", "100.01", "999999999999"):
            answer = ask(project=str(self.project.pk), project_from=START.isoformat(), project_share=value)
            self.assertEqual((answer.status_code, answer.json()["ok"]), (200, False), value)
        for extra in ({"life": "601"}, {"life": "999999999999", "life_unit": "years"}, {"salvage_value": "-1"}, {"salvage_value": "12000"}, {"in_service_on": "9999-12-31"}, {"in_service_on": "0001-01-01"},
                      {"name": "\x00"}, {"project": "9" * 30}, {"project": ["1"]}, {"life": {"a": 1}}, {"tags": {"a": 1}, "life": "0"}):
            answer = ask(**extra)
            self.assertEqual((answer.status_code, answer.json()["ok"]), (200, False), extra)
        for raw in ("[", "[]", "5", "[" * 100000):
            answer = self.client.post(reverse("fixed_assets:purchase_preview"), {**body, "line": 0, "asset": raw})
            self.assertEqual((answer.status_code, answer.json()["ok"]), (200, False))
        for price, quantity in (("1e999999", "1"), ("9" * 12, "9" * 11), ("9" * 13, "1"), ("1", "1e999")):
            answer = self.client.post(reverse("fixed_assets:purchase_preview"), {**self.data((self.mixer, quantity, price, self.plan())), "line": 0, "asset": json.dumps(self.plan())})
            self.assertEqual((answer.status_code, answer.json()["ok"]), (200, False), (price, quantity))
        self.assertTrue(ask(life="1,2.0", salvage_value="0.004").json()["ok"])  # a comma and decimals read as before
        self.assertTrue(ask(life="50", life_unit="years").json()["ok"])

    def test_a_limit_no_column_can_hold_is_refused(self):
        for value in ("1e999999", "9" * 13, "NaN", "-1"):
            with self.assertRaises(ValidationError):
                from_purchase.save_config(self.owner, approver="writer", limit=value)
            self.assertEqual(self.client.post(reverse("fixed_assets:purchase_setting"), {"approver": "writer", "limit": value, "basis": "days"}).status_code, 302)
        self.assertEqual(from_purchase.config()["limit"], 0)
        SystemSetting.objects.filter(key=from_purchase.SETTING_KEY).update(value='{"approver": "writer", "limit": "NaN"}')
        self.assertEqual(from_purchase.config()["limit"], 0)


class TwoWritersTests(BoughtSetup):
    """Writer mode is the invoice's own writer, not whoever holds the role."""

    def setUp(self):
        super().setUp()
        self.mona, self.sami = person(RoleCode.STOCK_KEEPER, "hg_mona"), person(RoleCode.STOCK_KEEPER, "hg_sami")
        self.client.force_login(self.mona)

    def unapproved(self):
        """Mona's invoice, saved without looking at the figures."""

        return self.save(self.data((self.mixer, 1, "12000", self.plan())))

    def review(self, line, user):
        self.client.force_login(user)
        return self.client.get(reverse("fixed_assets:purchase_review", args=[line.pk]))

    def approve(self, line, user, seen):
        self.client.force_login(user)
        return self.client.post(reverse("fixed_assets:purchase_review", args=[line.pk]), {"action": "approve", "seen": seen, **self.plan()})

    def test_a_colleague_of_the_same_role_cannot_see_or_approve_it(self):
        invoice = self.unapproved()
        line = invoice.lines.get()
        seen = self.review(line, self.mona).context["seen"]
        self.assertEqual(self.review(line, self.sami).status_code, 404)
        self.assertEqual(self.approve(line, self.sami, seen).status_code, 404)
        self.assertEqual(self.client.get(reverse("fixed_assets:purchase_pending")).context["rows"], [])
        self.assertNotContains(self.client.get(f"/purchases/{invoice.pk}/"), "data-approve-asset")
        with self.assertRaises(PermissionDenied):
            purchase_posting.approve_line(line.pk, self.sami, self.plan(), seen=seen)
        self.assertEqual(PurchaseAssetLine.objects.get().approved_seal, "")
        self.client.force_login(self.mona)
        self.assertEqual(len(self.client.get(reverse("fixed_assets:purchase_pending")).context["rows"]), 1)
        self.assertContains(self.client.get(f"/purchases/{invoice.pk}/"), "data-approve-asset")
        self.assertEqual(self.approve(line, self.mona, seen).status_code, 302)
        self.assertEqual(PurchaseAssetLine.objects.get().approved_by, self.mona)

    def test_the_owner_stands_in_and_the_narrow_permission_does_not(self):
        accountant = person(RoleCode.ACCOUNTANT, "hg_acc")
        RolePermission.objects.create(role=Role.objects.get(code=RoleCode.ACCOUNTANT), permission=Permission.objects.get(code=from_purchase.APPROVE), allow=True)
        line = self.unapproved().lines.get()
        seen = self.review(line, self.owner).context["seen"]
        self.assertFalse(from_purchase.may_approve(accountant, invoice=line.invoice))
        with self.assertRaises(PermissionDenied):
            purchase_posting.approve_line(line.pk, accountant, self.plan(), seen=seen)
        self.approve(line, self.owner, seen)
        self.assertEqual(PurchaseAssetLine.objects.get().approved_by, self.owner)

    def test_a_writer_who_lost_the_right_to_write_no_longer_approves(self):
        line = self.unapproved().lines.get()
        self.mona.hesba_profile.role = Role.objects.get(code=RoleCode.ACCOUNTANT)
        self.mona.hesba_profile.save()
        self.assertFalse(from_purchase.may_approve(type(self.mona).objects.get(pk=self.mona.pk), invoice=line.invoice))

    def test_saving_a_colleagues_draft_takes_neither_the_writer_nor_the_approval(self):
        invoice = self.draft()
        approved = PurchaseAssetLine.objects.get()
        self.client.force_login(self.sami)
        same = self.save(self.data((self.mixer, 1, "12000", as_typed(approved, sealed=True)), invoice_number=invoice.invoice_number, notes="x"), url=reverse("purchases:edit", args=[invoice.pk]))
        row = PurchaseAssetLine.objects.get()
        self.assertEqual((same.created_by, row.approved_by, row.approved_at, row.approved_seal), (self.mona, self.mona, approved.approved_at, approved.approved_seal))
        self.assertTrue(AuditLog.objects.filter(action="edit_purchase_draft", actor=self.sami).exists())
        body = self.seen(self.data((self.mixer, 1, "15000", self.plan()), invoice_number=invoice.invoice_number))  # Sami looks at the figures and keeps them
        changed = self.save(body, url=reverse("purchases:edit", args=[same.pk]))
        row = PurchaseAssetLine.objects.get()
        self.assertEqual((changed.created_by, row.approved_seal, row.approved_by), (self.mona, "", None))
        with self.assertRaises(ValidationError):
            post_purchase_invoice(changed.pk, self.sami)
        line = changed.lines.get()
        self.approve(line, self.mona, self.review(line, self.mona).context["seen"])
        post_purchase_invoice(changed.pk, self.sami)  # who posts is as before; only the approval is the writer's
        self.assertEqual(FixedAsset.objects.get().cost, D("15000.00"))

    def test_the_form_tells_a_colleague_that_the_writer_approves(self):
        invoice = self.draft()
        url = reverse("purchases:edit", args=[invoice.pk])
        for user, mode in ((self.mona, "writer"), (self.sami, "colleague"), (self.owner, "writer")):
            self.client.force_login(user)
            self.assertContains(self.client.get(url), f'data-mode="{mode}"')
        self.client.force_login(self.sami)
        self.assertContains(self.client.get(reverse("purchases:create")), 'data-mode="writer"')  # an invoice of their own

    def test_a_draft_with_no_writer_recorded_is_the_owners(self):
        invoice = self.unapproved()
        PurchaseInvoice.objects.update(created_by=None)
        self.client.force_login(self.sami)
        same = self.save(self.seen(self.data((self.mixer, 1, "12000", self.plan()), invoice_number=invoice.invoice_number)), url=reverse("purchases:edit", args=[invoice.pk]))
        self.assertEqual((same.created_by, PurchaseAssetLine.objects.get().approved_seal), (None, ""))
        self.assertTrue(from_purchase.may_approve(self.owner, invoice=same))
        self.assertFalse(from_purchase.may_approve(self.sami, invoice=same))

    def test_an_asset_a_colleague_adds_is_still_the_writers_to_approve(self):
        invoice = self.save(self.data((self.cement, 1, "100", None)))
        self.client.force_login(self.sami)
        body = self.seen(self.data((self.cement, 1, "100", None), (self.mixer, 1, "12000", self.plan()), invoice_number=invoice.invoice_number), 1)
        edited = self.save(body, url=reverse("purchases:edit", args=[invoice.pk]))
        self.assertEqual((edited.created_by, PurchaseAssetLine.objects.get().approved_seal), (self.mona, ""))

    def test_with_the_feature_off_an_edit_is_as_before(self):
        from_purchase.save_config(self.owner, approver="")
        invoice = self.save(self.data((self.cement, 1, "100", None)))
        self.client.force_login(self.sami)
        self.assertEqual(self.save(self.data((self.cement, 2, "100", None), invoice_number=invoice.invoice_number), url=reverse("purchases:edit", args=[invoice.pk])).created_by, self.sami)


class CancelTests(BoughtSetup):
    def test_cancelling_takes_everything_back(self):
        before = self.amount("fixed_assets"), self.amount("inventory")
        invoice = self.bought((self.mixer, 1, "12000", self.plan()), (self.cement, 10, "80", None), paid_now="5000", cashbox=self.cashbox.pk)
        cancel_posted_purchase_invoice(invoice.pk, self.owner, "غلط")
        self.assertEqual(FixedAsset.objects.get().status, AssetStatus.CANCELLED)
        self.assertEqual((self.amount("fixed_assets"), self.amount("inventory")), before)
        self.assertEqual((self.amount("accumulated_depreciation"), self.amount("depreciation"), self.amount("general_expenses"), self.amount("suspense")), (0, 0, 0, 0))
        self.books_ok()
        copy = self.client.get(reverse("purchases:create"), {"copy": invoice.pk})
        initial = copy.context["line_formset"].forms[0].initial
        self.assertEqual(initial["asset_treatment"], "asset")
        self.assertNotIn("seal", json.loads(initial["asset_plan"]))

    def test_it_is_refused_after_a_closed_month_or_a_sale(self):
        invoice = self.bought()
        period = self.close(months_ago(2))
        with self.assertRaisesMessage(ValidationError, "closed month"):
            cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")
        self.assertEqual(FixedAsset.objects.get().status, AssetStatus.ACTIVE)
        with self.assertRaisesMessage(ValidationError, "شهر مقفول"):
            dispose_asset(FixedAsset.objects.get(), disposed_on=months_ago(2), proceeds=0, user=self.owner)
        period.delete()
        dispose_asset(FixedAsset.objects.get(), disposed_on=NOW, proceeds=D("0"), user=self.owner)
        with self.assertRaisesMessage(ValidationError, "sold or returned"):
            cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")

    def test_the_asset_alone_is_not_cancelled_and_a_posted_edit_is_refused(self):
        invoice = self.bought()
        with self.assertRaisesMessage(ValidationError, invoice.invoice_number):
            cancel_asset(FixedAsset.objects.get(), self.owner, "x")
        self.assertEqual(self.client.get(reverse("purchases:edit_posted", args=[invoice.pk])).status_code, 302)


class ReturnTests(BoughtSetup):
    def give_back(self, invoice, quantity, units=(), day=NOW):
        return create_purchase_return(source_invoice_id=invoice.pk, return_number=f"PR-{PurchaseReturn.objects.count() + 1}", return_date=day, reason="عيب", user=self.owner,
                                      lines=[{"source_line": invoice.lines.get(line_number=1), "quantity": D(quantity), "asset_units": [str(one.pk) for one in units]}])

    def test_the_chosen_units_go_back_and_the_past_stays(self):
        invoice = self.bought((self.mixer, 3, "4000", self.plan()))
        first, second, third = FixedAsset.objects.order_by("purchase_unit")
        spent = depreciation_between(START, months_ago(1))
        self.assertEqual(spent, D("2999.97"))  # 333.33 each, three units, three months
        with self.assertRaisesMessage(ValidationError, "choose which units"):
            self.give_back(invoice, 1)
        self.give_back(invoice, 1, [second])
        second.refresh_from_db()
        self.assertEqual((second.status, second.disposed_on, second.disposal_proceeds), (AssetStatus.DISPOSED, NOW, D("4000.00")))
        self.assertEqual(depreciation_between(START, months_ago(1)), spent)
        self.assertEqual(self.amount("fixed_assets"), D("8000.00"))
        gain = accumulated(second, NOW)
        self.assertEqual(self.amount("asset_disposal"), -gain)  # the supplier gave the whole price back on a machine partly worn
        self.assertEqual((StockMovement.objects.count(), self.amount("suspense"), self.amount("general_expenses")), (0, 0, 0))
        self.books_ok()
        with self.assertRaisesMessage(ValidationError, "no longer in use"):
            self.give_back(invoice, 1, [second])
        self.give_back(invoice, 2)  # all that is left needs no choice
        self.assertEqual(self.amount("fixed_assets"), 0)
        self.books_ok()

    def test_an_item_that_is_not_stock_goes_the_same_way_and_is_charged_once(self):
        from reports.selectors import profit_totals

        type(self.mixer).objects.filter(pk=self.mixer.pk).update(is_stock_tracked=False)
        self.mixer.refresh_from_db()
        invoice = self.bought((self.mixer, 2, "6000", self.plan(project=str(self.project.pk), project_from=START.isoformat(), project_share="50")))
        self.assertEqual((self.amount("fixed_assets"), self.amount("general_expenses"), self.amount("suspense")), (D("12000.00"), 0, 0))
        first = FixedAsset.objects.order_by("purchase_unit").first()
        self.give_back(invoice, 1, [first])
        self.assertEqual((self.amount("fixed_assets"), self.amount("general_expenses"), self.amount("suspense")), (D("6000.00"), 0, 0))
        self.books_ok()
        report = self.client.get(reverse("reports:profit"), {"date_from": START.isoformat(), "date_to": NOW.isoformat()}).context["totals"]  # not from the ledger: the two must agree
        self.assertEqual(profit_totals(None, None)["profit"], 0)
        self.assertEqual(report["net_after_depreciation"], income_statement()["net_profit"])
        figures = project_services.summary(self.project)
        self.assertGreater(figures["assets"], 0)
        self.assertEqual(figures["cost"], figures["assets"])
        self.assertEqual(sum(actual_by_heading(self.project).values()), figures["cost"])
        self.assertEqual(self.amount("project_cost"), figures["assets"])
        invoice = self.bought((self.mixer, 1, "500", self.plan()))
        held = self.amount("fixed_assets")
        cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")
        self.assertEqual((held - self.amount("fixed_assets"), self.amount("general_expenses"), self.amount("suspense")), (D("500.00"), 0, 0))
        self.books_ok()

    def test_with_vat_and_a_discount_the_asset_is_the_cost_before_tax(self):
        set_capability_enabled(self.profile, "vat", True, user=self.owner)
        body = self.data((self.mixer, 3, "4000", self.plan()), (self.cement, 10, "80", None), discount_amount="1280")
        del body["tax_amount"]
        invoice = post_purchase_invoice(self.save(self.seen(body)).pk, self.owner)
        self.assertEqual([one.cost for one in FixedAsset.objects.all()], [D("3600.00")] * 3)
        self.assertEqual((self.amount("fixed_assets"), self.amount("inventory")), (D("10800.00"), D("720.00")))
        self.books_ok()
        self.give_back(invoice, 1, [FixedAsset.objects.first()])
        self.assertEqual(FixedAsset.objects.first().disposal_proceeds, D("3600.00"))
        self.assertEqual((self.amount("fixed_assets"), self.amount("general_expenses"), self.amount("suspense")), (D("7200.00"), 0, 0))
        self.books_ok()
        self.assertGreater(invoice.tax_amount, 0)

    def test_reversing_such_a_return_is_refused(self):
        invoice = self.bought()
        back = self.give_back(invoice, 1)
        with self.assertRaisesMessage(ValidationError, "cannot be reversed"):
            cancel_purchase_return(back.pk, user=self.owner, reversal_date=NOW, reason="x")

    def test_the_form_sends_the_units(self):
        invoice = self.bought((self.mixer, 2, "4000", self.plan()))
        url, line = reverse("purchases:return_create", args=[invoice.pk]), invoice.lines.get()
        self.assertContains(self.client.get(url), f'name="asset_units-{line.pk}"', count=2)
        asset = FixedAsset.objects.get(purchase_unit=2)
        body = {"return_number": "", "return_date": NOW.isoformat(), "reason": "عيب", "lines-TOTAL_FORMS": 1, "lines-INITIAL_FORMS": 1, "lines-0-source_line": line.pk, "lines-0-quantity": "1"}
        self.assertContains(self.client.post(url, body), "اختار الوحدات الراجعة للمورد")
        self.assertEqual(self.client.post(url, {**body, f"asset_units-{line.pk}": asset.pk}).status_code, 302)
        asset.refresh_from_db()
        self.assertEqual(asset.status, AssetStatus.DISPOSED)


class ProjectUseTests(BoughtSetup):
    def test_the_project_carries_its_part_and_nothing_else_moves(self):
        self.bought()
        trial_balance()
        profit, cash = income_statement()["net_profit"], cash_flow()
        before = project_services.summary(self.project)
        self.assertEqual(before["assets"], 0)
        use = add_use(FixedAsset.objects.get(), self.project, self.owner, share=D("50"), start=START, end=months_ago(1) - timedelta(days=1))  # two whole months
        self.assertEqual(project_cost(self.project), D("1000.00"))
        after = project_services.summary(self.project)
        self.assertEqual((after["assets"], after["cost"] - before["cost"]), (D("1000.00"), D("1000.00")))
        self.assertEqual(actual_by_heading(self.project)[CostHeading.EQUIPMENT], D("1000.00"))
        self.assertEqual((self.amount("project_cost"), self.amount("depreciation"), self.amount("accumulated_depreciation"), self.amount("fixed_assets")),
                         (D("1000.00"), D("3000.00"), D("-4000.00"), D("12000.00")))
        self.assertEqual(income_statement()["net_profit"], profit)
        self.assertEqual(cash_flow(), cash)
        self.books_ok()
        self.assertContains(self.client.get(reverse("projects:detail", args=[self.project.pk])), 'data-figure="assets"')
        change_use(use, self.owner, cancel=True)
        self.assertEqual((project_cost(self.project), self.amount("project_cost"), self.amount("depreciation")), (0, 0, D("4000.00")))

    def test_two_projects_share_and_never_pass_the_whole(self):
        self.bought()
        asset = FixedAsset.objects.get()
        other = project_services.save_project({"name": "فيلا", "customer": self.customer}, self.owner)
        add_use(asset, self.project, self.owner, share=D("60"), start=START)
        with self.assertRaisesMessage(ValidationError, "100%"):
            add_use(asset, other, self.owner, share=D("41"), start=months_ago(1))
        add_use(asset, other, self.owner, share=D("40"), start=START)
        self.assertEqual((project_cost(self.project), project_cost(other)), (D("2400.00"), D("1600.00")))
        self.assertEqual((self.amount("project_cost"), self.amount("depreciation")), (D("4000.00"), 0))
        self.assertEqual(AssetUse.objects.count(), 2)

    def test_a_closed_month_never_moves(self):
        self.bought()
        asset = FixedAsset.objects.get()
        use = add_use(asset, self.project, self.owner, share=D("100"), start=START)
        self.close(months_ago(2))
        for change in (lambda: change_use(use, self.owner, cancel=True), lambda: change_use(use, self.owner, end=START), lambda: add_use(asset, self.project, self.owner, share=D("1"), start=START)):
            with self.assertRaises(ValidationError):
                change()
        change_use(use, self.owner, end=months_ago(1))
        self.assertEqual(AssetUse.objects.get().end, months_ago(1))

    def test_the_setting_changes_new_uses_only(self):
        self.bought()
        asset = FixedAsset.objects.get()
        add_use(asset, self.project, self.owner, share=D("100"), start=START, end=START)
        old = project_cost(self.project)
        from_purchase.save_config(self.owner, approver="writer", basis="months")
        self.assertEqual(project_cost(self.project), old)
        month = months_ago(1)
        add_use(asset, self.project, self.owner, share=D("100"), start=month, end=month)
        self.assertEqual(project_cost(self.project), old + D("1000.00"))

    def test_the_use_planned_on_the_invoice_starts_at_posting(self):
        invoice = self.draft((self.mixer, 1, "12000", self.plan(project=str(self.project.pk), project_from=START.isoformat(), project_share="25")))
        self.assertEqual(project_cost(self.project), 0)
        post_purchase_invoice(invoice.pk, self.owner)
        self.assertEqual(project_cost(self.project), D("1000.00"))
        self.assertEqual(project_services.summary(self.project)["purchases"], 0)  # never the price as well
        cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")
        self.assertEqual((project_cost(self.project), self.amount("project_cost")), (0, 0))

    def finish(self, status, **data):
        return project_services.save_project({"name": self.project.name, "customer": self.project.customer, "status": status, **data}, self.owner, self.project)

    def test_a_finished_project_is_charged_no_further(self):
        self.bought()
        asset = FixedAsset.objects.get()
        use = add_use(asset, self.project, self.owner, share=D("100"), start=START)
        until_last_month = project_cost(self.project, months_ago(1))
        self.assertEqual(until_last_month, D("3000.00"))
        company = accumulated(asset, NOW)
        project_services.save_project({"name": self.project.name, "customer": self.project.customer, "status": "on_hold"}, self.owner, self.project)
        self.assertIsNone(AssetUse.objects.get().end)  # on hold is not finished
        self.assertEqual(self.finish("done").asset_uses_ended, 1)
        use.refresh_from_db()
        self.assertEqual((use.end, use.cancelled), (NOW, False))
        self.assertEqual(project_cost(self.project, months_ago(1)), until_last_month)
        final = project_cost(self.project)
        self.assertEqual(final, until_last_month + from_purchase.split(D("1000"), NOW.replace(day=1), [("p", 100, NOW.replace(day=1), NOW, "days")])["p"])
        self.assertEqual(project_cost(self.project, NOW + timedelta(days=400)), final)  # a year later it is the same
        self.assertEqual((accumulated(asset, NOW), FixedAsset.objects.get().status), (company, AssetStatus.ACTIVE))
        self.assertEqual((self.amount("project_cost"), self.amount("depreciation")), (final, D("4000.00") - final))
        self.books_ok()
        self.project.refresh_from_db()
        self.assertEqual(self.finish("done").asset_uses_ended, 0)
        with self.assertRaisesMessage(ValidationError, "مايتمدش"):
            change_use(use, self.owner, end=NOW + timedelta(days=30))
        with self.assertRaises(ValidationError):
            add_use(asset, self.project, self.owner, share=D("1"), start=NOW)
        other = project_services.save_project({"name": "فيلا", "customer": self.customer}, self.owner)
        add_use(asset, other, self.owner, share=D("100"), start=NOW + timedelta(days=1))  # free for the next project

    def test_a_cancelled_project_and_a_use_not_begun(self):
        self.bought()
        asset = FixedAsset.objects.get()
        ended = add_use(asset, self.project, self.owner, share=D("50"), start=START, end=months_ago(2))
        later = add_use(asset, self.project, self.owner, share=D("50"), start=NOW + timedelta(days=40))
        cost = project_cost(self.project)
        self.assertEqual(self.finish("cancelled").asset_uses_ended, 1)
        ended.refresh_from_db()
        later.refresh_from_db()
        self.assertEqual((ended.end, ended.cancelled, later.cancelled, project_cost(self.project)), (months_ago(2), False, True, cost))

    def test_finishing_in_a_month_already_closed_leaves_that_month(self):
        self.bought()
        add_use(FixedAsset.objects.get(), self.project, self.owner, share=D("100"), start=START)
        cost = project_cost(self.project)
        period = self.close(NOW.replace(day=1))
        self.finish("done")
        self.assertEqual((AssetUse.objects.get().end, project_cost(self.project), project_cost(self.project, NOW + timedelta(days=400))), (period.end_date, cost, cost))

    def test_finishing_is_refused_when_a_closed_month_would_move(self):
        self.bought()
        add_use(FixedAsset.objects.get(), self.project, self.owner, share=D("100"), start=START)
        self.close((NOW.replace(day=28) + timedelta(days=4)).replace(day=1))
        with self.assertRaises(ValidationError):
            self.finish("done")
        self.project.refresh_from_db()
        self.assertEqual((self.project.status, AssetUse.objects.get().end), ("active", None))

    def test_the_projects_page_says_what_it_ended(self):
        self.bought()
        add_use(FixedAsset.objects.get(), self.project, self.owner, share=D("100"), start=START)
        page = self.client.post(reverse("projects:detail", args=[self.project.pk]), {"action": "edit", "name": self.project.name, "customer": self.project.customer_id or "", "status": "done", "lang": "ar"}, follow=True)
        self.assertContains(page, "استخدام المشروع للأصول اتقفل بتاريخ النهارده (1)")
        self.assertEqual(AssetUse.objects.get().end, NOW)

    def test_the_buttons_on_the_assets_page(self):
        self.bought()
        asset = FixedAsset.objects.get()
        url = reverse("fixed_assets:detail", args=[asset.pk])
        added = self.client.post(url, {"action": "use_add", "project": self.project.pk, "start": START.isoformat(), "share": "10"}, follow=True)
        self.assertEqual(added.status_code, 200)
        use = AssetUse.objects.get()
        self.assertContains(self.client.get(url), f'data-asset-use="{use.pk}"')
        self.client.post(url, {"action": "use_end", "use": use.pk, "end": NOW.isoformat()})
        self.client.post(url, {"action": "use_withdraw", "use": use.pk})
        use.refresh_from_db()
        self.assertEqual((use.end, use.cancelled), (NOW, True))
        self.client.force_login(person(RoleCode.MANAGER, "hg_manager"))
        self.assertEqual(self.client.post(url, {"action": "use_add", "project": self.project.pk, "start": START.isoformat(), "share": "10"}).status_code, 403)


class AccountantTests(BoughtSetup):
    mode = "accountant"

    def setUp(self):
        super().setUp()
        self.accountant = person(RoleCode.ACCOUNTANT, "hg_accountant")
        self.keeper = person(RoleCode.STOCK_KEEPER, "hg_keeper")
        self.client.force_login(self.keeper)

    def allow(self):
        RolePermission.objects.create(role=Role.objects.get(code=RoleCode.ACCOUNTANT), permission=Permission.objects.get(code=from_purchase.APPROVE), allow=True)

    def approve(self, line, **extra):
        url = reverse("fixed_assets:purchase_review", args=[line.pk])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        return self.client.post(url, {"action": "approve", "seen": page.context["seen"], **self.plan(), **extra})

    def test_the_writer_marks_it_and_only_the_permission_approves(self):
        invoice = self.save(self.data((self.mixer, 1, "12000", {})))  # the details left to the accountant
        row, line = PurchaseAssetLine.objects.get(), invoice.lines.get()
        self.assertEqual((row.name, row.useful_months, row.approved_seal), ("خلاطة", None, ""))
        with self.assertRaisesMessage(ValidationError, "need approval"):
            post_purchase_invoice(invoice.pk, self.keeper)
        url = reverse("fixed_assets:purchase_review", args=[line.pk])
        self.assertEqual(self.client.get(url).status_code, 403)  # the writer
        self.client.force_login(self.accountant)
        self.assertEqual(self.client.get(url).status_code, 403)  # an accountant nobody gave it to
        with self.assertRaises(PermissionDenied):
            purchase_posting.approve_line(line.pk, self.accountant, self.plan(), seen="")
        self.allow()
        self.assertContains(self.client.get(reverse("fixed_assets:purchase_pending")), f'data-pending="{line.pk}"')
        money = invoice.total_amount, invoice.paid_now, invoice.invoice_date
        self.assertEqual(self.approve(line).status_code, 302)
        invoice.refresh_from_db()
        self.assertEqual((invoice.total_amount, invoice.paid_now, invoice.invoice_date, invoice.status), (*money, "draft"))
        self.assertTrue(AuditLog.objects.filter(action="approve_purchase_asset", actor=self.accountant).exists())
        for name in ("purchases:edit", "purchases:post"):  # it opens nothing of the invoice
            self.assertEqual(self.client.post(reverse(name, args=[invoice.pk])).status_code, 403)
        post_purchase_invoice(invoice.pk, self.keeper)
        self.assertEqual(FixedAsset.objects.get().cost, D("12000.00"))
        self.assertEqual(self.client.get(url).status_code, 404)  # not a draft any more

    def test_the_writers_own_seal_is_not_an_approval(self):
        self.draft()
        self.assertEqual(PurchaseAssetLine.objects.get().approved_seal, "")

    def test_an_invoice_that_moved_while_being_reviewed_is_read_again(self):
        invoice = self.draft()
        self.allow()
        line = invoice.lines.get()
        with self.assertRaisesMessage(ValidationError, "changed while you were reviewing"):
            purchase_posting.approve_line(line.pk, self.accountant, self.plan(), seen="old")

    def test_the_owner_chooses_and_nobodys_permissions_change(self):
        grants = list(RolePermission.objects.order_by("pk").values_list("role", "permission", "allow"))
        with self.assertRaises(PermissionDenied):
            from_purchase.save_config(self.accountant, approver="writer")
        self.client.force_login(self.owner)
        url = reverse("fixed_assets:purchase_setting")
        self.assertContains(self.client.get(url), "data-nobody")
        self.client.post(url, {"approver": "writer", "limit": "1,000", "basis": "months"})
        self.assertEqual(from_purchase.config(), {"approver": "writer", "limit": D("1000.00"), "basis": "months"})
        self.assertEqual(list(RolePermission.objects.order_by("pk").values_list("role", "permission", "allow")), grants)
        self.assertContains(self.client.get(url), 'value="1000.00"')  # a dot, so saving the page again keeps the figure
        self.assertTrue(AuditLog.objects.filter(action="set_asset_purchases", actor=self.owner).exists())
        self.assertEqual(list(RolePermission.objects.filter(permission__code=from_purchase.APPROVE).values_list("role__code", flat=True)), ["owner"])


class EntityTests(BoughtSetup):
    def test_a_branch_owns_its_asset_and_no_other_branch_sees_it(self):
        branch, other = Entity.objects.create(code="BR", name_ar="فرع"), Entity.objects.create(code="OT", name_ar="فرع تاني")
        place = make_location(location_code="BR-1", entity=branch)
        invoice = self.draft(receiving_location=place.pk)
        post_purchase_invoice(invoice.pk, self.owner)
        asset = FixedAsset.objects.get()
        self.assertEqual(asset.entity, branch)
        add_use(asset, self.project, self.owner, share=D("100"), start=START)
        trial_balance()
        self.assertEqual((control_balance("fixed_assets", entity=branch), control_balance("project_cost", entity=branch)), (D("12000.00"), D("4000.00")))
        self.assertEqual(control_balance("fixed_assets", entity=other), 0)
        with mock.patch("entities.scope.current_entity", return_value=other):
            self.assertEqual((depreciation_between(START, NOW), project_cost(self.project)), (0, 0))
            self.assertEqual(self.client.get(reverse("fixed_assets:detail", args=[asset.pk])).status_code, 404)
        with mock.patch("entities.scope.current_entity", return_value=branch):
            self.assertEqual((depreciation_between(START, NOW), project_cost(self.project)), (D("4000.00"), D("4000.00")))


class OffTests(BoughtSetup):
    mode = ""

    def test_off_is_exactly_as_before(self):
        page = self.client.get(reverse("purchases:create")).content.decode()
        self.assertNotIn("asset_treatment", page)
        self.assertNotIn("purchase_asset", page)
        self.assertEqual(self.client.post(reverse("fixed_assets:purchase_preview"), {}).status_code, 404)
        self.assertEqual(self.client.get(reverse("fixed_assets:purchase_pending")).status_code, 404)
        self.save(self.data((self.mixer, 1, "12000", self.plan())))  # sent by hand: the form does not know the field
        self.assertEqual(PurchaseAssetLine.objects.count(), 0)
        post_purchase_invoice(PurchaseInvoice.objects.get().pk, self.owner)
        self.assertEqual((StockMovement.objects.count(), FixedAsset.objects.count()), (1, 0))


@skipUnlessDBFeature("has_select_for_update")
class TwoAtOnceTests(TransactionTestCase):
    """Two people press at the same moment (PostgreSQL only: SQLite has no row locks)."""

    serialized_rollback = True
    def setUp(self):
        ContractSetup.setUp(self)
        BoughtSetup.prepare(self)

    mode = "writer"
    data, plan, seen, save, draft, amount = BoughtSetup.data, BoughtSetup.plan, BoughtSetup.seen, BoughtSetup.save, BoughtSetup.draft, BoughtSetup.amount

    def both(self, work):
        gate, results = threading.Barrier(2), []

        def run(number):
            try:
                gate.wait()
                work(number)
                results.append("done")
            except ValidationError:
                results.append("refused")
            except Exception as error:  # noqa: BLE001
                results.append(repr(error))
            finally:
                connection.close()

        threads = [threading.Thread(target=run, args=(number,)) for number in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return sorted(results)

    def test_posting_twice_makes_one_asset_and_uses_never_pass_the_whole(self):
        invoice = self.draft()
        self.assertEqual(self.both(lambda number: post_purchase_invoice(invoice.pk, self.owner)), ["done", "refused"])
        asset = FixedAsset.objects.get()
        self.assertEqual(SupplierLedgerEntry.objects.count(), 1)
        self.assertEqual(self.both(lambda number: add_use(asset, self.project, self.owner, share=D("60"), start=START)), ["done", "refused"])
        self.assertEqual(AssetUse.objects.count(), 1)

    def test_a_project_finished_while_an_invoice_is_posting_keeps_no_open_use(self):
        invoice = self.draft((self.mixer, 1, "12000", self.plan(project=str(self.project.pk), project_from=START.isoformat())))
        finish = {"name": self.project.name, "customer": self.project.customer, "status": "done"}
        results = self.both(lambda number: project_services.save_project(finish, self.owner, self.project) if number else post_purchase_invoice(invoice.pk, self.owner))
        self.assertIn(results, (["done", "done"], ["done", "refused"]))
        self.project.refresh_from_db()
        self.assertEqual(self.project.status, "done")
        self.assertFalse(AssetUse.objects.filter(cancelled=False, end__isnull=True).exists())
