"""R-COUNTER-001: «كاشير سريع», the counter cashier's screen.

The counter takes nothing the order page does not take: every add, quantity, void, send and pay goes through ``restaurant.services``.
These tests pin the door (who may open it and pay), the two ways to add (fetch and a plain post), the rule that a dish with a
required choice is never added without it, and, with explicit figures, that a counter sale posts exactly what the same dishes
post through the order page: the same invoice, the same cashbox movement, the same stock movement.
"""

import json
from decimal import Decimal as D

from django.urls import reverse

from cashboxes.models import CashboxMovement
from hesba_testing.factories import open_test_shift
from inventory.models import StockMovement
from permissions.models import RoleCode
from sales.models import SalesInvoice

from . import services
from .models import DiningTable, Order, OrderKind, OrderLine, OrderStatus
from .tests import RestaurantSetup, person
from .tests_modifiers import ModifierSetup

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


REFUSED = '<div class="op-message op-message-error">'  # a refusal shown in the messages box (the page's own hidden error line is not it)


class CounterHelpers:
    @property
    def url(self):
        return reverse("restaurant:counter")

    def post(self, data, ajax=False, **extra):
        return self.client.post(self.url, {"lang": "ar", **data}, **(AJAX if ajax else {}), **extra)

    def add(self, item, quantity="1", ajax=True, **extra):
        return self.post({"action": "add", "item": item.pk, "quantity": quantity, **extra}, ajax=ajax)


class CounterSetup(CounterHelpers, RestaurantSetup):
    def setUp(self):
        super().setUp()
        self.cashier = person(RoleCode.CASHIER, "counter_cashier")
        self.waiter = person(RoleCode.WAITER, "counter_waiter")


class CounterAccessTests(CounterSetup):
    def test_anonymous_is_sent_to_the_login_page(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("login")))

    def test_someone_who_does_not_take_orders_is_refused(self):
        keeper = person(RoleCode.STOCK_KEEPER, "counter_keeper")
        self.client.force_login(keeper)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.post({"action": "add", "item": self.tea.pk}).status_code, 403)
        self.assertEqual(Order.objects.count(), 0)

    def test_a_cashier_and_a_waiter_see_the_screen_with_the_menu_tiles(self):
        for user in (self.cashier, self.waiter):
            self.client.force_login(user)
            page = self.client.get(self.url)
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, 'data-dish="D-KOSH"')
            self.assertContains(page, "data-counter-ticket")
        self.assertEqual(Order.objects.count(), 0)  # looking at the screen opens nothing: an order is made by the first dish

    def test_the_screen_is_in_english_too(self):
        self.client.force_login(self.cashier)
        page = self.client.get(self.url, {"lang": "en"})
        self.assertContains(page, "Quick cashier")
        self.assertContains(page, "Takeaway")

    def test_the_board_and_the_menu_lead_to_the_counter(self):
        self.client.force_login(self.cashier)
        self.assertContains(self.client.get(reverse("restaurant:board")), f'href="{self.url}?lang=ar" data-counter-link')
        self.assertIn(self.url, self.client.get(reverse("dashboard_snapshot")).content.decode())

    def test_dine_in_is_offered_only_where_there_are_tables(self):
        self.client.force_login(self.cashier)
        self.assertContains(self.client.get(self.url), 'data-counter-kind="dine_in"')
        DiningTable.objects.update(active=False)
        page = self.client.get(self.url)
        self.assertNotContains(page, 'data-counter-kind="dine_in"')
        self.assertContains(page, 'data-counter-kind="delivery"')
        self.assertNotContains(self.client.get(self.url, {"kind": "dine_in"}), 'data-counter-start="dine_in"')


class CounterColourTests(CounterSetup):
    def test_each_category_gets_a_tone_by_its_position_and_the_stylesheet_uses_tokens_only(self):
        import re

        from django.contrib.staticfiles import finders

        from master_data.models import Category

        mains = Category.objects.create(category_code="A-MAINS", name_ar="رئيسي", name_en="Mains")
        drinks = Category.objects.create(category_code="B-DRINKS", name_ar="مشروبات", name_en="Drinks")
        Category.objects.create(category_code="C-EMPTY", name_ar="فاضي")
        self.koshary.category, self.tea.category, self.cola.category = mains, drinks, drinks
        for item in (self.koshary, self.tea, self.cola):
            item.save()
        self.client.force_login(self.cashier)
        page = self.client.get(self.url).content.decode()
        self.assertRegex(page, r'data-dish="D-KOSH" data-cat="%d" data-tone="1"' % mains.pk)
        self.assertRegex(page, r'data-dish="D-TEA" data-cat="%d" data-tone="2"' % drinks.pk)
        self.assertRegex(page, r'data-menu-root="%d" data-tone="2"' % drinks.pk)
        with open(finders.find("hesba/css/restaurant_counter.css"), encoding="utf-8") as handle:
            css = handle.read()
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b", css))  # no colour literal
        self.assertIsNone(re.search(r"\b(rgb|rgba|hsl)\(", css))
        for tone in range(1, 7):
            self.assertIn(f'[data-tone="{tone}"]{{--rs-tone:var(--hs-', css)


class CounterAddTests(CounterSetup):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.cashier)

    def test_a_tap_with_fetch_adds_the_dish_through_the_services_and_answers_the_ticket(self):
        response = self.add(self.koshary, "2")
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertTrue(body["ok"])
        self.assertTrue(body["locked"])
        self.assertIn("كشري كبير", body["ticket"])
        self.assertIn('data-count="1"', body["ticket"])
        order = Order.objects.get()
        self.assertEqual((order.kind, order.status, order.opened_by), (OrderKind.TAKEAWAY, OrderStatus.OPEN, self.cashier))
        line = order.lines.get()
        self.assertEqual((line.item, line.quantity, line.unit_price), (self.koshary, D("2.000"), D("60.00")))
        self.add(self.koshary)  # the same plain dish merges, as on the order page (``services.add_item``)
        line.refresh_from_db()
        self.assertEqual((Order.objects.count(), order.lines.count(), line.quantity), (1, 1, D("3.000")))

    def test_a_plain_form_post_adds_the_same_line_and_goes_back_to_the_screen(self):
        response = self.add(self.tea, "1", ajax=False)
        self.assertRedirects(response, f"{self.url}?lang=ar", fetch_redirect_response=False)
        order = Order.objects.get()
        self.assertEqual((order.lines.get().item, order.lines.get().quantity), (self.tea, D("1.000")))
        page = self.client.get(self.url)
        self.assertContains(page, "شاي")
        self.assertContains(page, order.number)

    def test_the_stepper_changes_and_removes_a_line_through_the_services(self):
        self.add(self.koshary)
        line = Order.objects.get().lines.get()
        up = self.post({"action": "qty", "line": line.pk, "quantity": "2"}, ajax=True)
        self.assertTrue(json.loads(up.content)["ok"])
        line.refresh_from_db()
        self.assertEqual(line.quantity, D("2.000"))
        self.post({"action": "qty", "line": line.pk, "quantity": "0"}, ajax=True)  # the order page's own rule: 0 removes an unsent line
        self.assertEqual(Order.objects.get().lines.count(), 0)
        self.add(self.tea)
        gone = Order.objects.get().lines.get()
        self.post({"action": "void", "line": gone.pk}, ajax=True)
        self.assertEqual(Order.objects.get().lines.count(), 0)

    def test_a_refused_add_leaves_no_empty_order_and_says_why(self):
        response = self.post({"action": "add", "item": "9999", "quantity": "1"}, ajax=True)
        self.assertEqual(response.status_code, 400)
        body = json.loads(response.content)
        self.assertFalse(body["ok"])
        self.assertTrue(body["error"])
        self.assertFalse(body["locked"])
        self.assertEqual(Order.objects.count(), 0)

    def test_a_plain_post_refusal_comes_back_as_a_message(self):
        response = self.post({"action": "add", "item": "9999"}, follow=True)
        self.assertContains(response, REFUSED)
        self.assertEqual(Order.objects.count(), 0)

    def test_an_order_of_another_user_is_never_the_current_ticket(self):
        mine = Order.objects.get(pk=self._first_order().pk)
        other = person(RoleCode.CASHIER, "counter_other")
        self.client.force_login(other)
        self.add(self.tea)
        self.assertEqual(Order.objects.count(), 2)  # a second order, not a line on the first
        self.assertEqual(mine.lines.count(), 1)

    def _first_order(self):
        self.add(self.koshary)
        return Order.objects.get()

    def test_delivery_asks_for_its_address_then_takes_dishes_into_that_order(self):
        page = self.client.get(self.url, {"kind": "delivery"})
        self.assertContains(page, 'data-counter-start="delivery"')
        self.assertNotContains(page, 'data-dish="D-KOSH"')  # no tiles until the order exists
        refused = self.post({"action": "start", "kind": "delivery", "address": "", "phone": "010"}, follow=True)
        self.assertContains(refused, REFUSED)
        self.assertEqual(Order.objects.count(), 0)
        self.post({"action": "start", "kind": "delivery", "address": "12 ش النصر", "phone": "01000000000", "delivery_fee": "10"})
        order = Order.objects.get()
        self.assertEqual((order.kind, order.address, order.phone, order.delivery_fee), (OrderKind.DELIVERY, "12 ش النصر", "01000000000", D("10.00")))
        self.add(self.tea)
        self.assertEqual(order.lines.get().item, self.tea)
        self.assertEqual(Order.objects.count(), 1)
        page = self.client.get(self.url)
        self.assertContains(page, "12 ش النصر")
        self.assertContains(page, 'data-dish="D-TEA"')

    def test_dine_in_lists_only_free_tables_and_starts_on_one(self):
        services.open_order(self.owner, table=self.t1)  # table 1 is taken
        page = self.client.get(self.url, {"kind": "dine_in"})
        self.assertContains(page, f'<option value="{self.t2.pk}">')
        self.assertNotContains(page, f'<option value="{self.t1.pk}">')
        busy = self.post({"action": "start", "kind": "dine_in", "table": self.t1.pk}, follow=True)
        self.assertContains(busy, REFUSED)  # never silently joins the table's order
        self.post({"action": "start", "kind": "dine_in", "table": self.t2.pk})
        order = Order.objects.get(table=self.t2)
        self.assertEqual((order.kind, order.opened_by), (OrderKind.DINE_IN, self.cashier))


class CounterChoiceTests(CounterHelpers, ModifierSetup):
    """A dish that asks questions opens the order page's own sheet; the server's rule is the order page's."""

    def setUp(self):
        super().setUp()
        self.cashier = person(RoleCode.CASHIER, "counter_cashier")
        self.client.force_login(self.cashier)

    def test_the_tile_opens_the_existing_sheet(self):
        page = self.client.get(self.url)
        self.assertContains(page, f'data-opens-sheet="sheet-{self.burger.pk}"')
        self.assertContains(page, f'data-choice-sheet="{self.burger.pk}"')
        self.assertContains(page, f'name="option-g{self.doneness.pk}"')

    def test_a_dish_with_a_required_choice_is_not_added_without_it(self):
        response = self.post({"action": "add", "item": self.burger.pk, "quantity": "1"}, ajax=True)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Order.objects.count(), 0)  # not even an empty order was left behind
        self.assertEqual(OrderLine.objects.count(), 0)
        same = self.post({"action": "add", "item": self.burger.pk}, follow=True)  # the plain post, as with no JavaScript
        self.assertContains(same, REFUSED)
        self.assertEqual(Order.objects.count(), 0)

    def test_the_choice_and_a_priced_add_on_land_as_the_order_page_makes_them(self):
        response = self.post({"action": "add", "item": self.burger.pk, "quantity": "1", f"option-g{self.doneness.pk}": self.well.pk,
                              "option": [self.cheese_opt.pk, self.no_onion.pk]}, ajax=True)
        self.assertEqual(response.status_code, 200)
        order = Order.objects.get()
        dish = order.lines.get(item=self.burger)
        self.assertIn("ويل دن", dish.options)
        self.assertEqual(order.lines.get(item=self.cheese).parent_id, dish.pk)  # a priced add-on is its own line under the dish
        self.assertEqual(order.total, D("135.00"))


class CounterPayTests(CounterSetup):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.cashier)
        open_test_shift(self.cashier, self.cashbox)

    def order_page_post(self, order, **data):
        return self.client.post(reverse("restaurant:order", args=[order.pk]), {"lang": "ar", **data})

    def pay_send(self, **extra):
        return self.post({"action": "pay_send", "cashbox": self.cashbox.pk, "tendered": "100", **extra}, follow=True)

    def test_pay_and_send_posts_the_sale_sends_the_ticket_and_starts_a_fresh_ticket(self):
        self.add(self.koshary)
        self.add(self.cola, "2")
        response = self.pay_send()
        order = Order.objects.get()
        self.assertEqual(order.status, OrderStatus.PAID)
        self.assertEqual(order.tickets.count(), 1)
        self.assertTrue(all(line.ticket_id for line in order.lines.all()))
        invoice = order.invoice
        self.assertEqual((invoice.status, invoice.total_amount), ("posted", D("100.00")))
        self.assertContains(response, "data-counter-done")
        self.assertContains(response, f"/print/sales/{invoice.pk}/?lang=ar&amp;format=receipt&amp;autoprint=1")
        self.assertContains(response, f"/restaurant/tickets/{order.tickets.get().pk}/")
        self.assertContains(response, "data-counter-empty")  # a fresh, empty ticket
        self.assertNotContains(response, order.number + " ·")
        self.add(self.tea)
        self.assertEqual(Order.objects.count(), 2)
        self.assertEqual(Order.objects.exclude(pk=order.pk).get().status, OrderStatus.OPEN)

    def test_the_counter_posts_exactly_what_the_order_page_posts_for_the_same_dishes(self):
        # --- through the counter: koshary 60.00 + two colas 40.00
        self.add(self.koshary)
        self.add(self.cola, "2")
        self.pay_send()
        counter_order = Order.objects.get()
        # --- through the board and the order page: the same dishes, sent, then paid
        self.client.post(reverse("restaurant:board"), {"lang": "ar", "kind": "takeaway"})
        page_order = Order.objects.exclude(pk=counter_order.pk).get()
        self.order_page_post(page_order, action="add", item=self.koshary.pk, quantity="1")
        self.order_page_post(page_order, action="add", item=self.cola.pk, quantity="2")
        self.order_page_post(page_order, action="send", print="0")
        self.order_page_post(page_order, action="pay", cashbox=self.cashbox.pk, discount="0", tendered="100", print="0")
        page_order.refresh_from_db()
        self.assertEqual((counter_order.status, page_order.status), (OrderStatus.PAID, OrderStatus.PAID))
        first, second = counter_order.invoice, page_order.invoice
        # the invoices
        self.assertEqual((first.subtotal, first.discount_amount, first.tax_amount, first.total_amount, first.paid_now, first.remaining_due),
                         (D("100.00"), D("0.00"), D("0.00"), D("100.00"), D("100.00"), D("0.00")))
        self.assertEqual((first.subtotal, first.discount_amount, first.tax_amount, first.total_amount, first.paid_now, first.remaining_due),
                         (second.subtotal, second.discount_amount, second.tax_amount, second.total_amount, second.paid_now, second.remaining_due))
        self.assertEqual(sorted((line.item.item_code, line.quantity, line.unit_sale_price, line.line_total_amount, line.line_cost_amount)
                                for line in first.lines.all()),
                         sorted((line.item.item_code, line.quantity, line.unit_sale_price, line.line_total_amount, line.line_cost_amount)
                                for line in second.lines.all()))
        # the cashbox
        cash = [list(CashboxMovement.objects.filter(sales_invoice=invoice).values_list("cashbox__cashbox_code", "direction", "amount")) for invoice in (first, second)]
        self.assertEqual(cash[0], [("TILL", "in", D("100.00"))])
        self.assertEqual(cash[0], cash[1])
        # the stock: the two colas leave the hall at their average cost 9.00, once per sale
        stock = [list(StockMovement.objects.filter(sales_invoice=invoice).values_list("item__item_code", "location__location_code", "quantity", "unit_cost"))
                 for invoice in (first, second)]
        self.assertEqual(len(stock[0]), 1)
        self.assertEqual(stock[0][0][0:2], ("B-COLA", "HALL"))
        self.assertEqual((abs(stock[0][0][2]), stock[0][0][3]), (D("2.000"), D("9.0000")))
        self.assertEqual(stock[0], stock[1])

    def test_the_change_is_the_services_change_and_a_short_walk_in_payment_is_refused_like_the_order_page(self):
        self.add(self.koshary)
        short = self.pay_send(tendered="10")
        self.assertContains(short, REFUSED)
        order = Order.objects.get()
        self.assertEqual((order.status, order.invoice), (OrderStatus.OPEN, None))
        self.assertEqual(order.tickets.count(), 0)  # the refused payment took the kitchen ticket back too
        self.assertFalse(order.lines.filter(ticket__isnull=False).exists())
        self.assertEqual(SalesInvoice.objects.count(), 0)
        over = self.pay_send(tendered="100")
        self.assertContains(over, "الباقي للعميل: 40.00")

    def test_send_only_keeps_the_order_open_for_later_payment(self):
        self.add(self.koshary)
        response = self.post({"action": "send"}, follow=True)
        order = Order.objects.get()
        self.assertEqual((order.status, order.tickets.count()), (OrderStatus.OPEN, 1))
        self.assertContains(response, f"data-waiting-order=\"{order.number}\"")
        self.assertContains(response, f"/restaurant/tickets/{order.tickets.get().pk}/")
        self.assertContains(response, "data-counter-empty")
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_without_the_selling_right_paying_is_refused_but_sending_works(self):
        self.client.force_login(self.waiter)
        self.add(self.koshary)
        page = self.client.get(self.url)
        self.assertNotContains(page, "data-counter-pay")
        self.assertContains(page, "data-counter-no-pay")
        self.assertEqual(self.post({"action": "pay_send", "cashbox": self.cashbox.pk, "tendered": "100"}).status_code, 403)
        self.assertEqual(self.post({"action": "cancel"}).status_code, 403)
        order = Order.objects.get()
        self.assertEqual((order.status, order.tickets.count()), (OrderStatus.OPEN, 0))  # nothing was sent before the refusal
        self.post({"action": "send"})
        self.assertEqual(order.tickets.count(), 1)

    def test_the_shift_rule_holds_as_on_the_order_page(self):
        self.client.force_login(self.owner)  # the owner has no open shift
        owner_order = services.open_order(self.owner, kind=OrderKind.TAKEAWAY)
        session = self.client.session
        session["restaurant_counter_order"] = owner_order.pk
        session.save()
        services.add_item(owner_order, self.koshary, self.owner)
        page = self.client.get(self.url)
        self.assertContains(page, "data-pay-needs-shift")
        self.assertNotContains(page, "data-counter-pay")
        refused = self.pay_send()
        self.assertContains(refused, "افتح وردية الأول")
        owner_order.refresh_from_db()
        self.assertEqual((owner_order.status, owner_order.tickets.count()), (OrderStatus.OPEN, 0))
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_a_cashbox_that_the_form_does_not_list_is_refused(self):
        from hesba_testing.factories import make_cashbox

        self.add(self.koshary)
        held = make_cashbox(cashbox_code="NOT-HERE", active=False)
        refused = self.pay_send(cashbox=held.pk)
        self.assertContains(refused, REFUSED)
        self.assertEqual(Order.objects.get().status, OrderStatus.OPEN)

    def test_cancel_with_the_selling_right_drops_the_order_and_the_screen_is_empty_again(self):
        self.add(self.koshary)
        response = self.post({"action": "cancel", "reason": "غلط"}, follow=True)
        self.assertEqual(Order.objects.get().status, OrderStatus.CANCELLED)
        self.assertContains(response, "data-counter-empty")

    def test_new_ticket_lets_the_order_go_but_leaves_it_open_on_the_board(self):
        self.add(self.koshary)
        self.post({"action": "release"})
        order = Order.objects.get()
        self.assertEqual(order.status, OrderStatus.OPEN)
        self.add(self.tea)
        self.assertEqual(Order.objects.count(), 2)
