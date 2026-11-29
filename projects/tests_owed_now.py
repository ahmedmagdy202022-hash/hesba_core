"""HG-143: what the client owes now reads the same on the projects report, the dashboard tile, the list and the project page.

Characterization, written before the change and green on the code as it stood (``develop`` 9722fb1): the projects report's
«على العميل» column and total and the dashboard's «مستحقات على المشاريع» tile read ``services.summary()["due"]`` (what the
posted invoices still show as remaining), while the projects list and the project page read ``contract.position()["due_now"]``.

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

from hesba_testing.factories import make_customer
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

    def tile(self, lang="ar", user=None):
        from reports.activity_panel import build_activity_panel

        panel = build_activity_panel("contracting", {"projects"}, lang, DAY, user)
        return next(tile for tile in panel["tiles"] if tile["key"] == "project_dues")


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


class BeforeTests(OwedNowSetup):
    """Today's behaviour of each consumer, pinned before the change."""

    def test_the_report_rows_and_total_read_the_invoices_remaining(self):
        rows, totals = insights.portfolio(today=DAY)
        by_project = {row["project"].pk: row for row in rows}
        self.assertEqual((by_project[self.project.pk]["figures"]["due"], by_project[self.villa.pk]["figures"]["due"]), (self.remaining, self.villa_remaining))
        self.assertEqual(totals["due"], D("200400.00"))

    def test_the_report_page_shows_the_invoices_remaining_as_owed_by_the_client(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse("projects:report") + "?lang=ar")
        self.assertContains(page, "على العميل")
        self.assertContains(page, "<strong>200,400.00</strong>", html=True)
        self.assertContains(page, "<td>200,000.00</td>", html=True)
        self.assertNotContains(page, "90,000.00")
        self.assertContains(self.client.get(reverse("projects:report") + "?lang=en"), "Owed by client")

    def test_the_dashboard_tile_reads_the_invoices_remaining(self):
        self.assertEqual((self.tile()["label"], self.tile()["value"]), ("مستحقات على المشاريع", D("200400.00")))
        self.assertEqual(self.tile("en")["label"], "Owed on projects")

    def test_the_list_already_shows_what_is_due_now_under_the_older_words(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse("projects:list") + "?lang=ar")
        self.assertEqual({row["project"].pk: row["due_now"] for row in page.context["rows"]}, {self.project.pk: self.due_now, self.villa.pk: self.villa_due_now})
        self.assertContains(page, "<th>باقي على العميل</th>", html=True)
        self.assertContains(page, "<td>90,000.00</td>", html=True)

    def test_the_project_page_shows_due_now_above_each_invoices_remaining(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse("projects:detail", args=[self.project.pk]) + "?lang=ar")
        self.assertEqual(page.context["position"]["due_now"], self.due_now)
        self.assertContains(page, "مستحق الآن على صاحب المشروع")
        self.assertContains(page, "<th>باقي على العميل</th>", html=True)  # the heading over each invoice's own remaining
        self.assertContains(page, "<td>200,000.00</td>", html=True)
