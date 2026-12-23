"""One new customer, end to end, over two features built apart: the one-tap first run (SETUP-ONE-TAP) and the fixed assets
bought on purchase invoices (HG-159). Synthetic data only."""

from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from fixed_assets import from_purchase, purchase_posting
from fixed_assets.models import AssetStatus, AssetUse, FixedAsset, PurchaseAssetLine
from fixed_assets.project_use import project_cost
from fixed_assets.tests_bought_assets import NOW, START, BoughtSetup, months_ago
from hesba_testing.factories import make_customer, make_item, make_location, make_supplier
from inventory.models import StockMovement
from permissions.models import Permission, Role, RoleCode, RolePermission
from projects import services as project_services
from projects.tests_contract import ledger_ok, person
from purchases.models import PurchaseInvoice, SupplierLedgerEntry
from purchases.services import cancel_posted_purchase_invoice, post_purchase_invoice
from settings_core.capabilities import set_capability_enabled, switched_on
from settings_core.models import ClientProfile, SystemSetting
from settings_core.setup_services import enabled_modules
from settings_core.tests_setup_demo_look import CHOSEN, DEMO_ONLY, TEMPORARY, new_customer, trade_rows


@override_settings(DEMO_MODE=False)
class FirstRunToAssetsTests(TestCase):
    data, plan, seen, save, draft = BoughtSetup.data, BoughtSetup.plan, BoughtSetup.seen, BoughtSetup.save, BoughtSetup.draft
    amount, close, books_ok = BoughtSetup.amount, BoughtSetup.close, BoughtSetup.books_ok

    def first_run(self):
        """Sign in, change the temporary password, pick the activity, tap the sub-activity."""

        new_customer()
        self.client.post("/login/", {"username": "owner", "password": TEMPORARY})
        self.assertIn("/profile/password/", self.client.get("/assets/purchase-setting/")["Location"])  # nothing opens before the password
        changed = self.client.post("/profile/password/", {"old_password": TEMPORARY, "new_password1": CHOSEN, "new_password2": CHOSEN, "next": "/start/"}, follow=True)
        self.assertEqual(changed.redirect_chain[-1][0], "/setup/activity/")
        self.owner = get_user_model().objects.get(username="owner")  # signed in again below with the new password
        self.assertContains(self.client.get("/setup/activity/contracting/"), 'data-sub-activity="general"')
        done = self.client.post("/setup/start/", {"activity": "contracting", "sub_activity": "general", "lang": "ar"}, follow=True)
        self.assertEqual([url for url, _ in done.redirect_chain], ["/dashboard/?lang=ar"])
        for absent in DEMO_ONLY:
            self.assertNotContains(done, absent)
        self.assertEqual(set(trade_rows().values()), {0})
        self.assertEqual((FixedAsset.objects.count(), ClientProfile.get_active().setup_is_complete), (0, True))

    def shop(self):
        self.store = make_location(location_code="STORE", is_default=True)
        self.supplier = make_supplier(supplier_code="S-1", name="مورد تجريبي")
        self.mixer, self.cement = make_item(item_code="MIX", item_name="خلاطة"), make_item(item_code="CEM", item_name="أسمنت")
        self.project = project_services.save_project({"name": "مشروع تجريبي", "customer": make_customer(customer_code="C-1", name="عميل تجريبي")}, self.owner)

    def switch_on(self, approver):
        set_capability_enabled(ClientProfile.get_active(), "fixed_assets", True, user=self.owner)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(reverse("fixed_assets:purchase_setting"), {"approver": approver, "limit": "0", "basis": "days"}).status_code, 302)
        self.assertEqual(from_purchase.approver(), approver)

    def lines(self):
        use = {"project": str(self.project.pk), "project_from": START.isoformat(), "project_share": "50"}
        return (self.mixer, 1, "12000", self.plan(**use)), (self.cement, 10, "100", None)

    def test_the_first_run_leaves_the_asset_approval_off_and_buying_as_it_was(self):
        self.first_run()
        self.shop()
        self.assertEqual((from_purchase.approver(), SystemSetting.objects.filter(key=from_purchase.SETTING_KEY).exists()), ("", False))
        self.assertNotContains(self.client.get(reverse("purchases:create")), "data-asset-dialog")
        invoice = self.save(self.data((self.mixer, 1, "12000", None), (self.cement, 10, "100", None)))
        post_purchase_invoice(invoice.pk, self.owner)
        self.assertEqual((StockMovement.objects.count(), FixedAsset.objects.count(), PurchaseAssetLine.objects.count()), (2, 0, 0))
        self.books_ok()

    def test_the_writer_buys_an_asset_that_a_project_uses_to_its_end(self):
        self.first_run()
        self.shop()
        writer, colleague = person(RoleCode.STOCK_KEEPER, "jr_writer"), person(RoleCode.STOCK_KEEPER, "jr_colleague")
        self.switch_on("writer")
        self.client.force_login(writer)
        self.assertRedirects(self.client.get("/setup/activity/"), "/dashboard/?lang=ar", fetch_redirect_response=False)  # a finished business, not theirs to set up
        invoice = self.draft(*self.lines())
        row = PurchaseAssetLine.objects.get()
        self.assertEqual((invoice.created_by, row.approved_by), (writer, writer))
        with self.assertRaises(PermissionDenied):
            purchase_posting.approve_line(row.line_id, colleague, self.plan(), seen="x")

        post_purchase_invoice(invoice.pk, self.owner)
        with self.assertRaises(ValidationError):
            post_purchase_invoice(invoice.pk, self.owner)  # pressed twice
        asset = FixedAsset.objects.get()
        self.assertEqual((asset.cost, SupplierLedgerEntry.objects.count()), (D("12000.00"), 1))
        self.assertEqual(list(StockMovement.objects.values_list("item", flat=True)), [self.cement.pk])  # the asset is not in stock
        self.assertEqual((self.amount("fixed_assets"), self.amount("inventory")), (D("12000.00"), D("1000.00")))
        self.assertEqual((project_cost(self.project), self.amount("project_cost"), self.amount("depreciation")), (D("2000.00"), D("2000.00"), D("2000.00")))
        self.books_ok()

        # Setting up again, by a second tap or an old link, touches neither the choice nor the books.
        before = (sorted(switched_on()), sorted(enabled_modules()), from_purchase.config(), self.amount("fixed_assets"))
        self.client.force_login(self.owner)
        self.client.post("/setup/start/", {"activity": "commercial", "sub_activity": "retail"})
        self.assertEqual((sorted(switched_on()), sorted(enabled_modules()), from_purchase.config(), self.amount("fixed_assets")), before)

        project_services.save_project({"name": self.project.name, "customer": self.project.customer, "status": "done"}, self.owner, self.project)
        self.assertEqual(AssetUse.objects.get().end, NOW)
        final = project_cost(self.project)
        self.assertEqual(project_cost(self.project, NOW + timedelta(days=400)), final)
        self.books_ok()
        for url in ("/dashboard/", f"/projects/{self.project.pk}/", f"/purchases/{invoice.pk}/", reverse("fixed_assets:list"), reverse("fixed_assets:detail", args=[asset.pk]), "/reports/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_the_accountant_approves_and_a_closed_month_stops_the_cancellation(self):
        self.first_run()
        self.shop()
        accountant, keeper = person(RoleCode.ACCOUNTANT, "jr_accountant"), person(RoleCode.STOCK_KEEPER, "jr_keeper")
        self.switch_on("accountant")
        self.client.force_login(keeper)
        invoice = self.draft(*self.lines())
        with self.assertRaises(ValidationError):
            post_purchase_invoice(invoice.pk, self.owner)
        line = PurchaseAssetLine.objects.get().line
        url = reverse("fixed_assets:purchase_review", args=[line.pk])
        self.client.force_login(accountant)
        self.assertEqual(self.client.get(url).status_code, 403)  # the role alone does not hold the narrow permission
        RolePermission.objects.create(role=Role.objects.get(code=RoleCode.ACCOUNTANT), permission=Permission.objects.get(code=from_purchase.APPROVE), allow=True)
        seen = self.client.get(url).context["seen"]
        self.client.post(url, {"action": "approve", "seen": seen, **self.lines()[0][3]})
        self.assertEqual(PurchaseAssetLine.objects.get().approved_by, accountant)
        post_purchase_invoice(invoice.pk, self.owner)
        self.books_ok()

        period = self.close(months_ago(2))
        with self.assertRaises(ValidationError):
            cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")
        self.assertEqual(FixedAsset.objects.get().status, AssetStatus.ACTIVE)
        period.delete()
        cancel_posted_purchase_invoice(invoice.pk, self.owner, "x")
        self.assertEqual((FixedAsset.objects.get().status, project_cost(self.project), self.amount("fixed_assets"), self.amount("project_cost"), self.amount("inventory")), (AssetStatus.CANCELLED, 0, 0, 0, 0))
        self.assertEqual(PurchaseInvoice.objects.get().status, "cancelled")
        ledger_ok(self)
