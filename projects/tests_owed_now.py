"""HG-143: what the client owes now reads the same on the projects report, the dashboard tile, the list and the project page.

Until HG-143 the projects report's «على العميل» column and total and the dashboard's «مستحقات على المشاريع» tile read
``services.summary()["due"]`` (what the posted invoices still show as remaining), while the projects list and the project
page read ``contract.position()["due_now"]``. That was pinned first, green on ``develop`` 9722fb1, in this module's first
commit (``BeforeTests``: 200,000.00 and 400.00 on the rows, 200,400.00 as the total and on the tile). The tests below
replace those pins: every screen now shows ``position``'s figure, under one name.

The fixture is the reference contract of C1 (``tests_variation_baseline``) with everything that separates the two figures:

* advance 100,000.00 received; certificate 1 posted: gross 200,000.00, retention 10,000.00, recovery 20,000.00;
* a collection of 50,000.00 recorded on account, and a cheque of 30,000.00 in hand (C9, HG-122);
* so the invoice still shows 200,000.00 remaining, and what is due now is 200,000 − 10,000 − 20,000 − 50,000 − 30,000 = 90,000.00;
* a second project, «فيلا الشروق», for another client: one posted certificate of 400.00 with 5% retention, so 400.00 remaining
  on its invoice and 380.00 due now.

The clock is fixed on Wednesday 11 November 2026.
"""

from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse

from hesba_testing.factories import make_cashbox, make_customer, make_location
from sales.services import post_sales_invoice

from . import contract, insights, services
from .models import ProjectPaymentKind
from .tests_variation_baseline import DAY, ReferenceContract


class OwedNowSetup(ReferenceContract):
    remaining, due_now = D("200000.00"), D("90000.00")  # the main project: its invoice's remaining, and what is due now
    villa_remaining, villa_due_now = D("400.00"), D("380.00")

    def setUp(self):
        super().setUp()
        self.first = self.certify(a="100", b="250")
        contract.receive_payment(self.project, self.owner, kind=ProjectPaymentKind.COLLECTION, cashbox=self.cashbox, amount="50000", payment_date=DAY)
        self.cheque = contract.receive_cheque(self.project, self.owner, data={
            "number": "100245", "bank_name": "بنك مصر", "due_date": (DAY + timedelta(days=30)).isoformat(), "amount": "30000", "received_on": DAY.isoformat()})
        self.villa = services.save_project({"name": "فيلا الشروق", "customer": make_customer(customer_code="C-VILLA", name="المهندس كريم فؤاد"),
                                            "start_date": DAY - timedelta(days=10), "end_date": DAY + timedelta(days=190)}, self.owner)
        line = contract.save_boq_line(self.villa, self.owner, {"code": "1", "description": "تشطيبات", "unit": "م²", "quantity": "10", "rate": "100"})
        contract.save_terms(self.villa, self.owner, retention_rate="5", advance_recovery_rate="0")
        self.villa.refresh_from_db()
        post_sales_invoice(contract.create_certificate(self.villa, self.owner, quantities={line.pk: "4"}).invoice_id, self.owner)

    projects = property(lambda self: [self.project, self.villa])

    def tile(self, lang="ar", user=None):
        from reports.activity_panel import build_activity_panel

        panel = build_activity_panel("contracting", {"projects"}, lang, DAY, user)
        return next(tile for tile in panel["tiles"] if tile["key"] == "project_dues")

    def report(self):
        rows, totals = insights.portfolio(today=DAY)
        return {row["project"].pk: row["due_now"] for row in rows}, totals["due_now"]

    def agree(self, expected=None):
        """The report's rows and total, the dashboard tile and the list's grouped figure all equal ``position``'s due now,
        in whichever entity is being worked in. ``expected``: {project: due now} to pin the amounts too."""

        due = {project.pk: contract.position(project)["due_now"] for project in self.projects}
        if expected is not None:
            self.assertEqual(due, {project.pk: amount for project, amount in expected.items()})
        rows, total = self.report()
        self.assertEqual(rows, due)
        self.assertEqual(total, sum(due.values(), D("0.00")))
        self.assertEqual(self.tile()["value"], total)
        self.assertEqual(contract.due_now_many(self.projects), due)
        return total


class TheTwoFiguresTests(OwedNowSetup):
    """The two readings on the fixture; neither function changes in HG-143."""

    def test_the_invoices_remaining_and_what_is_due_now(self):
        summary, position = services.summary(self.project), contract.position(self.project)
        self.assertEqual((summary["invoiced"], summary["due"], summary["collected"]), (D("200000.00"), self.remaining, D("0.00")))
        self.assertEqual((position["retention_held"], position["recovered"], position["collections"], position["under_collection"]),
                         (D("10000.00"), D("20000.00"), D("50000.00"), D("30000.00")))
        self.assertEqual(position["due_now"], self.due_now)
        self.assertEqual((services.summary(self.villa)["due"], contract.position(self.villa)["due_now"]), (self.villa_remaining, self.villa_due_now))
        self.assertEqual(contract.due_now_many([self.project, self.villa]), {self.project.pk: self.due_now, self.villa.pk: self.villa_due_now})


class ReportAndTileTests(OwedNowSetup):
    def test_the_report_rows_and_total_are_what_is_due_now(self):
        rows, totals = insights.portfolio(today=DAY)
        by_project = {row["project"].pk: row for row in rows}
        self.assertEqual((by_project[self.project.pk]["due_now"], by_project[self.villa.pk]["due_now"]), (self.due_now, self.villa_due_now))
        self.assertEqual(totals["due_now"], D("90380.00"))  # was 200,400.00, the invoices' remaining
        self.assertNotIn("due", totals)  # the old total is gone, so no screen can show it by mistake
        # ``summary`` itself is untouched: the row still carries the invoices' figures for billing, cost and profit.
        self.assertEqual((by_project[self.project.pk]["figures"]["due"], by_project[self.villa.pk]["figures"]["due"]), (self.remaining, self.villa_remaining))
        self.assertEqual(self.agree({self.project: self.due_now, self.villa: self.villa_due_now}), D("90380.00"))

    def test_the_report_page_shows_due_now_under_the_project_pages_name(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse("projects:report") + "?lang=ar")
        self.assertEqual(page.context["totals"]["due_now"], D("90380.00"))
        self.assertContains(page, "<th>مستحق الآن</th>", html=True)
        self.assertContains(page, '<strong data-p-due-now><bdi dir="ltr">90,380.00</bdi></strong>', html=True)
        self.assertContains(page, '<td data-due-now><bdi dir="ltr">90,000.00</bdi></td>', html=True)
        self.assertContains(page, '<td data-due-now><bdi dir="ltr">380.00</bdi></td>', html=True)
        self.assertNotContains(page, "على العميل")
        self.assertNotContains(page, "<strong>200,400.00</strong>", html=True)  # the old card; billed and profit still read 200,400.00 in theirs
        english = self.client.get(reverse("projects:report") + "?lang=en&status=all")
        self.assertContains(english, "<th>Due now</th>", html=True)
        self.assertContains(english, '<strong data-p-due-now><bdi dir="ltr">90,380.00</bdi></strong>', html=True)
        self.assertNotContains(english, "Owed by client")

    def test_the_dashboard_tile_is_what_is_due_now(self):
        self.assertEqual((self.tile()["label"], self.tile()["value"]), ("مستحق الآن على المشاريع", D("90380.00")))  # was 200,400.00
        self.assertEqual((self.tile("en")["label"], self.tile("en")["value"]), ("Due now on projects", D("90380.00")))
        self.client.force_login(self.owner)
        panel = self.client.get(reverse("dashboard_snapshot")).context["activity_panel"]
        self.assertEqual({tile["key"]: tile["value"] for tile in panel["tiles"]}["project_dues"],
                         sum((contract.position(project)["due_now"] for project in self.projects), D("0.00")))

    def test_whoever_may_not_see_the_money_tiles_gets_no_dues_tile_and_costs_no_dues_queries(self):
        from unittest import mock

        from permissions.models import RoleCode
        from permissions.services import user_has_permission
        from reports.activity_panel import PROJECT_SALES, build_activity_panel

        from .tests_contract import person

        engineer = person(RoleCode.SITE_ENGINEER, "hg143_engineer")
        if user_has_permission(engineer, PROJECT_SALES):
            self.skipTest("the seeded site engineer's rights changed")
        with mock.patch.object(contract, "due_now_many", wraps=contract.due_now_many) as dues:
            keys = [tile["key"] for tile in build_activity_panel("contracting", {"projects"}, "ar", DAY, engineer)["tiles"]]
            self.assertEqual(dues.call_count, 0)  # the tile is hidden from them, so its figure is never read
            self.assertNotIn("project_dues", keys)
            self.assertIn("active_projects", keys)
            self.assertEqual(self.tile(user=self.owner)["value"], D("90380.00"))
            self.assertEqual(dues.call_count, 1)

    def test_the_tile_counts_active_projects_only_as_the_tiles_beside_it(self):
        from .models import Project, ProjectStatus

        Project.objects.filter(pk=self.villa.pk).update(status=ProjectStatus.DONE)
        self.assertEqual(self.tile()["value"], self.due_now)
        self.assertEqual(self.report(), ({self.project.pk: self.due_now}, self.due_now))  # the report's default status is active too

    def test_the_list_and_the_project_page_use_the_same_name(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse("projects:list") + "?lang=ar")
        self.assertEqual({row["project"].pk: row["due_now"] for row in page.context["rows"]}, {self.project.pk: self.due_now, self.villa.pk: self.villa_due_now})
        self.assertContains(page, "<th>مستحق الآن</th>", html=True)  # was «باقي على العميل» over the same figure
        self.assertContains(page, '<td data-due-now><bdi dir="ltr">90,000.00</bdi></td>', html=True)
        self.assertContains(self.client.get(reverse("projects:list") + "?lang=en"), "<th>Due now</th>", html=True)
        page = self.client.get(reverse("projects:detail", args=[self.project.pk]) + "?lang=ar")
        self.assertEqual(page.context["position"]["due_now"], self.due_now)
        self.assertContains(page, "مستحق الآن على صاحب المشروع")
        self.assertContains(page, "<th>باقي الفاتورة</th>", html=True)  # each invoice's own remaining, no longer called «باقي على العميل»
        self.assertContains(page, "<td>200,000.00</td>", html=True)
        self.assertNotContains(page, "باقي على العميل")
        english = self.client.get(reverse("projects:detail", args=[self.project.pk]) + "?lang=en")
        self.assertContains(english, "<th>Left on invoice</th>", html=True)
        self.assertNotContains(english, "Customer owes")


class MovingTogetherTests(OwedNowSetup):
    """Every step that moves what is due now moves the report, the tile and the list with it."""

    def test_a_bounced_cheque_a_cleared_one_a_release_and_a_second_certificate(self):
        from cashboxes.models import Cashbox, CashboxKind
        from cheques import services as cheques

        self.agree({self.project: D("90000.00"), self.villa: D("380.00")})
        cheques.bounce(self.cheque, "رجع", self.owner, on=DAY)  # the 30,000.00 is owed again
        self.agree({self.project: D("120000.00"), self.villa: D("380.00")})
        second = contract.receive_cheque(self.project, self.owner, data={
            "number": "100246", "bank_name": "بنك مصر", "due_date": DAY.isoformat(), "amount": "20000", "received_on": DAY.isoformat()})
        self.agree({self.project: D("100000.00"), self.villa: D("380.00")})  # in hand: under collection
        bank = Cashbox.objects.create(cashbox_code="BANK-143", name_ar="البنك الأهلي", kind=CashboxKind.BANK, bank_name="البنك الأهلي")
        cheques.deposit(second, bank, self.owner, on=DAY)
        cheques.clear(second, self.owner, on=DAY)
        self.agree({self.project: D("100000.00"), self.villa: D("380.00")})  # cleared: collected, the same total
        contract.release_retention(self.project, self.owner, amount="4000", release_date=DAY)  # released retention is due
        self.agree({self.project: D("104000.00"), self.villa: D("380.00")})
        self.certify(a="200", b="750")  # certificate 2: 250,000.00 less 12,500.00 retention and 25,000.00 recovery
        self.assertEqual(self.agree({self.project: D("316500.00"), self.villa: D("380.00")}), D("316880.00"))

    def test_a_client_paid_ahead_shows_in_credit_and_brings_the_total_down_as_on_the_list(self):
        contract.receive_payment(self.villa, self.owner, kind=ProjectPaymentKind.COLLECTION, cashbox=self.cashbox, amount="1000", payment_date=DAY)
        self.assertEqual(self.agree({self.project: D("90000.00"), self.villa: D("-620.00")}), D("89380.00"))

    def test_a_part_return_on_a_certificate_reads_the_same_through_the_fallback(self):
        """A project with a return on a certificate is where ``due_now_many`` (the tile, the list) leaves its grouped
        queries and reads ``position`` itself; the report reads ``position`` anyway. 1 m² of the villa's 4 comes back:
        300.00 certified, 15.00 retention, 285.00 due now."""

        from sales.services import create_sales_return

        from .models import Certificate

        certificate = Certificate.objects.select_related("invoice").get(project=self.villa)
        create_sales_return("SR-143", DAY, certificate.invoice_id, [{"source_line": certificate.invoice.lines.get(), "quantity": D("1")}], "رجع متر", self.owner)
        self.assertTrue(Certificate.objects.filter(project=self.villa, invoice__returns__isnull=False).exists())  # the fallback's own condition
        self.assertEqual(self.agree({self.project: D("90000.00"), self.villa: D("285.00")}), D("90285.00"))

    def test_a_credit_larger_than_what_the_others_owe_reads_left_to_right_in_arabic(self):
        """The reviewer's case: one project owes 90,000.00 and another is paid 200,000.00 ahead. The total nets the credit
        (HG-143's owner question), and each negative amount is one left-to-right run, so the minus stays in front of it."""

        contract.receive_payment(self.villa, self.owner, kind=ProjectPaymentKind.COLLECTION, cashbox=self.cashbox, amount="200000", payment_date=DAY)
        self.assertEqual(self.agree({self.project: D("90000.00"), self.villa: D("-199620.00")}), D("-109620.00"))
        self.client.force_login(self.owner)
        page = self.client.get(reverse("projects:report") + "?lang=ar")
        self.assertContains(page, '<strong data-p-due-now><bdi dir="ltr">-109,620.00</bdi></strong>', html=True)
        self.assertContains(page, '<td data-due-now><bdi dir="ltr">-199,620.00</bdi></td>', html=True)
        self.assertContains(self.client.get(reverse("projects:list") + "?lang=ar"), '<td data-due-now><bdi dir="ltr">-199,620.00</bdi></td>', html=True)
        dashboard = self.client.get(reverse("dashboard_snapshot") + "?lang=ar")
        self.assertContains(dashboard, '<bdi dir="ltr">-109,620.00</bdi>')
        self.assertNotContains(dashboard, ">-109,620.00<small")  # never bare beside the currency


class EntityTests(OwedNowSetup):
    """Per entity and for the whole group: a project's money lives in one entity, and each view sums what it may see."""

    def setUp(self):
        super().setUp()
        from entities.current import working_in
        from entities.models import Entity

        self.branch = Entity.objects.create(code="E7", name_ar="فرع الإسكندرية")
        make_location(location_code="E7-LOC", entity=self.branch)
        box = make_cashbox(cashbox_code="E7-BOX", entity=self.branch)
        self.far = services.save_project({"name": "مول الساحل", "customer": make_customer(customer_code="C-ALX", name="شركة الساحل للاستثمار")}, self.owner)
        line = contract.save_boq_line(self.far, self.owner, {"code": "1", "description": "هيكل خرساني", "unit": "م³", "quantity": "100", "rate": "1000"})
        contract.save_terms(self.far, self.owner, retention_rate="10", advance_recovery_rate="0")
        self.far.refresh_from_db()
        with working_in(self.branch):  # 20,000.00 certified in the branch, 2,000.00 retention, 5,000.00 collected on account
            post_sales_invoice(contract.create_certificate(self.far, self.owner, quantities={line.pk: "20"}).invoice_id, self.owner)
            contract.receive_payment(self.far, self.owner, kind=ProjectPaymentKind.COLLECTION, cashbox=box, amount="5000", payment_date=DAY)

    projects = property(lambda self: [self.project, self.villa, self.far])

    def test_the_whole_group_the_branch_and_the_main_entity(self):
        from entities.current import working_in
        from entities.services import main_entity

        zero = D("0.00")
        self.assertEqual(self.agree({self.project: self.due_now, self.villa: self.villa_due_now, self.far: D("13000.00")}), D("103380.00"))  # the whole group
        with working_in(self.branch):  # the branch sees its own project's money only
            self.assertEqual(self.agree({self.project: zero, self.villa: zero, self.far: D("13000.00")}), D("13000.00"))
        with working_in(main_entity()):
            self.assertEqual(self.agree({self.project: self.due_now, self.villa: self.villa_due_now, self.far: zero}), D("90380.00"))

    def test_released_retention_is_due_in_the_projects_entity_only(self):
        from entities.current import working_in
        from entities.services import main_entity

        with working_in(self.branch):
            contract.release_retention(self.far, self.owner, amount="500", release_date=DAY)
            self.assertEqual(self.agree({self.project: D("0.00"), self.villa: D("0.00"), self.far: D("13500.00")}), D("13500.00"))
        self.assertEqual(self.agree({self.project: self.due_now, self.villa: self.villa_due_now, self.far: D("13500.00")}), D("103880.00"))
        with working_in(main_entity()):  # the other entity: neither the branch's certificate nor its release is its money
            # (a project with a release is where ``due_now_many`` falls back to ``position`` inside one entity)
            self.assertEqual(self.agree({self.project: self.due_now, self.villa: self.villa_due_now, self.far: D("0.00")}), D("90380.00"))
            self.assertEqual(self.report()[0][self.far.pk], D("0.00"))
