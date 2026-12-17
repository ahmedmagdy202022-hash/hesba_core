"""HG-145, the contracting client (11 Dec 2026): cancelled invoices and payments are hidden by default.

A cancelled sales/purchase invoice, collection or supplier payment and its same-day reversal are left out of the lists,
the cashbox screens and the party statements. «اعرض الملغي» (``?cancelled=1``) brings them back, and an explicit
``status=cancelled`` filter still finds them. Every balance is the same either way: only what is listed changes."""

from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse

from config.cancelled import without_cancelled_movements
from purchases.services import cancel_posted_purchase_invoice, cancel_supplier_payment, create_purchase_draft, post_purchase_invoice, record_supplier_payment
from reports.selectors import cashbox_report, cashbox_statement
from sales.services import cancel_customer_payment, cancel_posted_sales_invoice, record_customer_payment

from .services import statement
from .tests import TODAY, PartySetup


class HideCancelledSetup(PartySetup):
    def setUp(self):
        super().setUp()
        self.kept = self.sale("SI-KEPT", 20, "2", "50.00")
        self.dropped = self.sale("SI-DROP", 10, "3", "120.00")
        cancel_posted_sales_invoice(self.dropped.pk, self.owner, "wrong customer")
        self.paid = record_customer_payment("CP-KEPT", TODAY - timedelta(days=8), self.customer, self.cashbox, D("70.00"), self.owner)
        self.unpaid = record_customer_payment("CP-DROP", TODAY - timedelta(days=6), self.customer, self.cashbox, D("90.00"), self.owner)
        cancel_customer_payment(self.unpaid.pk, self.owner, "typed twice")
        self.client.force_login(self.owner)

    def purchases(self):
        def bought(number, days_ago):
            invoice = create_purchase_draft({"invoice_number": number, "invoice_date": TODAY - timedelta(days=days_ago), "supplier": self.supplier,
                                             "receiving_location": self.location, "cashbox": self.cashbox, "paid_now": D("40.00")},
                                            [{"item": self.item, "quantity": D("2"), "unit_purchase_price": D("60.00")}], self.owner)
            post_purchase_invoice(invoice.pk, self.owner)
            return invoice

        bought("PI-KEPT", 9)
        cancel_posted_purchase_invoice(bought("PI-DROP", 7).pk, self.owner, "duplicate")
        record_supplier_payment("SP-KEPT", TODAY - timedelta(days=5), self.supplier, self.cashbox, D("30.00"), self.owner)
        cancel_supplier_payment(record_supplier_payment("SP-DROP", TODAY - timedelta(days=4), self.supplier, self.cashbox, D("25.00"), self.owner).pk,
                                self.owner, "wrong supplier")


class ListTests(HideCancelledSetup):
    def assertHidesThenShows(self, url, kept, dropped):
        hidden = self.client.get(url)
        self.assertContains(hidden, kept)
        self.assertNotContains(hidden, dropped)
        self.assertContains(hidden, "data-cancelled-toggle")
        shown = self.client.get(url, {"cancelled": "1"})
        self.assertContains(shown, dropped)
        self.assertContains(shown, "data-cancelled-shown")
        self.assertContains(self.client.get(url, {"status": "cancelled"}), dropped)

    def test_sales_invoices_and_collections(self):
        self.assertHidesThenShows(reverse("sales:list"), "SI-KEPT", "SI-DROP")
        self.assertHidesThenShows(reverse("sales:payments"), "CP-KEPT", "CP-DROP")
        self.assertHidesThenShows(reverse("reports:sales"), "SI-KEPT", "SI-DROP")

    def test_purchase_invoices_and_supplier_payments(self):
        self.purchases()
        self.assertHidesThenShows(reverse("purchases:list"), "PI-KEPT", "PI-DROP")
        self.assertHidesThenShows(reverse("purchases:payments"), "SP-KEPT", "SP-DROP")
        self.assertHidesThenShows(reverse("reports:purchases"), "PI-KEPT", "PI-DROP")

    def test_the_report_totals_are_the_same_either_way(self):
        url = reverse("reports:sales")
        self.assertEqual(self.client.get(url).context["totals"], self.client.get(url, {"cancelled": "1"}).context["totals"])


class CashboxTests(HideCancelledSetup):
    def test_the_pair_is_hidden_and_every_balance_stays(self):
        self.purchases()
        everything = self.cashbox.movements.all()
        kept = without_cancelled_movements(everything)
        # SI-DROP, CP-DROP, PI-DROP and SP-DROP each paid cash once and were reversed once: eight rows, netting to zero.
        self.assertEqual(everything.count() - kept.count(), 8)
        signed = lambda rows: sum((m.amount if m.direction == "in" else -m.amount) for m in rows)
        self.assertEqual(signed(everything), signed(kept))

        summary, all_rows = cashbox_statement(self.cashbox)
        same_summary, shown_rows = cashbox_statement(self.cashbox, hide_cancelled=True)
        # 13 Dec 2026: the in/out totals drop the pairs too; the balances are untouched.
        for key in ("opening_balance", "brought_forward", "balance"):
            self.assertEqual(summary[key], same_summary[key])
        self.assertEqual(len(all_rows) - len(shown_rows), 8)
        self.assertEqual(all_rows[-1]["balance"], shown_rows[-1]["balance"])
        window = cashbox_statement(self.cashbox, TODAY - timedelta(days=11), TODAY, hide_cancelled=True)[1]
        self.assertEqual(window[-1]["balance"], all_rows[-1]["balance"])

    def test_in_and_out_leave_out_the_cancelled_pairs(self):
        """The client, 13 Dec 2026: a cancelled invoice and its collection raised «الداخل» and «الخارج» on the cashbox."""
        self.purchases()
        everything = self.cashbox.movements.all()
        kept = without_cancelled_movements(everything)
        total = lambda rows, way: sum((m.amount for m in rows if m.direction == way), D("0"))
        full = cashbox_report(self.cashbox)[0]
        real = cashbox_report(self.cashbox, hide_cancelled=True)[0]
        self.assertEqual((full["cash_in"], full["cash_out"]), (total(everything, "in"), total(everything, "out")))
        self.assertEqual((real["cash_in"], real["cash_out"]), (total(kept, "in"), total(kept, "out")))
        self.assertGreater(full["cash_in"], real["cash_in"])
        self.assertGreater(full["cash_out"], real["cash_out"])
        self.assertEqual(full["balance"], real["balance"])
        # A window that starts after some kept movements: the brought-forward balance is the same either way too.
        start = TODAY - timedelta(days=7)
        windowed = cashbox_report(self.cashbox, start, TODAY), cashbox_report(self.cashbox, start, TODAY, hide_cancelled=True)
        self.assertEqual(windowed[0][0]["brought_forward"], windowed[1][0]["brought_forward"])
        self.assertEqual(windowed[0][0]["balance"], windowed[1][0]["balance"])
        in_window = kept.filter(movement_date__gte=start)
        self.assertEqual((windowed[1][0]["cash_in"], windowed[1][0]["cash_out"]), (total(in_window, "in"), total(in_window, "out")))

    def test_the_screens_show_the_real_in_and_out(self):
        self.purchases()
        full = cashbox_report(self.cashbox)[0]
        real = cashbox_report(self.cashbox, hide_cancelled=True)[0]
        detail = reverse("cashboxes:detail", args=[self.cashbox.pk])
        self.assertEqual(self.client.get(detail).context["finance"]["cash_in"], real["cash_in"])
        self.assertEqual(self.client.get(detail, {"cancelled": "1"}).context["finance"]["cash_in"], full["cash_in"])
        report = reverse("reports:cashboxes")
        for params in ({}, {"cashbox": self.cashbox.pk}):
            row = next(r for r in self.client.get(report, params).context["rows"] if r["cashbox_id"] == self.cashbox.pk)
            self.assertEqual((row["cash_in"], row["cash_out"], row["balance"]), (real["cash_in"], real["cash_out"], real["balance"]))
            row = next(r for r in self.client.get(report, {**params, "cancelled": "1"}).context["rows"] if r["cashbox_id"] == self.cashbox.pk)
            self.assertEqual((row["cash_in"], row["cash_out"]), (full["cash_in"], full["cash_out"]))
        listed = self.client.get(reverse("cashboxes:list")).context["rows"]
        self.assertEqual(next(r for r in listed if r["cashbox"].pk == self.cashbox.pk)["finance"]["cash_out"], real["cash_out"])

    def test_the_screens(self):
        detail = reverse("cashboxes:detail", args=[self.cashbox.pk])
        self.assertNotContains(self.client.get(detail), "CP-DROP")
        self.assertContains(self.client.get(detail, {"cancelled": "1"}), "CP-DROP")
        movements = reverse("cashboxes:movements")
        self.assertNotContains(self.client.get(movements), "CP-DROP")
        self.assertContains(self.client.get(movements, {"cancelled": "1"}), "CP-DROP")
        report = reverse("reports:cashboxes")
        self.assertNotContains(self.client.get(report, {"cashbox": self.cashbox.pk}), "CP-DROP")
        self.assertContains(self.client.get(report, {"cashbox": self.cashbox.pk, "cancelled": "1"}), "CP-DROP")


class PartyStatementTests(HideCancelledSetup):
    def test_the_customer_statement_drops_the_pairs_and_keeps_its_balances(self):
        full, shown = statement("customer", self.customer), statement("customer", self.customer, hide_cancelled=True)
        self.assertEqual((full["opening"], full["closing"]), (shown["opening"], shown["closing"]))
        numbers = lambda data: [row["reference"]["number"] for row in data["rows"]]
        self.assertIn("SI-DROP", numbers(full))
        self.assertNotIn("SI-DROP", numbers(shown))
        self.assertNotIn("CP-DROP", numbers(shown))
        self.assertIn("CP-KEPT", numbers(shown))
        self.assertEqual(full["increase"] - shown["increase"], full["decrease"] - shown["decrease"])
        window = statement("customer", self.customer, TODAY - timedelta(days=9), TODAY, hide_cancelled=True)
        self.assertEqual(window["closing"], full["closing"])

    def test_the_supplier_statement_does_the_same(self):
        self.purchases()
        full, shown = statement("supplier", self.supplier), statement("supplier", self.supplier, hide_cancelled=True)
        self.assertEqual(full["closing"], shown["closing"])
        self.assertNotIn("PI-DROP", [row["reference"]["number"] for row in shown["rows"]])

    def test_the_card_screen(self):
        card = reverse("parties:card", args=["customer", self.customer.pk])
        self.assertNotContains(self.client.get(card), "SI-DROP")
        self.assertContains(self.client.get(card, {"cancelled": "1"}), "SI-DROP")
        # Codex on #516: Print keeps the choice, so the printed statement is the one on the screen.
        self.assertContains(self.client.get(card, {"cancelled": "1"}), "&cancelled=1\" data-party-print")
        self.assertNotContains(self.client.get(card), "cancelled=1\" data-party-print")
