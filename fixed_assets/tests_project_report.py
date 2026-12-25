"""«تقرير الأصول الثابتة»: the register's own figures, and what each project carries. Synthetic data only."""

from datetime import timedelta
from decimal import Decimal as D
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from entities.models import Entity
from hesba_testing.factories import make_location
from permissions.models import RoleCode, RolePermission
from projects import services as project_services
from projects.models import Project
from projects.tests_contract import person
from purchases.services import post_purchase_invoice
from settings_core.capabilities import set_capability_enabled

from .models import AssetStatus, AssetUse, FixedAsset
from .project_report import NONE, asset_rows, totals
from .project_use import add_use, change_use, project_cost
from .services import dispose_asset, register_asset
from .tests_bought_assets import NOW, START, BoughtSetup, months_ago

URL = "fixed_assets:report"


class ReportSetup(BoughtSetup):
    def setUp(self):
        super().setUp()
        self.other = project_services.save_project({"name": "فيلا", "customer": self.customer}, self.owner)

    def by_hand(self, name="عربية", cost="10000", months=7, start=START):
        return register_asset(name=name, category="vehicles", in_service_on=start, cost=D(cost), salvage_value=D("0"), useful_months=months, user=self.owner)

    def page(self, project="", lang="ar"):
        return self.client.get(reverse(URL), {"lang": lang, "project": getattr(project, "pk", project)})

    def codes(self, project=None):
        return {row["asset"].code for row in asset_rows(project)}

    def agrees(self, *projects):
        """The filtered total is the depreciation in the project's own cost, on the page as well."""

        for project in projects or (self.project, self.other):
            carried = totals(asset_rows(project))["carried"]
            self.assertEqual(carried, project_cost(project))
            self.assertEqual(carried, project_services.summary(project)["assets"])
            self.assertEqual(self.page(project).context["totals"]["carried"], carried)


class FigureTests(ReportSetup):
    def test_all_the_assets_read_as_the_register_does(self):
        self.bought()
        self.by_hand()
        gone = self.by_hand("ماكينة", "7000", 10)
        dispose_asset(gone, disposed_on=NOW, proceeds=D("100"), user=self.owner)
        register = self.client.get(reverse("fixed_assets:list")).context
        page = self.page().context
        self.assertEqual({key: page["totals"][key] for key in ("cost", "accumulated", "book")}, register["totals"])
        self.assertEqual([(row["asset"].pk, row["accumulated"], row["book"], row["status"], row["category"]) for row in page["rows"]],
                         [(row["asset"].pk, row["accumulated"], row["book"], row["status"], row["category"]) for row in register["rows"]])

    def test_a_shared_asset_splits_to_the_piastre_as_the_projects_do(self):
        asset = self.by_hand()  # 10000 over 7 months never divides evenly
        add_use(asset, self.project, self.owner, share=D("33.33"), start=START)
        add_use(asset, self.other, self.owner, share=D("66.67"), start=START)
        self.agrees()
        [row] = asset_rows()
        self.assertEqual(row["carried"], row["accumulated"])  # both shares together are the whole of it, once
        self.assertEqual(totals(asset_rows())["carried"], project_cost(self.project) + project_cost(self.other))

    def test_two_uses_on_one_project_are_one_row(self):
        self.bought()
        asset = FixedAsset.objects.get()
        add_use(asset, self.project, self.owner, share=D("40"), start=START, end=months_ago(2) - timedelta(days=1))
        add_use(asset, self.project, self.owner, share=D("70"), start=months_ago(1))
        [row] = asset_rows(self.project)
        self.assertEqual((len(row["uses"]), [one["carried"] for one in row["uses"]]), (2, [D("400.00"), D("1400.00")]))
        self.assertEqual((totals([row])["cost"], totals([row])["carried"]), (D("12000.00"), D("1800.00")))
        self.agrees()

    def test_an_ended_use_stays_and_a_withdrawn_one_goes(self):
        self.bought()
        asset = FixedAsset.objects.get()
        ended = add_use(asset, self.project, self.owner, share=D("100"), start=START, end=months_ago(2) - timedelta(days=1))
        withdrawn = add_use(asset, self.other, self.owner, share=D("50"), start=months_ago(1))
        change_use(withdrawn, self.owner, cancel=True)
        self.assertEqual((self.codes(self.project), self.codes(self.other), self.codes(NONE)), ({asset.code}, set(), set()))
        self.assertEqual(totals(asset_rows(self.project))["carried"], D("1000.00"))
        self.agrees()
        self.assertContains(self.page(self.project), ended.end.isoformat())
        change_use(ended, self.owner, cancel=True)
        self.assertEqual((self.codes(self.project), self.codes(NONE)), (set(), {asset.code}))

    def test_a_use_that_has_not_begun_is_listed_and_carries_nothing(self):
        self.bought()
        asset = FixedAsset.objects.get()
        add_use(asset, self.project, self.owner, share=D("100"), start=NOW + timedelta(days=40))
        self.assertEqual([row["carried"] for row in asset_rows(self.project)], [0])
        self.agrees()

    def test_a_disposed_asset_keeps_what_its_project_carried_and_leaves_the_totals(self):
        asset = self.by_hand()
        add_use(asset, self.project, self.owner, share=D("100"), start=START)
        dispose_asset(asset, disposed_on=NOW, proceeds=D("0"), user=self.owner)
        figures = totals(asset_rows(self.project))
        self.assertEqual((figures["cost"], figures["book"]), (0, 0))
        self.assertGreater(figures["carried"], 0)
        self.agrees()
        self.assertEqual(figures["accumulated"], 0)  # so the page says which of its figures count a disposed asset
        self.assertContains(self.page(self.project), "محسوب في عدد الأصول وفي الإهلاك المحمّل على المشاريع")

    def test_a_cancelled_asset_is_not_there(self):
        self.by_hand()
        FixedAsset.objects.update(status=AssetStatus.CANCELLED)
        self.assertEqual(asset_rows(), [])

    def test_the_projects_never_carry_the_price(self):
        self.bought()
        add_use(FixedAsset.objects.get(), self.project, self.owner, share=D("100"), start=START)
        self.assertEqual((totals(asset_rows(self.project))["cost"], totals(asset_rows(self.project))["carried"]), (D("12000.00"), D("4000.00")))
        self.books_ok()


class EntityTests(ReportSetup):
    def test_each_entity_sees_its_own_and_agrees_with_the_project_page(self):
        branch, main = Entity.objects.create(code="BR", name_ar="فرع"), Entity.objects.filter(is_main=True).first()
        place = make_location(location_code="BR-1", entity=branch)
        post_purchase_invoice(self.draft(receiving_location=place.pk).pk, self.owner)
        theirs, ours = FixedAsset.objects.get(), self.by_hand()
        for asset in (theirs, ours):
            add_use(asset, self.project, self.owner, share=D("50"), start=START)
        self.assertEqual(self.codes(self.project), {theirs.code, ours.code})
        self.agrees()
        for entity, mine in ((branch, theirs), (main, ours)):
            with self.subTest(entity=entity.code), mock.patch("entities.scope.current_entity", return_value=entity), mock.patch("entities.current.current_entity", return_value=entity):
                self.assertEqual((self.codes(), self.codes(self.project), self.codes(NONE)), ({mine.code}, {mine.code}, set()))
                self.agrees(self.project)
                page = self.page(self.project)
                self.assertEqual(page.context["by_hand_hidden"], entity == branch)
                self.assertNotContains(page, (ours if mine is theirs else theirs).code)


class PageTests(ReportSetup):
    def setUp(self):
        super().setUp()
        self.bought()
        self.asset = FixedAsset.objects.get()
        add_use(self.asset, self.project, self.owner, share=D("50"), start=START)
        self.alone = self.by_hand()

    def test_the_filter_in_both_languages(self):
        for lang, title in (("ar", "تقرير الأصول الثابتة"), ("en", "Fixed assets report")):
            page = self.page(self.project, lang)
            self.assertContains(page, title)
            self.assertContains(page, f'data-asset-row="{self.asset.code}"')
            self.assertNotContains(page, f'data-asset-row="{self.alone.code}"')
            self.assertContains(page, f'<option value="{self.project.pk}" selected>')
            self.assertContains(page, self.asset.purchase_line.invoice.invoice_number)
            self.assertContains(page, "2,000.00")
            self.assertContains(page, f'<a class="op-back" href="{reverse("report_hub")}?lang={lang}" data-report-back>')
            self.assertContains(page, "data-report-mark")
        self.assertContains(self.page(NONE), f'data-asset-row="{self.alone.code}"')
        self.assertNotContains(self.page(NONE), f'data-asset-row="{self.asset.code}"')

    def test_a_finished_project_stays_on_offer(self):
        Project.objects.filter(pk=self.project.pk).update(status="done")
        self.assertEqual(len(self.page(self.project).context["rows"]), 1)

    def test_an_unknown_project_is_no_filter(self):
        for raw in ("999999", "x", "-1", "9" * 40, "١"):
            page = self.page(raw)
            self.assertEqual((page.status_code, len(page.context["rows"]), page.context["project_id"]), (200, 2, ""))

    def test_who_may_open_it_and_who_sees_projects(self):
        for role, status in ((RoleCode.ACCOUNTANT, 200), (RoleCode.STOCK_KEEPER, 403), (RoleCode.SITE_ENGINEER, 403)):
            with self.subTest(role=role):
                self.client.force_login(person(role, f"fr_{role}"))
                self.assertEqual(self.page().status_code, status)
        RolePermission.objects.filter(role__code=RoleCode.ACCOUNTANT, permission__code__in=("projects.view_projects", "sales.view_sales_invoices")).delete()
        self.client.force_login(person(RoleCode.ACCOUNTANT, "fr_no_projects"))
        page = self.page(self.project)
        self.assertEqual((page.status_code, len(page.context["rows"])), (200, 2))  # the filter is not theirs to use
        for hidden in (self.project.name, "data-project-filter", "data-assets-carried", "data-asset-use"):
            self.assertNotContains(page, hidden)

    def test_the_projects_module_off_shows_the_assets_alone(self):
        with mock.patch("projects.access.module_open", return_value=False):
            page = self.page(self.project)
        self.assertEqual(len(page.context["rows"]), 2)
        self.assertNotContains(page, self.project.name)

    def test_the_card_and_the_page_follow_the_feature(self):
        self.assertContains(self.client.get(reverse("report_hub")), reverse(URL))
        set_capability_enabled(self.profile, "fixed_assets", False, user=self.owner)
        self.assertNotContains(self.client.get(reverse("report_hub")), reverse(URL))
        self.assertNotEqual(self.page().status_code, 200)

    def test_it_says_when_assets_on_projects_are_switched_off(self):
        self.assertNotContains(self.page(), "data-projects-off")
        with mock.patch("fixed_assets.from_purchase.approver", return_value=""):
            self.assertContains(self.page(), "data-projects-off")

    def test_reading_it_writes_nothing(self):
        with CaptureQueriesContext(connection) as seen:
            self.page(self.project)
        writes = [one["sql"] for one in seen if one["sql"].lstrip('"( ').upper().startswith(("INSERT", "UPDATE", "DELETE")) and "session" not in one["sql"]]
        self.assertEqual(writes, [])

    def test_more_assets_do_not_mean_more_queries(self):
        self.page()
        with CaptureQueriesContext(connection) as few:
            self.page()
        for number in range(4):
            add_use(self.by_hand(f"أصل {number}"), self.other, self.owner, share=D("10"), start=START)
        with CaptureQueriesContext(connection) as many:
            self.page()
        self.assertEqual(len(many), len(few))
        self.assertEqual(AssetUse.objects.count(), 5)
