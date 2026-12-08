"""R-WEIGHT-001 «البيع بالوزن»: a butcher's till sells by the kilo.

What these pin: which items count as weighed, the weight sheet's sums (an amount becomes a weight, the price never moves, the real total is
shown), the scale-label reader (python and the till's script agree), the settings page, and, with explicit figures, that a weighed sale
posts exactly what the sales services post for any decimal quantity: the invoice, the cashbox movement and the stock movement.
No schema, posting, cost or ledger code changed for this feature, so the financial tests are equalities with plain arithmetic.
"""

import json
import shutil
import subprocess
from decimal import Decimal as D

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from barcode.services import item_catalog
from barcode.symbology import ean13_check_digit, internal_ean13
from barcode.weighing import (DEFAULT_SCALE, SCALE_KEY, build_scale_config, find_scale_item, is_weighed, parse_scale_barcode, resolve_scale_label, scale_config,
                              scale_problem, total_for, weight_for_amount)
from cashboxes.models import CashboxMovement
from cashboxes.services import get_cashbox_balance
from hesba_testing.factories import make_cashbox, make_item, make_location, make_seeded_role, make_user, make_user_profile, open_test_shift, stock_in
from inventory.models import StockMovement
from inventory.services import recalculate_item_average_cost
from master_data.models import Item
from permissions.models import RoleCode
from reports.tests_dashboard import prepared_client
from settings_core.models import SystemSetting

from .models import SalesInvoice
from .tests_pos import PosTests

BUTTONS = reverse("sales:pos_buttons")
POS = reverse("sales:pos")


def person(role_code, username):
    user = make_user(username=username)
    make_user_profile(user=user, role=make_seeded_role(role_code))
    return user


def label(prefix, plu, value):
    """A scale's EAN-13 with its real check digit: ``prefix`` + ``plu`` + ``value`` (digits as printed) + check."""

    first12 = f"{prefix}{plu}{value}"
    assert len(first12) == 12, first12
    return first12 + ean13_check_digit(first12)


PRICE_SCALE = dict(DEFAULT_SCALE, value="price", value_decimals=2)


class WeighedUnitTests(SimpleTestCase):
    def test_the_units_a_shop_writes_for_a_kilo_are_weighed(self):
        for unit in ("kg", "KG", "Kg.", " k g ", "kilo", "Kilo", "kilogram", "Kilogram", "كجم", "كجم.", "ك.ج.م", "كيلو", "كِيلو", "كيلوجرام", "كيلو جرام", "كغ", "ك", " ك "):
            with self.subTest(unit=unit):
                self.assertTrue(is_weighed(unit))

    def test_every_other_unit_is_not(self):
        for unit in ("unit", "piece", "قطعة", "", None, "g", "جرام", "box", "علبة", "ton", "طن", "لتر", "kgs", "كيلوهات", "كراتين"):
            with self.subTest(unit=unit):
                self.assertFalse(is_weighed(unit))

    def test_an_item_is_judged_by_its_unit(self):
        self.assertTrue(is_weighed(Item(unit="كيلو")))
        self.assertFalse(is_weighed(Item()))  # the default unit is "unit"

    def test_an_amount_becomes_a_weight_and_the_real_total_is_what_it_costs(self):
        weight = weight_for_amount("200", "380")
        self.assertEqual(weight, D("0.526"))  # 200 / 380 = 0.52631...
        self.assertEqual(total_for(weight, "380"), D("199.88"))  # never altered to hit 200: the price stays 380 and the total is honest
        self.assertEqual(total_for("1.250", "380.00"), D("475.00"))
        self.assertEqual(weight_for_amount("0.01", "20"), D("0.001"))  # 0.0005 rounds half up, not to even
        self.assertEqual(weight_for_amount("1", "800"), D("0.001"))  # 0.00125
        self.assertIsNone(weight_for_amount("0", "380"))
        self.assertIsNone(weight_for_amount("200", "0"))
        self.assertIsNone(weight_for_amount("abc", "380"))
        self.assertEqual(total_for("0.0005", "1000"), D("0.50"))


class ScaleLabelTests(TestCase):
    def setUp(self):
        prepared_client()

    def test_a_weight_label_is_read_with_its_check_digit(self):
        code = label("20", "00012", "01250")
        self.assertEqual(len(code), 13)
        parsed = parse_scale_barcode(code, DEFAULT_SCALE)
        self.assertEqual((parsed["prefix"], parsed["plu"], parsed["key"], parsed["kind"], parsed["value"]), ("20", "00012", "2000012", "weight", D("1.250")))
        self.assertEqual(parse_scale_barcode(label("27", "04321", "00500"), DEFAULT_SCALE)["value"], D("0.500"))  # any configured prefix, 20 to 29

    def test_a_price_label_carries_money_with_two_decimals(self):
        parsed = parse_scale_barcode(label("21", "00012", "20000"), PRICE_SCALE)
        self.assertEqual((parsed["kind"], parsed["value"]), ("price", D("200.00")))

    def test_what_is_not_a_label_is_none_so_it_is_looked_up_as_an_ordinary_barcode(self):
        good = label("20", "00012", "01250")
        wrong_check = good[:12] + str((int(good[12]) + 1) % 10)
        self.assertIsNone(parse_scale_barcode(wrong_check, DEFAULT_SCALE))
        self.assertIsNone(parse_scale_barcode(label("30", "00012", "01250"), DEFAULT_SCALE))  # 30 is not a configured prefix
        self.assertIsNone(parse_scale_barcode(label("20", "00012", "01250"), dict(DEFAULT_SCALE, enabled=False)))
        self.assertIsNone(parse_scale_barcode(label("20", "00012", "00000"), DEFAULT_SCALE))  # no weight in it
        for code in ("", "123", "200001201250", "20000120125099", "20000a2012509", good[:-1] + "x", None):
            with self.subTest(code=code):
                self.assertIsNone(parse_scale_barcode(code, DEFAULT_SCALE))

    def test_the_item_is_found_by_prefix_and_plu_as_its_barcode(self):
        coffee = make_item(item_code="LAMB", item_name="ضأن", barcode="2000012", unit="كيلو", default_sale_price="380.00")
        make_item(item_code="00012", item_name="مش ده", unit="كيلو")  # the barcode wins over a code
        parsed = parse_scale_barcode(label("20", "00012", "01250"))
        self.assertEqual(find_scale_item(parsed), coffee)
        self.assertEqual(resolve_scale_label(label("20", "00012", "01250")), (coffee, D("1.250")))

    def test_the_item_is_found_by_its_code_as_printed_or_without_leading_zeros(self):
        printed = make_item(item_code="00007", item_name="كفتة", unit="كيلو")
        bare = make_item(item_code="9", item_name="كبدة", unit="كيلو")
        self.assertEqual(resolve_scale_label(label("23", "00007", "00750")), (printed, D("0.750")))
        self.assertEqual(resolve_scale_label(label("23", "00009", "00750")), (bare, D("0.750")))
        self.assertIsNone(resolve_scale_label(label("23", "00011", "00750")))  # no such item: «مفيش صنف بالكود ده»
        make_item(item_code="00015", item_name="علبة", unit="unit")  # sold by the piece: a scale label never names it by its code
        self.assertIsNone(resolve_scale_label(label("23", "00015", "00750")))
        Item.objects.create(item_code="", item_name="من غير كود")  # an empty code is never what "00000" stands for
        self.assertIsNone(resolve_scale_label(label("23", "00000", "00750")))

    def test_a_price_label_gives_the_weight_the_amount_buys_at_the_items_price(self):
        meat = make_item(item_code="00012", item_name="لحمة", unit="كيلو", default_sale_price="380.00")
        item, quantity = resolve_scale_label(label("21", "00012", "20000"), config=PRICE_SCALE)
        self.assertEqual((item, quantity), (meat, D("0.526")))
        self.assertEqual(total_for(quantity, meat.default_sale_price), D("199.88"))
        self.assertIsNone(resolve_scale_label(label("21", "00012", "20000"), config=PRICE_SCALE, unit_price_of=lambda item: D("0.00")))  # no price: no weight

    def test_a_shops_own_internal_barcode_is_an_item_not_a_label(self):
        # assign_missing_barcodes writes prefix 20 with a valid check digit: the exact barcode always comes first
        own = make_item(item_code="OWN", item_name="صنف", barcode=internal_ean13(15), unit="كيلو")
        make_item(item_code="00000", item_name="مش ده", unit="كيلو")
        self.assertIsNotNone(parse_scale_barcode(own.barcode, DEFAULT_SCALE))  # it does look like a label...
        self.assertIsNone(resolve_scale_label(own.barcode))  # ...but it is the item whose barcode it is, so the till takes it as that item

    def test_the_settings_must_make_thirteen_digits(self):
        self.assertIsNone(scale_problem(DEFAULT_SCALE))
        self.assertEqual(scale_problem(dict(DEFAULT_SCALE, plu_digits=6)), "length")
        self.assertEqual(scale_problem(dict(DEFAULT_SCALE, plu_digits=3)), "plu")
        self.assertEqual(scale_problem(dict(DEFAULT_SCALE, prefixes=["20", "300"])), "prefix")
        self.assertEqual(scale_problem(dict(DEFAULT_SCALE, prefixes=["ab"])), "prefix")
        self.assertEqual(scale_problem(dict(DEFAULT_SCALE, value="length")), "value")
        self.assertEqual(scale_problem(dict(DEFAULT_SCALE, value_decimals=5)), "decimals")
        self.assertIsNone(scale_problem(dict(DEFAULT_SCALE, prefixes=["2"], plu_digits=6, value_digits=5)))  # 1 + 6 + 5 + 1

    def test_without_a_saved_setting_the_defaults_apply_and_a_broken_one_is_ignored(self):
        self.assertEqual(scale_config(), DEFAULT_SCALE)
        SystemSetting.objects.create(key=SCALE_KEY, value="not json", data_type=SystemSetting.DataType.JSON, active=True)
        self.assertEqual(scale_config(), DEFAULT_SCALE)
        SystemSetting.objects.filter(key=SCALE_KEY).update(value=json.dumps(dict(DEFAULT_SCALE, plu_digits=6)))  # 2 + 6 + 5 + 1 is 14
        self.assertEqual(scale_config(), DEFAULT_SCALE)

    def test_the_catalog_flags_weighed_items_only(self):
        lamb = make_item(item_code="LAMB", item_name="ضأن", unit="كيلو", default_sale_price="380.00")
        rice = make_item(item_code="RICE", item_name="أرز", default_sale_price="38.00")
        rows = {row["code"]: row for row in item_catalog(sale_prices=True)}
        self.assertIs(rows["LAMB"]["weighed"], True)
        self.assertNotIn("weighed", rows["RICE"])  # another row is exactly as before
        self.assertEqual(set(rows["RICE"]), {"id", "code", "barcode", "label", "price"})
        self.assertEqual((lamb.unit, rice.unit), ("كيلو", "unit"))


class ScriptParityTests(TestCase):
    """The till's script reads labels with the same rules as barcode.weighing: the same weight in grams, to the gram, for the same label."""

    CASES = (
        # (scale config, plu, value digits, the item's price per kilo)
        (DEFAULT_SCALE, "00012", "01250", "380.00"),
        (DEFAULT_SCALE, "00013", "00001", "380.00"),
        (PRICE_SCALE, "00014", "20000", "380.00"),  # 200.00 at 380 = 0.526
        (PRICE_SCALE, "00015", "00005", "20.00"),  # 0.05 at 20 = 0.0025: half up, 0.003
        (dict(DEFAULT_SCALE, value_decimals=4), "00016", "12345", "100.00"),  # 1.2345 kg: half up, 1.235
        (dict(DEFAULT_SCALE, value_decimals=2), "00017", "00250", "100.00"),  # 2.50 kg
        (PRICE_SCALE, "00018", "99999", "0.50"),  # 999.99 at 0.50 is over 999 kg: refused
    )

    def test_python_and_the_script_agree_on_every_label(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = finders.find("hesba/js/weight_sheet.js")
        python, for_script = [], []
        for index, (config, plu, digits, price) in enumerate(self.CASES):
            make_item(item_code=plu, item_name=f"صنف {index}", unit="كيلو", default_sale_price=price)
            code = label("20", plu, digits)
            found = resolve_scale_label(code, config=config)
            python.append(int(found[1] * 1000) if found else 0)
            for_script.append({"code": code, "config": config, "price": price})
        # a label with a bad check digit is read as no label by both
        bad = label("20", "00012", "01250")
        bad = bad[:12] + str((int(bad[12]) + 1) % 10)
        for_script.append({"code": bad, "config": DEFAULT_SCALE, "price": "380.00"})
        python.append(0)
        program = """
          global.window = {}; global.document = { querySelector: function () { return null; }, getElementById: function () { return null; } };
          require(process.argv[1]);
          var W = window.HesbaWeight, out = [];
          JSON.parse(process.argv[2]).forEach(function (c) {
            var parsed = W.parseScale(c.code, c.config);
            out.push(parsed ? W.scaleMilli(parsed, W.cents(c.price)) : 0);
          });
          console.log(JSON.stringify(out));
        """
        run = subprocess.run([node, "-e", program, script, json.dumps(for_script)], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), python)
        self.assertEqual(python[:6], [1250, 1, 526, 3, 1235, 2500])
        self.assertEqual(python[6:], [0, 0])

    def test_the_sheets_sums_are_the_servers(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = finders.find("hesba/js/weight_sheet.js")
        program = """
          global.window = {}; global.document = { querySelector: function () { return null; }, getElementById: function () { return null; } };
          require(process.argv[1]);
          var W = window.HesbaWeight;
          var priceCents = W.cents('380.00'), milli = W.ratio(W.units('200', 2) * 1000, priceCents);
          console.log(JSON.stringify({ milli: W.milliText(milli), total: W.moneyText(W.totalCents(milli, priceCents)),
            typed: W.milliText(W.units('1,250', 3)), arabic: W.units('١٫٢٥٠', 3), places: W.units('1.2345', 3), bad: W.units('abc', 3), empty: W.units('', 3),
            whole: W.units('2', 3), halfUp: W.milliText(W.ratio(W.units('1', 2) * 1000, W.cents('800.00'))),
            lines: [[1250, 38070], [100, 4605], [52, 22625], [750, 38000], [526, 38000]].map(function (c) { return W.totalCents(c[0], c[1]); }) }));
        """
        run = subprocess.run([node, "-e", program, script], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), {"milli": "0.526", "total": "199.88", "typed": "1.250", "arabic": 1250, "places": "places", "bad": None, "empty": None,
                                                   "whole": 2000, "halfUp": "0.001",
                                                   # 1.250 x 380.70 = 475.875, 0.100 x 46.05 = 4.605, 0.052 x 226.25 = 11.765: half up, as money_round; a float product says 4.60 and 11.76
                                                   "lines": [47588, 461, 1177, 28500, 19988]})


class ScaleSettingsPageTests(TestCase):
    def setUp(self):
        prepared_client(sub_activity="grocery")
        self.owner = person(RoleCode.OWNER, "ws_owner")
        self.client.force_login(self.owner)

    def save(self, **data):
        form = {"lang": "ar", "action": "scale", "scale_enabled": "1", "scale_prefixes": "20, 21", "scale_plu": "5", "scale_value": "weight", "scale_value_digits": "5",
                "scale_decimals": "3", **data}
        return self.client.post(BUTTONS, form)

    def test_the_page_shows_the_defaults_in_both_languages(self):
        page = self.client.get(BUTTONS, {"lang": "ar"})
        self.assertContains(page, "data-pos-scale")
        self.assertContains(page, 'value="20, 21, 22, 23, 24, 25, 26, 27, 28, 29"')
        self.assertContains(page, "باركود الميزان")
        english = self.client.get(BUTTONS, {"lang": "en"})
        self.assertContains(english, "Scale labels")
        self.assertContains(english, "Read scale labels")

    def test_saving_keeps_the_choice(self):
        response = self.save(scale_prefixes="25 , 26", scale_value="price", scale_decimals="2")
        self.assertEqual(response.status_code, 302)
        saved = json.loads(SystemSetting.objects.get(key=SCALE_KEY).value)
        self.assertEqual(saved, {"enabled": True, "prefixes": ["25", "26"], "plu_digits": 5, "value": "price", "value_digits": 5, "value_decimals": 2})
        self.assertEqual(scale_config(), saved)
        self.save(scale_enabled="")  # unticked: reading is off
        self.assertFalse(scale_config()["enabled"])
        page = self.client.get(BUTTONS, {"lang": "ar"})
        self.assertNotContains(page, "data-scale-enabled checked")

    def test_lengths_that_do_not_make_thirteen_are_refused_and_nothing_is_saved(self):
        response = self.save(scale_value_digits="4", scale_prefixes="20")  # 2 + 5 + 4 + 1 = 12
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "لازم يبقوا 13 رقم بالظبط")
        self.assertContains(response, 'name="scale_value_digits" type="number" min="3" max="7" value="4"')  # what was typed comes back
        self.assertFalse(SystemSetting.objects.filter(key=SCALE_KEY).exists())
        english = self.save(lang="en", scale_plu="6")
        self.assertContains(english, "must be exactly 13 digits")
        self.assertFalse(SystemSetting.objects.filter(key=SCALE_KEY).exists())

    def test_other_bad_values_are_refused_with_their_own_message(self):
        for data, message in (({"scale_prefixes": ""}, "البادئات لازم تكون أرقام"), ({"scale_prefixes": "20,2"}, "البادئات لازم تكون أرقام"),
                              ({"scale_prefixes": "ab"}, "البادئات لازم تكون أرقام"), ({"scale_plu": "3", "scale_value_digits": "7"}, "من 4 لـ 6"),
                              ({"scale_value": "length"}, "اختار وزن أو سعر"), ({"scale_decimals": "9"}, "مش مظبوط")):
            with self.subTest(data=data):
                response = self.save(**data)
                self.assertContains(response, message)
        self.assertFalse(SystemSetting.objects.filter(key=SCALE_KEY).exists())

    def test_without_the_right_to_manage_items_it_is_refused(self):
        cashier = person(RoleCode.CASHIER, "ws_cashier")
        self.client.force_login(cashier)
        self.assertEqual(self.client.get(BUTTONS).status_code, 403)
        self.assertEqual(self.save().status_code, 403)
        self.assertFalse(SystemSetting.objects.filter(key=SCALE_KEY).exists())
        self.client.logout()
        self.assertEqual(self.client.get(BUTTONS).status_code, 302)  # signed out: the login page


class WeighedSaleTests(TestCase):
    """A weighed sale is an ordinary sale of a decimal quantity: figures through the services, not recomputed by this feature."""

    def setUp(self):
        prepared_client()
        self.cashier = person(RoleCode.CASHIER, "ws_till")
        self.client.force_login(self.cashier)
        self.location = make_location(location_code="SHOP", is_default=True)
        self.cashbox = make_cashbox(cashbox_code="TILL", is_default=True)
        open_test_shift(self.cashier, self.cashbox)
        self.lamb = make_item(item_code="LAMB", item_name="لحمة ضأن", unit="كيلو", default_sale_price="380.00")
        stock_in(self.lamb, self.location, 10, "250.00", movement_date=timezone.localdate())
        recalculate_item_average_cost(self.lamb)

    def sell(self, quantity, tendered="500"):
        return PosTests.sell(self, [(self.lamb, quantity, "380.00")], tendered)

    def test_one_kilo_and_a_quarter_sells_for_475_and_takes_exactly_that_from_stock(self):
        self.sell("1.250")
        invoice = SalesInvoice.objects.get()
        self.assertEqual((invoice.status, invoice.subtotal, invoice.total_amount, invoice.paid_now, invoice.remaining_due),
                         ("posted", D("475.00"), D("475.00"), D("475.00"), D("0.00")))
        line = invoice.lines.get()
        self.assertEqual((line.quantity, line.unit_sale_price, line.line_total_amount), (D("1.250"), D("380.00"), D("475.00")))
        self.assertEqual((line.unit_cost, line.line_cost_amount, line.line_profit_amount), (D("250.0000"), D("312.50"), D("162.50")))  # 1.25 x the cost the stock carries
        self.assertEqual(get_cashbox_balance(self.cashbox), D("475.00"))
        cash = CashboxMovement.objects.get(sales_invoice=invoice)
        self.assertEqual((cash.cashbox, cash.direction, cash.amount), (self.cashbox, "in", D("475.00")))
        out = StockMovement.objects.get(sales_invoice=invoice)
        self.assertEqual((out.item, out.location, abs(out.quantity), out.unit_cost), (self.lamb, self.location, D("1.250"), D("250.0000")))
        self.assertEqual(out.movement_type, "sale_out")

    def test_the_amount_mode_sells_the_weight_it_worked_out_at_the_real_total(self):
        weight = weight_for_amount("200", "380.00")
        self.assertEqual(weight, D("0.526"))
        self.sell(str(weight))
        invoice = SalesInvoice.objects.get()
        self.assertEqual(invoice.lines.get().unit_sale_price, D("380.00"))  # the price was never bent to reach 200
        self.assertEqual((invoice.total_amount, invoice.paid_now), (D("199.88"), D("199.88")))
        self.assertEqual(get_cashbox_balance(self.cashbox), D("199.88"))
        out = StockMovement.objects.get(sales_invoice=invoice)
        self.assertEqual((abs(out.quantity), out.unit_cost), (D("0.526"), D("250.0000")))

    def test_a_price_that_lands_on_half_a_piastre_rounds_up_and_the_exact_amount_is_accepted(self):
        # the cart's money is whole piastres, half up, line by line (pos.js lineCents), so the pre-filled «المدفوع» equals the invoice
        cases = (("1.250", "380.70", D("475.88")), ("0.100", "46.05", D("4.61")), ("0.052", "226.25", D("11.77")))
        for index, (quantity, price, total) in enumerate(cases):
            with self.subTest(quantity=quantity, price=price):
                self.assertEqual(total_for(quantity, price), total)
                item = make_item(item_code=f"HALF{index}", item_name=f"نصف قرش {index}", unit="كيلو", default_sale_price=price)
                stock_in(item, self.location, 10, "100.00", movement_date=timezone.localdate())
                recalculate_item_average_cost(item)
                PosTests.sell(self, [(item, quantity, price)], str(total))  # a walk-in pays exactly what the cart shows: nothing owed, so it posts
                invoice = SalesInvoice.objects.get(lines__item=item)
                self.assertEqual((invoice.total_amount, invoice.paid_now, invoice.remaining_due), (total, total, D("0.00")))

    def test_the_cart_never_totals_a_line_with_a_float_product(self):
        with open(finders.find("hesba/js/pos.js"), encoding="utf-8") as handle:
            script = handle.read()
        self.assertNotIn("money(num(row.qty) * num(row.price))", script)
        self.assertIn("return weigh && weigh.totalCents ? weigh.totalCents(milli, cents)", script)
        self.assertEqual(script.count("lineCents(row) / 100"), 3)  # the line's cell (twice) and the tax net
        self.assertIn("return sum + lineCents(row); }, 0) / 100", script)  # the subtotal adds whole piastres

    def test_a_longer_weight_is_cut_to_three_places_by_the_tills_own_rule(self):
        self.sell("1.2504")
        self.assertEqual(SalesInvoice.objects.get().lines.get().quantity, D("1.250"))  # parse_cart keeps three places, as before; the sheet never sends more

    def test_more_than_the_stock_holds_is_refused_whole(self):
        before = StockMovement.objects.count()
        self.sell("10.500", tendered="5000")
        self.assertFalse(SalesInvoice.objects.exists())
        self.assertEqual(StockMovement.objects.count(), before)
        self.assertEqual(get_cashbox_balance(self.cashbox), D("0.00"))


class WeighedPageTests(TestCase):
    def setUp(self):
        prepared_client()
        self.cashier = person(RoleCode.CASHIER, "wp_till")
        self.client.force_login(self.cashier)
        make_location(location_code="SHOP", is_default=True)
        open_test_shift(self.cashier, make_cashbox(cashbox_code="TILL", is_default=True))
        self.lamb = make_item(item_code="LAMB", item_name="لحمة ضأن", unit="كيلو", default_sale_price="380.00")
        self.rice = make_item(item_code="RICE", item_name="أرز", default_sale_price="38.00")

    def test_the_till_carries_the_weighed_flag_the_scale_settings_and_the_sheet(self):
        for lang, sheet_title, by_amount in (("ar", "الوزن بالكيلو", "بالمبلغ"), ("en", "Weight in kg", "By amount")):
            with self.subTest(lang=lang):
                page = self.client.get(POS, {"lang": lang})
                catalog = {row["code"]: row for row in page.context["catalog"]}
                self.assertIs(catalog["LAMB"]["weighed"], True)
                self.assertNotIn("weighed", catalog["RICE"])
                self.assertContains(page, '"weighed": true')
                self.assertEqual(page.context["scale_config"], DEFAULT_SCALE)
                self.assertContains(page, 'id="hs-scale-config"')
                self.assertContains(page, '"prefixes": ["20", "21"')
                self.assertContains(page, "data-weight-sheet")
                self.assertContains(page, sheet_title)
                self.assertContains(page, by_amount)
                self.assertContains(page, 'weight_sheet.js?v=weight-1')
                html = page.content.decode()
                self.assertLess(html.index("weight_sheet.js"), html.index("hesba/js/pos.js"))  # the sheet's script first: pos.js reads window.HesbaWeight
                self.assertGreater(html.index("data-weight-sheet"), html.index("</form>"))  # outside the till's form: its Enter never pays

    def test_a_saved_scale_setting_reaches_the_page(self):
        SystemSetting.objects.create(key=SCALE_KEY, value=json.dumps(dict(DEFAULT_SCALE, prefixes=["25"], value="price", value_decimals=2)),
                                     data_type=SystemSetting.DataType.JSON, active=True)
        config = self.client.get(POS, {"lang": "ar"}).context["scale_config"]
        self.assertEqual((config["prefixes"], config["value"], config["value_decimals"]), (["25"], "price", 2))

    def test_the_script_asks_for_the_weight_and_keeps_every_weighing_its_own_line(self):
        with open(finders.find("hesba/js/pos.js"), encoding="utf-8") as handle:
            script = handle.read()
        self.assertIn("if (item.weighed && !unit && qty === undefined && price === undefined && weigh && weigh.ready()) { askWeight(item); return; }", script)
        self.assertIn("auto: null, weighed: true", script)  # a customer's price list never re-prices a weighed line
        enter = script[script.index("if (event.key !== 'Enter') { return; }"):]
        enter = enter[:enter.index("});")]
        self.assertLess(enter.index("byCode[code]"), enter.index("scaleLabel(code)"))  # an ordinary barcode (a shop's own prefix 20 one too) wins over a label
        self.assertLess(enter.index("scaleLabel(code)"), enter.index("else if (pick)"))
        self.assertIn("document.querySelector('dialog[open][data-weight-sheet]')", script)  # F9 pays nothing behind the sheet
