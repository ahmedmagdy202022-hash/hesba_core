"""R-BUTCHER-001: what a butcher shop with a kitchen asked for, on the restaurant quick counter.

Sub-sections on the counter, «نسخة المطبخ» per dish (and auto print), «اطبع آخر أوردر», «مبيعات النهارده», and the proof that the
counter never sells below zero stock. Nothing here changes posting, stock, cost, cashbox or ledger logic: the assertions on invoice
totals and stock movements are the same figures with the setting on and off.
"""

import json
from decimal import Decimal as D

from django.urls import reverse

from cashboxes.models import CashboxMovement
from hesba_testing.factories import make_item, open_test_shift, stock_in
from inventory.models import StockMovement
from inventory.services import get_item_location_stock_quantity
from manufacturing.models import ProductionRun
from sales.models import SalesInvoice

from master_data.models import Category
from permissions.models import RoleCode, RolePermission
from permissions.services import user_has_permission
from settings_core.models import SystemSetting

from . import kitchen, kitchen_copy, services, stations
from .insights import save_ingredients
from .models import KitchenTicket, Order, OrderLine, OrderStatus
from .tests import person
from .tests_counter import REFUSED, CounterSetup


class ButcherSetup(CounterSetup):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.cashier)
        open_test_shift(self.cashier, self.cashbox)

    def stock(self, item):
        return get_item_location_stock_quantity(item, self.location)

    def pay_send(self, **extra):
        return self.post({"action": "pay_send", "cashbox": self.cashbox.pk, "tendered": "1000", **extra}, follow=True)


class NoSellingBelowZeroTests(ButcherSetup):
    """§5: selling without stock is off by default (``sales.sell_short``); the counter must obey it, for a stock item and for a kitchen dish."""

    def setUp(self):
        super().setUp()
        self.chicken = make_item(item_code="M-CHICK", item_name="فراخ", unit="كجم", default_sale_price="100.00", is_stock_tracked=True)
        stock_in(self.chicken, self.location, 2, "70.00")

    def assert_nothing_kept(self, order):
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.OPEN)
        self.assertIsNone(order.invoice)
        self.assertEqual(SalesInvoice.objects.count(), 0)
        self.assertEqual(CashboxMovement.objects.filter(sales_invoice__isnull=False).count(), 0)
        self.assertEqual(KitchenTicket.objects.count(), 0)  # the refused payment took the kitchen ticket back too
        self.assertFalse(order.lines.filter(ticket__isnull=False).exists())
        self.assertFalse(StockMovement.objects.filter(sales_invoice__isnull=False).exists())
        self.assertFalse(ProductionRun.objects.exists())

    def test_a_stock_item_ordered_above_what_is_there_is_refused_and_nothing_is_posted(self):
        self.add(self.chicken, "3")
        response = self.pay_send()
        self.assertContains(response, REFUSED)
        self.assertContains(response, "فراخ")  # the refusal names the item that is short
        self.assert_nothing_kept(Order.objects.get())
        self.assertEqual(self.stock(self.chicken), D("2.000"))

    def test_a_kitchen_dish_whose_ingredient_is_short_is_refused_and_nothing_is_kept(self):
        dish = make_item(item_code="D-SHAWERMA", item_name="شاورما فراخ", default_sale_price="80.00", is_stock_tracked=False)
        save_ingredients(dish, [(self.chicken, "0.500")], self.owner)
        dish = kitchen.make_in_kitchen(dish, self.owner)
        self.add(dish, "5")  # 2.5 kg of chicken needed, 2 there
        response = self.pay_send()
        self.assertContains(response, REFUSED)
        self.assertContains(response, "فراخ")  # the message names the ingredient that is short
        self.assert_nothing_kept(Order.objects.get())
        self.assertEqual(self.stock(self.chicken), D("2.000"))
        self.assertEqual(self.stock(dish), D("0"))

    def test_the_same_orders_inside_the_stock_are_sold(self):
        self.add(self.chicken, "2")
        self.pay_send()
        self.assertEqual(SalesInvoice.objects.get().status, "posted")
        self.assertEqual(self.stock(self.chicken), D("0"))


class SubSectionTests(ButcherSetup):
    """§1: the counter's category bar has sections (root categories), and a section's sub-sections (its direct children that hold dishes)."""

    def setUp(self):
        super().setUp()
        self.meat = Category.objects.create(category_code="A-MEAT", name_ar="لحوم", name_en="Meat")
        self.chicken_cat = Category.objects.create(category_code="A-MEAT-CHK", name_ar="فراخ", name_en="Chicken", parent=self.meat)
        self.beef_cat = Category.objects.create(category_code="A-MEAT-BEEF", name_ar="بتلو", name_en="Veal", parent=self.meat)
        self.empty_cat = Category.objects.create(category_code="A-MEAT-NONE", name_ar="مفيش فيه", parent=self.meat)
        self.deep_cat = Category.objects.create(category_code="A-MEAT-CHK-W", name_ar="فراخ كاملة", name_en="Whole chicken", parent=self.chicken_cat)
        self.drinks = Category.objects.create(category_code="B-DRINKS", name_ar="مشروبات", name_en="Drinks")
        self.wings = make_item(item_code="M-WINGS", item_name="أجنحة", default_sale_price="50.00", is_stock_tracked=False, category=self.chicken_cat)
        self.whole = make_item(item_code="M-WHOLE", item_name="فرخة كاملة", default_sale_price="120.00", is_stock_tracked=False, category=self.deep_cat)
        self.veal = make_item(item_code="M-VEAL", item_name="كفتة", default_sale_price="90.00", is_stock_tracked=False, category=self.beef_cat)
        self.mince = make_item(item_code="M-MINCE", item_name="مفروم", default_sale_price="80.00", is_stock_tracked=False, category=self.meat)
        self.tea.category = self.drinks
        self.tea.save()

    def test_the_bar_lists_sections_and_each_section_its_sub_sections_in_arabic_and_english(self):
        page = self.client.get(self.url).content.decode()
        self.assertIn('data-menu-sections', page)
        self.assertRegex(page, r'data-menu-root="%d" data-tone="1">لحوم<' % self.meat.pk)
        self.assertRegex(page, r'data-menu-root="%d" data-tone="2">مشروبات<' % self.drinks.pk)
        self.assertNotIn(f'data-menu-root="{self.chicken_cat.pk}"', page)  # a sub-section is not a section
        group = page[page.index(f'data-menu-subs="{self.meat.pk}"'):]
        group = group[:group.index("</div>")]
        self.assertIn(f'data-menu-sub="{self.chicken_cat.pk}" data-tone="1">فراخ<', group)  # holds a dish (through «فراخ كاملة» too)
        self.assertIn(f'data-menu-sub="{self.beef_cat.pk}"', group)
        self.assertNotIn(f'data-menu-sub="{self.empty_cat.pk}"', group)  # no dish under it: no chip
        self.assertNotIn(f'data-menu-sub="{self.deep_cat.pk}"', group)  # a grandchild is shown under its parent's chip
        self.assertNotIn(f'data-menu-subs="{self.drinks.pk}"', page)  # a section with no sub-section has no second row
        english = self.client.get(self.url, {"lang": "en"}).content.decode()
        self.assertRegex(english, r'data-menu-root="%d" data-tone="1">Meat<' % self.meat.pk)
        self.assertIn(f'data-menu-sub="{self.chicken_cat.pk}" data-tone="1">Chicken<', english)

    def test_every_tile_carries_its_category_its_section_and_its_sub_section(self):
        page = self.client.get(self.url).content.decode()
        meat, chicken, beef = self.meat.pk, self.chicken_cat.pk, self.beef_cat.pk
        self.assertIn(f'data-dish="M-WINGS" data-cat="{chicken}" data-tone="1" data-root="{meat}" data-sub="{chicken}"', page)
        self.assertIn(f'data-dish="M-WHOLE" data-cat="{self.deep_cat.pk}" data-tone="1" data-root="{meat}" data-sub="{chicken}"', page)  # under the chicken chip
        self.assertIn(f'data-dish="M-VEAL" data-cat="{beef}" data-tone="1" data-root="{meat}" data-sub="{beef}"', page)
        self.assertIn(f'data-dish="M-MINCE" data-cat="{meat}" data-tone="1" data-root="{meat}" data-name=', page)  # in the section itself: no sub-section
        self.assertIn(f'data-dish="D-TEA" data-cat="{self.drinks.pk}" data-tone="2" data-root="{self.drinks.pk}" data-name=', page)  # no parent: as before
        self.assertRegex(page, r'data-dish="D-KOSH" data-cat="" data-name=')  # no category: neutral, shown under «الكل» only

    def test_the_search_box_and_the_filters_are_the_scripts_one_apply_function(self):
        from django.contrib.staticfiles import finders

        with open(finders.find("hesba/js/restaurant.js"), encoding="utf-8") as handle:
            script = handle.read()
        self.assertIn("data-menu-root", script)
        self.assertIn("data-menu-sub", script)
        self.assertIn("(search && search.value || '')", script)  # the search is still read in the same place
        page = self.client.get(self.url).content.decode()
        self.assertIn("restaurant.js?v=resto-bt1", page)
        self.assertIn("restaurant_counter.js?v=counter-5", page)
        self.assertIn("restaurant_counter.css?v=counter-2", page)

    def test_the_order_page_keeps_its_flat_bar(self):
        order = services.open_order(self.cashier, kind="takeaway")
        page = self.client.get(reverse("restaurant:order", args=[order.pk])).content.decode()
        self.assertIn(f'data-menu-cat="{self.chicken_cat.pk}"', page)
        self.assertNotIn("data-menu-root", page)
        self.assertNotIn("data-menu-subs", page)


def set_no_kitchen(user, *items, kitchen_on=True, receipt_on=False):
    return kitchen_copy.save({item.pk for item in items}, kitchen_on, receipt_on, user)


class NoKitchenCopyTests(ButcherSetup):
    """§2: a dish off the kitchen is still sent (so pay, void and close are as before) and is only left off what the kitchen sees."""

    def order_of(self, *entries):
        order = services.open_order(self.cashier, kind="takeaway")
        for item, quantity in entries:
            services.add_item(order, item, self.cashier, quantity)
        return order, services.send_to_kitchen(order, self.cashier)

    def page(self, ticket, **extra):
        return self.client.get(reverse("restaurant:ticket", args=[ticket.pk]), {"lang": "ar", **extra})

    def feed(self):
        return json.loads(self.client.get(reverse("restaurant:kds_feed")).content)

    def test_with_nothing_set_everything_is_on_the_ticket_and_the_screen(self):
        self.assertEqual(kitchen_copy.no_kitchen_ids(), set())
        order, ticket = self.order_of((self.koshary, 1), (self.cola, 2))
        page = self.page(ticket)
        self.assertContains(page, 'data-ticket-line="D-KOSH"')
        self.assertContains(page, 'data-ticket-line="B-COLA"')
        self.assertEqual([line["name"] for line in self.feed()["tickets"][0]["lines"]], ["كشري كبير", "كولا كانز"])

    def test_a_mixed_order_prints_and_shows_only_its_kitchen_dishes_yet_every_line_is_sent(self):
        set_no_kitchen(self.owner, self.cola)
        order, ticket = self.order_of((self.koshary, 1), (self.cola, 2))
        page = self.page(ticket)
        self.assertContains(page, 'data-ticket-line="D-KOSH"')
        self.assertNotContains(page, 'data-ticket-line="B-COLA"')
        self.assertNotContains(page, "كولا كانز")
        self.assertContains(page, "autoprint")  # there is something to print
        cards = self.feed()["tickets"]
        self.assertEqual(len(cards), 1)
        self.assertEqual([line["name"] for line in cards[0]["lines"]], ["كشري كبير"])
        # the accounting side is the same as ever: both lines hold their ticket, so nothing is left «pending» on the order
        self.assertEqual(order.lines.filter(ticket__isnull=True).count(), 0)
        self.assertEqual(ticket.lines.count(), 2)
        self.assertIsNone(services.send_to_kitchen(order, self.cashier))  # nothing new to send

    def test_an_order_of_only_no_kitchen_dishes_prints_no_ticket_and_shows_on_no_screen(self):
        set_no_kitchen(self.owner, self.cola)
        order, ticket = self.order_of((self.cola, 2))
        self.assertEqual(KitchenTicket.objects.count(), 1)  # the send is recorded as before
        self.assertEqual(order.lines.filter(ticket__isnull=True).count(), 0)
        page = self.page(ticket, autoprint="1")
        self.assertContains(page, "data-ticket-empty")
        self.assertNotContains(page, "data-kitchen-ticket")
        self.assertNotContains(page, "window.addEventListener('load'")  # not even with ?autoprint=1: nothing to print
        self.assertEqual(self.feed()["tickets"], [])
        self.assertFalse(stations.shown_tickets().exists())  # so it never holds a station back either
        self.assertIsNone(stations.last_done())

    def test_a_void_of_a_no_kitchen_dish_does_not_reach_the_screen(self):
        set_no_kitchen(self.owner, self.cola)
        order, ticket = self.order_of((self.koshary, 1), (self.cola, 1))
        services.void_line(order.lines.get(item=self.cola), self.cashier, reason="غلط")
        self.assertEqual([line["name"] for line in self.feed()["tickets"][0]["lines"]], ["كشري كبير"])
        stations.finish_ticket(ticket)
        self.assertEqual(self.feed()["tickets"], [])  # finished, and no void of a kitchen dish left unseen

    def test_voiding_a_no_kitchen_dish_after_the_ticket_was_finished_brings_nothing_back(self):
        set_no_kitchen(self.owner, self.cola)
        order, ticket = self.order_of((self.koshary, 1), (self.cola, 1))
        stations.finish_ticket(ticket)
        self.assertEqual(self.feed()["tickets"], [])
        services.void_line(order.lines.get(item=self.cola), self.cashier, reason="غلط")
        self.assertEqual(self.feed()["tickets"], [])  # no void of a kitchen dish is waiting to be seen
        services.void_line(order.lines.get(item=self.koshary), self.cashier, reason="غلط")
        self.assertEqual([line["name"] for line in self.feed()["tickets"][0]["lines"]], ["كشري كبير"])  # a kitchen dish's void still reaches the screen

    def test_the_order_page_does_not_open_an_empty_ticket_after_a_send(self):
        set_no_kitchen(self.owner, self.cola)
        order = services.open_order(self.cashier, kind="takeaway")
        services.add_item(order, self.cola, self.cashier, 1)
        response = self.client.post(reverse("restaurant:order", args=[order.pk]), {"lang": "ar", "action": "send", "print": "1"})
        self.assertNotIn("/tickets/", response["Location"])
        services.add_item(order, self.koshary, self.cashier, 1)
        response = self.client.post(reverse("restaurant:order", args=[order.pk]), {"lang": "ar", "action": "send", "print": "1"})
        self.assertIn("/tickets/", response["Location"])

    def test_a_station_whose_dishes_are_all_off_the_kitchen_gets_an_empty_ticket_that_is_not_shown(self):
        from master_data.models import Category

        grill = Category.objects.create(category_code="G", name_ar="مشويات")
        drinks = Category.objects.create(category_code="D", name_ar="مشروبات")
        self.koshary.category, self.cola.category = grill, drinks
        self.koshary.save()
        self.cola.save()
        stations.save_station({"name_ar": "المشويات", "categories": [grill.pk]}, self.owner)
        stations.save_station({"name_ar": "التلاجة", "categories": [drinks.pk]}, self.owner)
        set_no_kitchen(self.owner, self.cola)
        order, first = self.order_of((self.koshary, 1), (self.cola, 1))
        self.assertEqual(len(first.batch), 2)
        self.assertEqual([card["station"] for card in self.feed()["tickets"]], ["المشويات"])
        self.assertTrue(kitchen_copy.printable(first.batch))
        self.assertFalse(kitchen_copy.printable([first.batch[1]]))

    def test_payment_totals_cash_and_stock_are_exactly_the_same_with_the_setting_on_and_off(self):
        def sale():
            self.add(self.koshary)
            self.add(self.cola, "2")
            self.pay_send()
            order = Order.objects.order_by("-pk").first()
            invoice = order.invoice
            lines = sorted((line.item.item_code, line.quantity, line.unit_sale_price, line.line_total_amount, line.line_cost_amount) for line in invoice.lines.all())
            cash = list(CashboxMovement.objects.filter(sales_invoice=invoice).values_list("cashbox__cashbox_code", "direction", "amount"))
            stock = list(StockMovement.objects.filter(sales_invoice=invoice).values_list("item__item_code", "quantity", "unit_cost"))
            self.assertTrue(all(line.ticket_id for line in order.lines.all()))  # every line was sent
            return (invoice.subtotal, invoice.total_amount, invoice.paid_now, invoice.remaining_due, lines, cash, stock), order

        before, _order = sale()
        set_no_kitchen(self.owner, self.cola)
        after, order = sale()
        self.assertEqual(before, after)
        self.assertEqual(before[:4], (D("100.00"), D("100.00"), D("100.00"), D("0.00")))
        self.assertEqual(before[6], [("B-COLA", D("2.000"), D("9.0000"))])
        self.assertEqual(self.stock(self.cola), D("6.000"))  # 10 − 2 − 2, once per sale
        self.assertEqual(order.tickets.count(), 1)


class KitchenCopySettingsTests(ButcherSetup):
    url_name = "restaurant:kitchen_copy"

    def test_who_cannot_view_invoices_is_refused_and_who_cannot_manage_items_only_looks(self):
        self.client.force_login(self.waiter)
        self.assertEqual(self.client.get(reverse(self.url_name)).status_code, 403)
        self.client.force_login(self.cashier)
        self.assertFalse(user_has_permission(self.cashier, "master_data.manage_items"))
        page = self.client.get(reverse(self.url_name))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "data-kitchen-copy-readonly")
        self.assertContains(page, "--kiosk-printing")
        response = self.client.post(reverse(self.url_name), {"lang": "ar", "shown": [self.cola.pk], "auto_kitchen": "on"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(SystemSetting.objects.filter(key__startswith="restaurant.").exists())

    def test_the_owner_saves_the_list_and_the_two_switches_and_it_is_audited(self):
        from audit.models import AuditLog

        self.client.force_login(self.owner)
        page = self.client.get(reverse(self.url_name))
        self.assertContains(page, 'data-kitchen-copy-row="B-COLA"')
        self.assertRegex(page.content.decode(), r'name="auto_kitchen" checked')  # on until switched off
        self.assertNotRegex(page.content.decode(), r'name="auto_receipt" checked')  # off until switched on
        shown = [self.koshary.pk, self.tea.pk, self.cola.pk]
        response = self.client.post(reverse(self.url_name), {"lang": "ar", "shown": shown, "kitchen": [self.koshary.pk, self.tea.pk], "auto_receipt": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(kitchen_copy.no_kitchen_ids(), {self.cola.pk})
        self.assertFalse(kitchen_copy.auto_print_kitchen())
        self.assertTrue(kitchen_copy.auto_print_receipt())
        self.assertEqual(json.loads(SystemSetting.objects.get(key="restaurant.no_kitchen_items").value), [self.cola.pk])
        log = AuditLog.objects.get(action="save_kitchen_copy")
        self.assertEqual((log.actor, log.after_data["no_kitchen"]), (self.owner, [self.cola.pk]))
        again = self.client.get(reverse(self.url_name))
        self.assertNotRegex(again.content.decode(), r'name="kitchen" value="%d" checked' % self.cola.pk)
        self.assertRegex(again.content.decode(), r'name="kitchen" value="%d" checked' % self.tea.pk)
        english = self.client.get(reverse(self.url_name), {"lang": "en"})
        self.assertContains(english, "Kitchen copy")
        self.assertContains(english, "--kiosk-printing")

    def test_saving_keeps_the_choice_for_an_item_the_page_did_not_list(self):
        set_no_kitchen(self.owner, self.cola)
        self.cola.active = False
        self.cola.save()
        self.client.force_login(self.owner)
        self.client.post(reverse(self.url_name), {"lang": "ar", "shown": [self.koshary.pk, self.tea.pk], "kitchen": [self.koshary.pk]})
        self.assertEqual(kitchen_copy.no_kitchen_ids(), {self.cola.pk, self.tea.pk})

    def test_a_broken_setting_value_means_everything_goes_to_the_kitchen(self):
        SystemSetting.objects.create(key="restaurant.no_kitchen_items", value="not json", data_type="json")
        self.assertEqual(kitchen_copy.no_kitchen_ids(), set())
        SystemSetting.objects.filter(key="restaurant.no_kitchen_items").update(value='{"a": 1}')
        self.assertEqual(kitchen_copy.no_kitchen_ids(), set())

    def test_the_board_and_the_stations_page_lead_to_it(self):
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse("restaurant:board")), "data-kitchen-copy-link")
        self.assertContains(self.client.get(reverse("restaurant:stations")), "data-kitchen-copy-link")


class AutoPrintTests(ButcherSetup):
    """§2: after «ادفع وابعت للمطبخ» the ticket prints by itself from a hidden frame of the counter's own page."""

    def sale(self, *dishes):
        for item in dishes:
            self.add(item)
        return self.pay_send()

    def test_on_by_default_a_paid_order_with_kitchen_dishes_prints_its_ticket_from_a_hidden_frame(self):
        response = self.sale(self.koshary)
        ticket = Order.objects.get().tickets.get()
        self.assertContains(response, f'data-counter-autoprint="ticket" src="/restaurant/tickets/{ticket.pk}/?lang=ar&amp;autoprint=1"')
        self.assertNotContains(response, 'data-counter-autoprint="receipt"')  # the receipt stays manual until switched on
        self.assertContains(response, 'data-counter-link="ticket"')  # the manual links stay as the fallback
        self.assertContains(response, 'data-counter-link="receipt"')
        self.assertNotContains(response, "window.open")
        self.assertNotContains(self.client.get(self.url), "data-counter-autoprint")  # shown once: the page after it has none

    def test_the_ticket_page_can_be_framed_by_the_counter_and_the_receipt_too(self):
        self.sale(self.koshary)
        ticket = Order.objects.get().tickets.get()
        self.assertEqual(self.client.get(reverse("restaurant:ticket", args=[ticket.pk]))["X-Frame-Options"], "SAMEORIGIN")
        invoice = Order.objects.get().invoice
        self.assertEqual(self.client.get(f"/print/sales/{invoice.pk}/?lang=ar&format=receipt")["X-Frame-Options"], "SAMEORIGIN")

    def test_switched_off_nothing_prints_by_itself_but_the_links_stay(self):
        set_no_kitchen(self.owner, kitchen_on=False)
        response = self.sale(self.koshary)
        self.assertNotContains(response, "data-counter-autoprint")
        self.assertContains(response, 'data-counter-link="ticket"')

    def test_an_order_of_only_no_kitchen_dishes_prints_no_ticket_by_itself_and_offers_no_ticket_link(self):
        set_no_kitchen(self.owner, self.cola)
        response = self.sale(self.cola)
        self.assertNotContains(response, "data-counter-autoprint")
        self.assertNotContains(response, 'data-counter-link="ticket"')
        self.assertContains(response, 'data-counter-link="receipt"')

    def test_a_mixed_order_prints_its_ticket_once(self):
        set_no_kitchen(self.owner, self.cola)
        response = self.sale(self.koshary, self.cola)
        self.assertContains(response, 'data-counter-autoprint="ticket"', count=1)

    def test_the_receipt_switch_adds_a_second_frame_that_loads_after_the_first(self):
        set_no_kitchen(self.owner, receipt_on=True)
        response = self.sale(self.koshary)
        invoice = Order.objects.get().invoice
        page = response.content.decode()
        self.assertIn('data-counter-autoprint="ticket" src="/restaurant/tickets/', page)
        self.assertIn(f'data-counter-autoprint="receipt" data-src="/print/sales/{invoice.pk}/?lang=ar&amp;format=receipt&amp;autoprint=1"', page)  # no src yet: the script loads it
        set_no_kitchen(self.owner, self.cola, receipt_on=True)
        only_receipt = self.sale(self.cola)  # nothing for the kitchen: the receipt is the only frame, so it loads at once
        self.assertNotContains(only_receipt, 'data-counter-autoprint="ticket"')
        self.assertContains(only_receipt, 'data-counter-autoprint="receipt" src="/print/sales/')

    def test_only_a_paid_order_prints_by_itself_a_send_only_does_not(self):
        self.add(self.koshary)
        response = self.post({"action": "send"}, follow=True)
        self.assertNotContains(response, "data-counter-autoprint")
        self.assertContains(response, 'data-counter-link="ticket"')


class ReprintLastTests(ButcherSetup):
    """§3: «اطبع آخر أوردر» stays on the counter after a paid order, for the user who made it."""

    def test_there_is_no_button_before_a_paid_order_nor_after_an_unpaid_send(self):
        self.assertNotContains(self.client.get(self.url), "data-counter-reprint")
        self.add(self.koshary)
        self.post({"action": "send"})
        self.assertNotContains(self.client.get(self.url), "data-counter-reprint")

    def test_after_a_paid_order_the_receipt_and_the_ticket_can_be_printed_again_at_any_time(self):
        self.add(self.koshary)
        self.pay_send()
        order = Order.objects.get()
        page = self.client.get(self.url)  # the banner is gone by now; the buttons stay
        self.assertNotContains(page, "data-counter-done")
        self.assertContains(page, f'href="/print/sales/{order.invoice.pk}/?lang=ar&amp;format=receipt&amp;autoprint=1" target="_blank" rel="noopener" data-counter-reprint="receipt"')
        self.assertContains(page, f'href="/restaurant/tickets/{order.tickets.get().pk}/?lang=ar&amp;autoprint=1" target="_blank" rel="noopener" data-counter-reprint="kitchen"')
        self.assertContains(page, "اطبع آخر أوردر")
        self.assertContains(self.client.get(self.url, {"lang": "en"}), "Print last order")

    def test_the_next_paid_order_replaces_it(self):
        self.add(self.koshary)
        self.pay_send()
        self.add(self.tea)
        self.pay_send()
        newest = Order.objects.order_by("-pk").first()
        page = self.client.get(self.url)
        self.assertContains(page, f"/print/sales/{newest.invoice.pk}/")
        self.assertEqual(page.content.decode().count('data-counter-reprint="receipt"'), 1)

    def test_a_no_kitchen_only_order_offers_the_receipt_but_no_ticket(self):
        set_no_kitchen(self.owner, self.cola)
        self.add(self.cola)
        self.pay_send()
        page = self.client.get(self.url)
        self.assertContains(page, 'data-counter-reprint="receipt"')
        self.assertNotContains(page, 'data-counter-reprint="kitchen"')

    def test_it_is_this_users_own_last_order_only(self):
        self.add(self.koshary)
        self.pay_send()
        other = person(RoleCode.CASHIER, "butcher_other")
        self.client.force_login(other)
        self.assertNotContains(self.client.get(self.url), "data-counter-reprint")
        session = self.client.session  # even a copied session value shows nothing: the invoice must be this user's
        session["restaurant_counter_last"] = json.dumps({"invoice": SalesInvoice.objects.get().pk, "number": "R-1", "invoice_number": "X", "tickets": []})
        session.save()
        self.assertNotContains(self.client.get(self.url), "data-counter-reprint")

    def test_without_the_right_to_view_invoices_there_is_no_receipt_button(self):
        self.add(self.koshary)
        self.pay_send()
        RolePermission.objects.filter(role__code=RoleCode.CASHIER, permission__code="sales.view_sales_invoices").delete()
        page = self.client.get(self.url)
        self.assertNotContains(page, 'data-counter-reprint="receipt"')


class TodaySalesTests(ButcherSetup):
    """§4: «مبيعات النهارده» links to the sales report for today (its own date filter) and shows the user's count and total."""

    def test_a_seller_sees_the_link_for_today_and_their_own_count_and_total(self):
        from django.utils import timezone

        today = timezone.localdate().isoformat()
        page = self.client.get(self.url)
        self.assertContains(page, f'href="{reverse("reports:sales")}?lang=ar&amp;date_from={today}&amp;date_to={today}" data-counter-today-link')
        self.assertContains(page, "مبيعاتك النهارده: 0 فاتورة")
        self.add(self.koshary)
        self.add(self.cola, "2")
        self.pay_send()
        page = self.client.get(self.url)
        self.assertContains(page, "مبيعاتك النهارده: 1 فاتورة · 100.00")
        self.assertContains(self.client.get(self.url, {"lang": "en"}), "Today&#x27;s sales")
        report = self.client.get(f"{reverse('reports:sales')}?date_from={today}&date_to={today}")
        self.assertContains(report, SalesInvoice.objects.get().invoice_number)

    def test_without_the_reports_right_the_link_is_hidden_but_the_users_own_figures_stay(self):
        RolePermission.objects.filter(role__code=RoleCode.CASHIER, permission__code="reports.view_sales_report").delete()
        page = self.client.get(self.url)
        self.assertNotContains(page, "data-counter-today-link")
        self.assertContains(page, "data-counter-today")

    def test_a_waiter_who_cannot_sell_sees_neither(self):
        self.client.force_login(self.waiter)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "data-counter-today")
