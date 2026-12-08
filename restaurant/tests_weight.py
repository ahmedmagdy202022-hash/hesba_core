"""R-WEIGHT-001 «البيع بالوزن» at the quick counter: grills and kofta by the kilo.

The counter posts the weight as the quantity of an ordinary «add», so everything after it (the order line, the kitchen ticket, the bill, the
invoice, the cashbox and the stock) is what ``restaurant.services`` already does for a decimal quantity. These tests pin that with explicit
figures, and that the screens show the weight with its unit.
"""

import json
from decimal import Decimal as D

from django.contrib.staticfiles import finders
from django.urls import reverse

from cashboxes.models import CashboxMovement
from hesba_testing.factories import make_item, open_test_shift, stock_in
from inventory.models import StockMovement

from . import services
from .models import Order, OrderStatus
from .tests_counter import CounterSetup


class WeighedCounterSetup(CounterSetup):
    def setUp(self):
        super().setUp()
        self.kofta = make_item(item_code="D-KOFTA", item_name="كفتة مشوي", unit="كيلو", default_sale_price="380.00", is_stock_tracked=True)
        stock_in(self.kofta, self.location, 10, "200.00")
        self.client.force_login(self.cashier)

    def pay(self, tendered):
        return self.post({"action": "pay_send", "cashbox": self.cashbox.pk, "tendered": tendered}, follow=True)


class WeighedTileTests(WeighedCounterSetup):
    def test_the_tile_of_a_weighed_dish_carries_its_name_and_price_and_a_plain_dish_does_not(self):
        for lang in ("ar", "en"):
            with self.subTest(lang=lang):
                page = self.client.get(self.url, {"lang": lang})
                self.assertContains(page, 'data-weighed data-weigh-name="كفتة مشوي" data-weigh-price="380.00"')
                self.assertEqual(page.content.decode().count("data-weighed"), 1)  # the koshary, the tea and the cola are sold by the piece
                self.assertContains(page, "data-weight-sheet")
                self.assertContains(page, "weight_sheet.js?v=weight-1")
                self.assertContains(page, "restaurant_counter.js?v=counter-5")
                self.assertContains(page, "بالمبلغ" if lang == "ar" else "By amount")
                html = page.content.decode()
                self.assertLess(html.index("weight_sheet.js"), html.index("restaurant_counter.js"))
        self.assertTrue(next(item for item in self.client.get(self.url).context["items"] if item.pk == self.kofta.pk).weighed)

    def test_the_counter_script_posts_the_weight_with_this_one_add_only(self):
        with open(finders.find("hesba/js/restaurant_counter.js"), encoding="utf-8") as handle:
            script = handle.read()
        self.assertIn("form.hasAttribute('data-weighed')", script)
        self.assertIn("!form.querySelector('[data-opens-sheet]')", script)  # a tile with its own choice sheet keeps it
        self.assertIn("body.set('quantity', quantity)", script)  # never left in the tile's form: the next tap asks again
        self.assertIn('form.getAttribute("action")', script)  # not form.action: the hidden input named "action" shadows it


class WeighedAddTests(WeighedCounterSetup):
    def test_a_weight_is_the_quantity_of_the_line_and_the_ticket_shows_it_with_its_unit(self):
        response = self.add(self.kofta, "0.750")
        self.assertEqual(response.status_code, 200)
        line = Order.objects.get().lines.get()
        self.assertEqual((line.item, line.quantity, line.unit_price), (self.kofta, D("0.750"), D("380.00")))
        ticket = json.loads(response.content)["ticket"]
        self.assertIn("0.750 كجم", ticket)
        self.assertIn('value="1.75"', ticket)  # the stepper still goes one up...
        self.assertIn('value="0"', ticket)  # ...and one down, never below nothing (0 removes the unsent line, as for any dish)
        self.assertIn(f"{D('285.00'):.2f}", ticket)  # 0.750 x 380 on the bill
        english = json.loads(self.post({"action": "add", "item": self.kofta.pk, "quantity": "0.250", "lang": "en"}, ajax=True).content)["ticket"]
        self.assertIn("1.000 kg", english)  # the same plain dish merges, as on the order page: 0.750 + 0.250
        self.assertEqual(Order.objects.get().lines.get().quantity, D("1.000"))

    def test_a_dish_sold_by_the_piece_still_reads_as_before(self):
        ticket = json.loads(self.add(self.koshary, "2").content)["ticket"]
        self.assertIn('data-counter-qty>2</bdi>', ticket)
        self.assertNotIn("كجم", ticket)

    def test_the_stepper_works_on_a_weight_through_the_services(self):
        self.add(self.kofta, "0.750")
        line = Order.objects.get().lines.get()
        self.post({"action": "qty", "line": line.pk, "quantity": "1.75"}, ajax=True)
        line.refresh_from_db()
        self.assertEqual(line.quantity, D("1.750"))
        self.post({"action": "qty", "line": line.pk, "quantity": "0"}, ajax=True)
        self.assertEqual(Order.objects.get().lines.count(), 0)

    def test_a_weight_the_services_refuse_leaves_nothing_behind(self):
        for quantity in ("1000", "0", "-1", "abc"):
            with self.subTest(quantity=quantity):
                response = self.add(self.kofta, quantity)
                self.assertEqual(response.status_code, 400)
        self.assertEqual(Order.objects.count(), 0)


class WeighedPayTests(WeighedCounterSetup):
    def setUp(self):
        super().setUp()
        open_test_shift(self.cashier, self.cashbox)

    def test_three_quarters_of_a_kilo_pays_285_and_takes_exactly_that_from_stock(self):
        self.add(self.kofta, "0.750")
        response = self.pay("300")
        order = Order.objects.get()
        self.assertEqual(order.status, OrderStatus.PAID)
        invoice = order.invoice
        self.assertEqual((invoice.status, invoice.subtotal, invoice.total_amount, invoice.paid_now, invoice.remaining_due),
                         ("posted", D("285.00"), D("285.00"), D("285.00"), D("0.00")))
        line = invoice.lines.get()
        self.assertEqual((line.quantity, line.unit_sale_price, line.line_total_amount), (D("0.750"), D("380.00"), D("285.00")))
        self.assertEqual((line.unit_cost, line.line_cost_amount), (D("200.0000"), D("150.00")))
        cash = list(CashboxMovement.objects.filter(sales_invoice=invoice).values_list("cashbox__cashbox_code", "direction", "amount"))
        self.assertEqual(cash, [("TILL", "in", D("285.00"))])
        out = StockMovement.objects.get(sales_invoice=invoice)
        self.assertEqual((out.item, out.location.location_code, abs(out.quantity), out.unit_cost, out.movement_type), (self.kofta, "HALL", D("0.750"), D("200.0000"), "sale_out"))
        self.assertContains(response, "data-counter-done")

    def test_the_amount_mode_weight_sells_at_the_real_total_not_the_amount_asked(self):
        self.add(self.kofta, "0.526")  # 200 at 380 a kilo: the sheet worked out 0.526 kg and showed 199.88
        self.pay("200")
        invoice = Order.objects.get().invoice
        self.assertEqual(invoice.lines.get().unit_sale_price, D("380.00"))  # the price was never bent to reach 200
        self.assertEqual((invoice.total_amount, invoice.paid_now), (D("199.88"), D("199.88")))
        self.assertEqual(CashboxMovement.objects.get(sales_invoice=invoice).amount, D("199.88"))
        self.assertEqual(abs(StockMovement.objects.get(sales_invoice=invoice).quantity), D("0.526"))

    def test_more_than_the_stock_holds_is_refused_at_the_bill_and_nothing_is_kept(self):
        self.add(self.kofta, "10.500")
        self.pay("5000")
        order = Order.objects.get()
        self.assertEqual(order.status, OrderStatus.OPEN)
        self.assertFalse(CashboxMovement.objects.filter(sales_invoice__isnull=False).exists())
        self.assertEqual(StockMovement.objects.filter(movement_type="sale_out").count(), 0)

    def test_the_kitchen_ticket_and_the_kitchen_screen_say_how_much_with_the_unit(self):
        order = services.open_order(self.owner, kind="takeaway")
        services.add_item(order, self.kofta, self.owner, "0.750")
        services.add_item(order, self.koshary, self.owner, 2)
        ticket = services.send_to_kitchen(order, self.owner)
        self.client.force_login(self.owner)
        for lang, expected in (("ar", "<b>0.750 كجم ×</b> كفتة مشوي"), ("en", "<b>0.750 kg ×</b> كفتة مشوي")):
            with self.subTest(lang=lang):
                page = self.client.get(reverse("restaurant:ticket", args=[ticket.pk]), {"lang": lang})
                self.assertContains(page, expected)
                self.assertContains(page, "<b>2 ×</b> كشري كبير")
        for lang, unit in (("ar", "كجم"), ("en", "kg")):
            card = self.client.get(reverse("restaurant:kds_feed"), {"lang": lang}).json()["tickets"][0]
            lines = {row["name"]: row for row in card["lines"]}
            self.assertEqual((lines["كفتة مشوي"]["quantity"], lines["كفتة مشوي"]["unit"]), ("0.75", unit))
            self.assertEqual(lines["كشري كبير"]["quantity"], "2")
            self.assertNotIn("unit", lines["كشري كبير"])  # a plain line's entry is as before
        with open(finders.find("hesba/js/kds.js"), encoding="utf-8") as handle:
            self.assertIn("line.quantity + (line.unit ? ' ' + line.unit : '') + ' ×'", handle.read())
