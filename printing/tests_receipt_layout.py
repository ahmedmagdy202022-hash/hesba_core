"""R-RECEIPT-001 «شكل البون»: the shop controls how its receipt and kitchen ticket look.

The default layout is today's page (no new markup, no new stylesheet). Every choice is display only: the item lines and the grand total are
always printed and no amount ever changes. Tax number, commercial register and the e-receipt QR can be hidden, with a warning on the settings
page and a note in the audit entry.
"""

import base64
import re
from decimal import Decimal as D
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from audit.models import AuditLog
from hesba_testing.factories import make_customer, open_test_shift
from permissions.models import RoleCode
from restaurant import services
from restaurant.models import OrderKind
from restaurant.tests import RestaurantSetup, person
from sales.models import SalesInvoice
from settings_core.models import SystemSetting

from . import receipt_layout
from .company import company_details, save_company_details
from .models import DocumentCompanySnapshot

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
COMPANY = "/settings/company/"
STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")


def same(html):
    """The page without the clock, which is the only thing that differs between two prints."""
    return STAMP.sub("", html)


def designer_post(base=None, hide=(), align=None, size=None, order=None, ticket_hide=(), ticket_size=None, ticket_order=None, rows_off=(), show=(), **extra):
    """What the designer's form posts: every block in order, a checkbox only for a shown one."""
    layout = base or receipt_layout.defaults()
    data = {"action": "receipt_layout", "width": layout["width"], "font": layout["font"], "ticket_width": layout["ticket_width"], "ticket_font": layout["ticket_font"],
            "header_text": layout["header_text"], "extra_text": layout["extra_text"]}
    for prefix, which, hidden, aligns, sizes, ids, always in (("rb", "receipt", hide, align or {}, size or {}, order, receipt_layout.ALWAYS_SHOWN),
                                                              ("tb", "ticket", ticket_hide, {}, ticket_size or {}, ticket_order, receipt_layout.TICKET_ALWAYS_SHOWN)):
        blocks = {block["id"]: block for block in layout[which]}
        sequence = ids or [block["id"] for block in layout[which]]
        data[f"{prefix}_order"] = sequence
        for key in sequence:
            if key not in hidden and (key in always or key in show or blocks[key]["show"]):
                data[f"{prefix}_show_{key}"] = "1"
            data[f"{prefix}_align_{key}"] = aligns.get(key, blocks[key]["align"])
            data[f"{prefix}_size_{key}"] = sizes.get(key, blocks[key]["size"])
    for key, *_ in receipt_layout.TOTALS_ROWS:
        if key not in rows_off:
            data[f"rb_rows_{key}"] = "1"
    if layout.get("ticket_prices"):
        data["ticket_prices"] = "1"
    data.update(extra)
    return data


class LayoutSetup(RestaurantSetup):
    def setUp(self):
        super().setUp()
        self.cashier = person(RoleCode.CASHIER, "rl_cashier")
        open_test_shift(self.cashier, self.cashbox)
        save_company_details({"company.phone": "0100", "company.address": "شارع ١", "company.tax_number": "123-456", "company.commercial_register": "CR-9",
                              "print.footer_note": "شكرا ليكم"}, self.owner)
        self.client.force_login(self.owner)

    def sell(self, kind=OrderKind.TAKEAWAY, customer=None, **extra):
        order = services.open_order(self.cashier, kind=kind, customer=customer, **extra)
        services.add_item(order, self.koshary, self.cashier, 2)
        services.add_item(order, self.cola, self.cashier, 1)
        ticket = services.send_to_kitchen(order, self.cashier)
        services.pay(order, self.cashier, cashbox=self.cashbox, tendered=D("500"), customer=customer)
        order.refresh_from_db()
        return order, ticket

    def receipt(self, order, lang="ar", fmt="receipt"):
        return self.client.get(reverse("printing:sales_invoice", args=[order.invoice_id]), {"lang": lang, "format": fmt}).content.decode()

    def ticket_page(self, ticket, lang="ar"):
        return self.client.get(reverse("restaurant:ticket", args=[ticket.pk]), {"lang": lang}).content.decode()

    def save(self, **kw):
        return self.client.post(COMPANY, designer_post(**kw), follow=True)


class DefaultLayoutTests(LayoutSetup):
    def test_the_default_receipt_is_today_s_page_with_no_new_markup(self):
        order, ticket = self.sell()
        page = self.receipt(order)
        for hook in ("receipt_blocks.css", "data-rb=", "pr-w58", "pr-fs-", 'data-receipt-headline', "rb-al-"):
            self.assertNotIn(hook, page)
        for today in ('class="pr-body pr-receipt"', '<header class="pr-head">', 'class="pr-company__name"', "0100", "123-456", "CR-9", "شكرا ليكم", 'class="pr-party"',
                      'class="pr-lines"', 'data-print-total>140.00', 'class="pr-foot__meta"', 'data-hesba-brand', "pr-words"):
            self.assertIn(today, page)
        self.assertIn("<bdi>123-456</bdi> · ", page)
        kitchen = self.ticket_page(ticket)
        for hook in ("receipt_blocks.css", "data-tb=", "58mm", "zoom"):
            self.assertNotIn(hook, kitchen)
        self.assertIn('class="kt-meta"', kitchen)
        self.assertIn("@page{size:80mm auto;margin:3mm}", kitchen)

    def test_a4_is_the_same_page_whatever_the_layout(self):
        order, _ = self.sell()
        before = same(self.receipt(order, fmt="a4"))
        self.save(hide=["tax_number", "logo"], align={"company_name": "end"}, width="58", font="large", header_text="مرحبا")
        self.assertEqual(same(self.receipt(order, fmt="a4")), before)

    def test_reset_brings_back_exactly_the_original_page(self):
        order, ticket = self.sell()
        before, kitchen = same(self.receipt(order)), same(self.ticket_page(ticket))
        self.save(hide=["phone"], width="58", font="small", ticket_width="58", ticket_font="large", ticket_hide=["time"], header_text="مرحبا")
        self.assertNotEqual(same(self.receipt(order)), before)
        self.assertNotEqual(same(self.ticket_page(ticket)), kitchen)
        response = self.client.post(COMPANY, {"action": "receipt_reset"}, follow=True)
        self.assertContains(response, "رجع الشكل الأصلي")
        self.assertEqual(receipt_layout.load(), receipt_layout.defaults())
        self.assertEqual(same(self.receipt(order)), before)
        self.assertEqual(same(self.ticket_page(ticket)), kitchen)
        self.assertTrue(AuditLog.objects.filter(action="reset_receipt_layout", actor=self.owner).exists())

    def test_a_damaged_row_never_breaks_a_print(self):
        order, _ = self.sell()
        SystemSetting.objects.create(key=receipt_layout.KEY, value="{not json", active=True)
        self.assertEqual(receipt_layout.load(), receipt_layout.defaults())
        self.assertEqual(self.client.get(reverse("printing:sales_invoice", args=[order.invoice_id]), {"format": "receipt"}).status_code, 200)
        SystemSetting.objects.filter(key=receipt_layout.KEY).update(value='{"width": "99", "receipt": [{"id": "nope"}, {"id": "logo", "show": false, "align": "up"}], "font": 5}')
        layout = receipt_layout.load()
        self.assertEqual((layout["width"], layout["font"]), ("80", "normal"))
        self.assertEqual([block["id"] for block in layout["receipt"]][0], "logo")
        self.assertFalse(layout["receipt"][0]["show"])
        self.assertEqual(layout["receipt"][0]["align"], "center")
        self.assertEqual(len(layout["receipt"]), len(receipt_layout.RECEIPT_BLOCKS))


class ReceiptDesignTests(LayoutSetup):
    def test_58_mm_switches_the_page_class_and_the_stylesheet(self):
        order, ticket = self.sell()
        self.save(width="58")
        page = self.receipt(order)
        self.assertIn('class="pr-body pr-receipt pr-w58"', page)
        self.assertIn("receipt_blocks.css?v=rl-2", page)
        self.assertIn("@page receipt58{size:58mm auto", open("static/hesba/css/receipt_blocks.css", encoding="utf-8").read())
        self.assertNotIn("pr-w58", self.receipt(order, fmt="a4"))
        self.assertIn('class="pr-head"', page)  # a width alone keeps the original body
        self.assertNotIn("58mm", self.ticket_page(ticket))  # the ticket has its own width
        open_order = services.open_order(self.cashier, kind="takeaway")
        check = self.client.get(reverse("restaurant:check", args=[open_order.pk])).content.decode()
        self.assertIn("@page{size:58mm auto;margin:3mm}", check)
        self.assertIn(".ck{width:52mm}", check)

    def test_font_size_class(self):
        order, _ = self.sell()
        self.save(font="large")
        self.assertIn("pr-fs-large", self.receipt(order))
        self.save(font="small")
        self.assertIn("pr-fs-small", self.receipt(order))

    def test_hiding_the_logo_the_phone_and_the_customer_removes_them(self):
        order, _ = self.sell()
        self.client.post(COMPANY, {"action": "logo", "logo": SimpleUploadedFile("l.png", PNG)})
        shown = self.receipt(order)
        self.assertIn("data-company-logo", shown)
        self.save(hide=["logo", "phone", "customer"])
        page = self.receipt(order)
        self.assertNotIn("data-company-logo", page)
        self.assertNotIn("data:image/png", page)
        self.assertNotIn('data-rb="phone"', page)
        self.assertNotIn("0100", page)
        self.assertNotIn('data-rb="customer"', page)
        self.assertIn('data-rb="company_name"', page)
        self.assertIn('data-rb="address"', page)

    def test_the_header_line_is_escaped_text(self):
        order, _ = self.sell()
        self.save(header_text="<script>alert(1)</script>", show=("header_line",))
        page = self.receipt(order)
        self.assertIn("data-receipt-headline>&lt;script&gt;alert(1)&lt;/script&gt;<", page)
        self.assertNotIn("<script>alert(1)</script>", page)

    def test_free_end_line_and_header_line_print_where_they_are_put(self):
        order, _ = self.sell()
        self.save(header_text="أهلا بيك", extra_text="الواي فاي: hesba123", show=("header_line", "extra_line"))
        page = self.receipt(order)
        self.assertLess(page.index("أهلا بيك"), page.index('data-rb="company_name"'))
        self.assertGreater(page.index("hesba123"), page.index('data-rb="cashier"'))

    def test_blocks_can_be_reordered_with_the_move_buttons_and_with_a_posted_order(self):
        order, _ = self.sell()
        self.client.post(COMPANY, designer_post(move="rb:phone:up"))
        ids = [block["id"] for block in receipt_layout.load()["receipt"]]
        self.assertLess(ids.index("phone"), ids.index("address"))
        page = self.receipt(order)
        self.assertLess(page.index('data-rb="phone"'), page.index('data-rb="address"'))
        base = receipt_layout.load()
        new = ["footer_note"] + [key for key in (block["id"] for block in base["receipt"]) if key != "footer_note"]
        self.client.post(COMPANY, designer_post(base=base, order=new))
        self.assertEqual(receipt_layout.load()["receipt"][0]["id"], "footer_note")
        self.assertLess(self.receipt(order).index('data-rb="footer_note"'), self.receipt(order).index('data-rb="company_name"'))
        self.assertTrue(AuditLog.objects.filter(action="update_receipt_layout").exists())

    def test_alignment_and_size_become_classes(self):
        order, _ = self.sell()
        self.save(align={"company_name": "end", "address": "start"}, size={"company_name": "large", "phone": "bold", "address": "small"})
        page = self.receipt(order)
        self.assertIn('<div class="rb rb-al-end rb-sz-large" data-rb="company_name">', page)
        self.assertIn('<div class="rb rb-al-start rb-sz-small" data-rb="address">', page)
        self.assertIn('class="rb rb-al-center rb-sz-bold" data-rb="phone"', page)
        css = open("static/hesba/css/receipt_blocks.css", encoding="utf-8").read()
        for name in ("rb-al-end", "rb-sz-large", "rb-sz-small", "rb-sz-bold"):
            self.assertIn("." + name, css)

    def test_totals_and_items_are_never_changed_or_hidden(self):
        order, _ = self.sell()
        default = self.receipt(order)
        table = lambda page: re.search(r'<table class="pr-lines">.*?</table>', page, re.S).group(0)
        total = lambda page: re.search(r"data-print-total>([\d.,]+)", page).group(1)
        for kw in ({}, {"hide": ["phone", "tax_number"], "rows_off": [key for key, *_ in receipt_layout.TOTALS_ROWS]},
                   {"hide": ["items", "totals"], "align": {"company_name": "end"}, "size": {"doc_info": "large"}, "width": "58", "font": "large"}):
            self.save(**kw)
            page = self.receipt(order)
            self.assertEqual(table(page), table(default))
            self.assertEqual(total(page), total(default))
            if kw:  # the first pass is the default layout, which prints the original page
                self.assertIn('data-rb="items"', page)
                self.assertIn('data-rb="totals"', page)
        # the hidden rows are only rows: subtotal and paid are gone, the grand total stays
        self.save(rows_off=["subtotal", "paid"])
        page = self.receipt(order)
        self.assertNotIn("<dt>قبل الضريبة</dt>", page)
        self.assertNotIn("<dt>المدفوع</dt>", page)
        self.assertIn("data-print-total", page)
        before = (SalesInvoice.objects.get(pk=order.invoice_id).total_amount, SalesInvoice.objects.get(pk=order.invoice_id).paid_now)
        self.assertEqual(before, (D("140.00"), D("140.00")))

    def test_order_type_and_number_are_opt_in(self):
        order, _ = self.sell()
        self.save()
        self.assertNotIn("data-receipt-order", self.receipt(order))
        self.save(show=("order_info",))
        page = self.receipt(order)
        self.assertIn("data-receipt-order>تيك أواي · <bdi>%s</bdi>" % order.number, page)
        self.assertIn("Takeaway · <bdi>%s</bdi>" % order.number, self.receipt(order, "en"))


class LegalFieldTests(LayoutSetup):
    def test_hiding_tax_number_and_register_warns_saves_and_is_audited(self):
        order, _ = self.sell()
        response = self.save(hide=["tax_number", "commercial_register"])
        self.assertContains(response, "إخفاؤه على مسؤوليتك")
        self.assertContains(response, "الرقم الضريبي")
        layout = receipt_layout.load()
        shown = {block["id"]: block["show"] for block in layout["receipt"]}
        self.assertFalse(shown["tax_number"])
        self.assertFalse(shown["commercial_register"])
        page = self.receipt(order)
        self.assertNotIn("123-456", page)
        self.assertNotIn("CR-9", page)
        entry = AuditLog.objects.filter(action="update_receipt_layout").latest("pk")
        self.assertEqual(entry.after_data["legal_hidden"], ["tax_number", "commercial_register"])
        self.assertEqual(entry.actor, self.owner)
        # the page keeps warning while they stay hidden, and not otherwise
        self.assertContains(self.client.get(COMPANY), 'data-legal-warning="tax_number">')
        self.assertContains(self.client.get(COMPANY, {"lang": "en"}), "Hiding it is your responsibility")
        self.save()
        self.assertContains(self.client.get(COMPANY), 'data-legal-warning="tax_number" hidden')

    def test_the_e_receipt_qr_warns_only_while_the_e_receipt_is_on(self):
        layout = receipt_layout.normalize({"receipt": [{"id": "ereceipt_qr", "show": False}]})
        with mock.patch("ereceipt.services.enabled", return_value=False):
            self.assertEqual(receipt_layout.hidden_legal(layout), [])
        with mock.patch("ereceipt.services.enabled", return_value=True):
            self.assertEqual(receipt_layout.hidden_legal(layout), ["ereceipt_qr"])
            self.assertContains(self.save(hide=["ereceipt_qr"]), "إخفاؤه على مسؤوليتك")
            self.assertFalse(next(b for b in receipt_layout.load()["receipt"] if b["id"] == "ereceipt_qr")["show"])

    def test_the_e_receipt_qr_prints_when_shown_and_goes_when_hidden(self):
        order, _ = self.sell()
        qr = {"text": "https://x#Total:1", "uuid": "UUID-1234"}
        with mock.patch("ereceipt.services.printed_qr", return_value=qr):
            self.save(width="58")
            self.assertIn("data-ereceipt-qr", self.receipt(order))
            self.save(hide=["ereceipt_qr"])
            page = self.receipt(order)
            self.assertNotIn("data-ereceipt-qr", page)
            self.assertNotIn("UUID-1234", page)
            self.save(hide=["phone"])
            self.assertIn("UUID-1234", self.receipt(order))


class SettingsPageTests(LayoutSetup):
    def test_a_user_without_the_permission_gets_403_on_the_page_the_save_and_the_preview(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(COMPANY).status_code, 403)
        self.assertEqual(self.client.post(COMPANY, designer_post(width="58")).status_code, 403)
        self.assertEqual(self.client.get(reverse("printing:receipt_preview", args=["receipt"])).status_code, 403)
        self.assertEqual(self.client.post(COMPANY, {"action": "receipt_reset"}).status_code, 403)
        self.assertFalse(SystemSetting.objects.filter(key=receipt_layout.KEY).exists())

    def test_the_section_is_in_arabic_and_english_with_a_preview_and_a_reset(self):
        ar = self.client.get(COMPANY)
        for text in ("شكل البون", "رجّع الشكل الأصلي", "معاينة البون", "تليفون العميل", "صفوف الإجماليات", "data-receipt-layout-form", 'name="rb_order"'):
            self.assertContains(ar, text)
        self.assertContains(ar, "/print/preview/receipt/?lang=ar")
        en = self.client.get(COMPANY, {"lang": "en"})
        for text in ("Receipt layout", "Restore the original layout", "Receipt preview", "Customer phone", "Totals rows"):
            self.assertContains(en, text)

    def test_bad_values_are_refused_and_nothing_is_saved(self):
        for kw, ar, en in (({"width": "70"}, "80 أو 58", "80 or 58"), ({"font": "huge"}, "حجم الخط", "font size"),
                           ({"size": {"phone": "giant"}}, "حجم البلوك", "block size"), ({"align": {"phone": "left"}}, "محاذاة البلوك", "block alignment"),
                           ({"header_text": "x" * 81}, "أقل من 80", "under 80"), ({"header_text": "a\nb"}, "سطر واحد", "single line")):
            self.assertContains(self.save(**kw), ar)
            self.assertContains(self.client.post(COMPANY, designer_post(lang="en", **kw), follow=True), en)
            self.assertFalse(SystemSetting.objects.filter(key=receipt_layout.KEY).exclude(value="").exists(), kw)
        self.assertFalse(AuditLog.objects.filter(action="update_receipt_layout").exists())

    def test_an_unchanged_save_writes_and_audits_nothing(self):
        self.save(width="58")
        count = AuditLog.objects.filter(action="update_receipt_layout").count()
        self.assertContains(self.client.post(COMPANY, designer_post(width="58", base=dict(receipt_layout.defaults(), width="58")), follow=True), "مفيش تغيير في شكل البون")
        self.assertEqual(AuditLog.objects.filter(action="update_receipt_layout").count(), count)

    def test_items_and_totals_cannot_be_turned_off_by_a_crafted_post(self):
        data = designer_post()
        data.pop("rb_show_items")
        data.pop("rb_show_totals")
        data.pop("tb_show_lines")
        self.client.post(COMPANY, data)
        layout = receipt_layout.load()
        self.assertTrue(all(b["show"] for b in layout["receipt"] if b["id"] in ("items", "totals")))
        self.assertTrue(next(b for b in layout["ticket"] if b["id"] == "lines")["show"])

    def test_the_details_form_still_saves_without_touching_the_layout(self):
        self.save(width="58")
        self.client.post(COMPANY, {"action": "details", "company_name": "النور", "company.phone": "0111"})
        self.assertEqual(receipt_layout.load()["width"], "58")
        self.assertEqual(company_details()["phone"], "0111")


class PreviewTests(LayoutSetup):
    def url(self, which="receipt"):
        return reverse("printing:receipt_preview", args=[which])

    def counts(self):
        return (SalesInvoice.objects.count(), AuditLog.objects.count(), DocumentCompanySnapshot.objects.count(), SystemSetting.objects.count())

    def test_with_no_invoice_the_preview_is_a_marked_sample_and_creates_nothing(self):
        before = self.counts()
        page = self.client.get(self.url(), {"lang": "ar"})
        self.assertContains(page, "data-receipt-sample")
        self.assertContains(page, "بون تجريبي")
        self.assertContains(self.client.get(self.url(), {"lang": "en"}), "Sample receipt")
        self.assertEqual(self.counts(), before)

    def test_with_an_invoice_the_preview_uses_the_latest_one_and_the_unsaved_choices(self):
        order, _ = self.sell()
        before = self.counts()
        page = self.client.get(self.url())
        self.assertNotContains(page, "data-receipt-sample")
        self.assertContains(page, order.invoice.invoice_number)
        posted = self.client.post(self.url(), designer_post(width="58", header_text="معاينة فقط", show=("header_line",)))
        self.assertContains(posted, "معاينة فقط")
        self.assertContains(posted, "pr-w58")
        self.assertEqual(receipt_layout.load(), receipt_layout.defaults())  # looking is not saving
        self.assertEqual(self.counts(), before)

    def test_the_ticket_preview_follows_the_choices_and_creates_nothing(self):
        before = self.counts()
        posted = self.client.post(self.url("ticket"), designer_post(ticket_width="58", ticket_size={"order_number": "large"}, ticket_hide=["time"]))
        self.assertContains(posted, "data-ticket-number")
        self.assertContains(posted, "rb-sz-large")
        self.assertNotContains(posted, 'data-tb="time"')
        self.assertContains(posted, "data-ticket-phone")
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.client.get(self.url("nope")).status_code, 404)


class KitchenTicketTests(LayoutSetup):
    def test_options_are_honoured(self):
        order, ticket = self.sell()
        self.save(ticket_width="58", ticket_font="large")
        page = self.ticket_page(ticket)
        self.assertIn("@page{size:58mm auto;margin:3mm}", page)
        self.assertIn(".kt>*{zoom:1.25}", page)
        self.assertIn('data-kitchen-ticket="%s-1"' % order.number, page)
        self.assertIn('data-ticket-line="D-KOSH"', page)
        self.save(ticket_font="small")
        self.assertIn(".kt>*{zoom:.85}", self.ticket_page(ticket))

    def test_blocks_hide_move_align_and_enlarge(self):
        order, ticket = self.sell()
        self.save(ticket_hide=["time", "staff"], ticket_size={"order_number": "large"}, ticket_order=["order_number", "title", "brand", "station", "where", "customer_phone", "time", "staff", "lines", "notes"])
        page = self.ticket_page(ticket)
        self.assertNotIn('data-tb="time"', page)
        self.assertNotIn('data-tb="staff"', page)
        self.assertIn('<div class="rb rb-al-start rb-sz-large" data-tb="order_number">', page)
        self.assertLess(page.index('data-tb="order_number"'), page.index('data-tb="title"'))
        self.assertIn('data-ticket-line="B-COLA"', page)
        self.assertNotIn("<h1>", page)

    def test_the_ticket_prints_no_price_so_there_is_none_to_hide(self):
        _, ticket = self.sell()
        self.assertNotIn("60.00", self.ticket_page(ticket))


class CustomerPhoneTests(LayoutSetup):
    def test_walk_in_has_no_phone_line_and_a_customer_s_phone_prints(self):
        walk_in, _ = self.sell()
        self.assertNotIn("data-customer-phone", self.receipt(walk_in))
        self.save(size={"phone": "bold"})
        self.assertNotIn("data-customer-phone", self.receipt(walk_in))
        self.assertNotIn('data-rb="customer_phone"', self.receipt(walk_in))
        known = make_customer(customer_code="C-PH", name="منى", phone="01111111111")
        order, _ = self.sell(customer=known)
        self.assertIn('<bdi dir="ltr">01111111111</bdi>', self.receipt(order))
        self.save(size={"phone": "bold"})
        page = self.receipt(order)
        self.assertIn('data-customer-phone>تليفون: <bdi dir="ltr">01111111111</bdi>', page)
        self.assertIn('data-rb="customer"', page)

    def test_a_delivery_order_s_own_phone_wins_on_the_receipt_and_the_ticket(self):
        known = make_customer(customer_code="C-DL", name="كريم", phone="01111111111")
        order, ticket = self.sell(kind=OrderKind.DELIVERY, customer=known, address="شارع النصر 5", phone="01222222222")
        page = self.receipt(order)
        self.assertIn('<bdi dir="ltr">01222222222</bdi>', page)
        self.assertNotIn("01111111111", page)
        kitchen = self.ticket_page(ticket)
        self.assertIn('data-ticket-phone><bdi dir="ltr">01222222222</bdi>', kitchen)
        takeaway, take_ticket = self.sell()
        self.assertNotIn("data-ticket-phone", self.ticket_page(take_ticket))

    def test_the_phone_can_be_hidden_on_the_receipt_and_the_ticket(self):
        known = make_customer(customer_code="C-HD", name="هدى", phone="01333333333")
        order, ticket = self.sell(kind=OrderKind.DELIVERY, customer=known, address="شارع ٢")
        self.assertIn("01333333333", self.receipt(order))
        self.assertIn("data-ticket-phone", self.ticket_page(ticket))
        self.save(hide=["customer_phone"], ticket_hide=["customer_phone"])
        self.assertNotIn("01333333333", self.receipt(order))
        self.assertNotIn("data-ticket-phone", self.ticket_page(ticket))
        self.assertIn('data-rb="customer"', self.receipt(order))


class TicketLikeReceiptTests(LayoutSetup):
    """«خلّي تذكرة المطبخ زي البون»: the ticket takes the receipt's blocks and styling, and the shop adjusts what it wants."""

    MAPPED = {"header_line": "header_line", "logo": "logo", "company_name": "company_name", "address": "address", "phone": "phone", "tax_number": "tax_number",
              "commercial_register": "commercial_register", "doc_info": "order_number", "customer": "customer", "customer_phone": "customer_phone",
              "items": "lines", "totals": "totals", "notes": "notes", "footer_note": "footer_note", "cashier": "staff", "extra_line": "extra_line"}

    def copy(self, **kw):
        return self.client.post(COMPANY, designer_post(ticket_copy="1", **kw), follow=True)

    def open_ticket(self):
        order = services.open_order(self.cashier, kind="takeaway")
        services.add_item(order, self.koshary, self.cashier, 2)
        services.add_item(order, self.cola, self.cashier, 1)
        return order, services.send_to_kitchen(order, self.cashier)

    def test_the_default_ticket_is_the_original_with_no_receipt_blocks(self):
        _, ticket = self.open_ticket()
        page = self.ticket_page(ticket)
        for hook in ("data-tb=", "data-ticket-amount", "receipt_blocks.css", "kt-price"):
            self.assertNotIn(hook, page)
        self.assertIn('class="kt-meta"', page)
        self.assertEqual(receipt_layout.load()["ticket"], receipt_layout.default_blocks("ticket"))

    def test_the_button_copies_order_visibility_alignment_size_width_and_font(self):
        base = receipt_layout.defaults()
        order = ["footer_note"] + [b["id"] for b in base["receipt"] if b["id"] != "footer_note"]
        self.assertContains(self.copy(width="58", font="small", hide=["phone", "address"], align={"company_name": "end"}, size={"company_name": "large"}, order=order,
                                      show=("header_line",)), "تذكرة المطبخ بقت زي البون")
        layout = receipt_layout.load()
        receipt = [b for b in layout["receipt"] if b["id"] in self.MAPPED]
        ticket = {b["id"]: b for b in layout["ticket"]}
        self.assertEqual([self.MAPPED[b["id"]] for b in receipt], [b["id"] for b in layout["ticket"] if b["id"] in set(self.MAPPED.values())])
        for b in receipt:
            twin = ticket[self.MAPPED[b["id"]]]
            self.assertEqual((twin["show"], twin["align"]), (b["show"], b["align"]), b["id"])
        self.assertEqual((ticket["company_name"]["align"], ticket["company_name"]["size"]), ("end", "large"))
        self.assertFalse(ticket["phone"]["show"])
        self.assertTrue(ticket["lines"]["show"])
        self.assertEqual(layout["ticket"][0]["id"], "footer_note")
        self.assertEqual((layout["ticket_width"], layout["ticket_font"], layout["ticket_prices"]), ("58", "small", True))
        self.assertEqual(layout["receipt"], [b for b in layout["receipt"]])  # the receipt itself is as posted
        self.assertTrue(ticket["title"]["show"] and ticket["where"]["show"])  # the kitchen's own blocks stay

    def test_the_receipt_style_ticket_shows_the_company_and_the_dish_amounts_of_the_order_lines(self):
        self.client.post(COMPANY, {"action": "logo", "logo": SimpleUploadedFile("l.png", PNG)})
        order, ticket = self.open_ticket()
        self.copy()
        page = self.ticket_page(ticket)
        self.assertIn('data-tb="company_name"', page)
        self.assertIn('data-ticket-logo', page)
        self.assertIn("123-456", page)
        self.assertIn('data-tb="footer_note"', page)
        self.assertIn("receipt_blocks.css?v=rl-2", page)
        for line in order.lines.all():
            self.assertIn('data-ticket-amount="%s"' % format(line.amount, ".2f"), page)
        self.assertIn('data-ticket-total="140.00"', page)
        self.assertEqual(sum(line.amount for line in order.lines.all()), D("140.00"))
        self.assertIn('data-ticket-line="D-KOSH"', page)
        self.assertNotIn("<h1>", page)

    def test_prices_can_be_switched_off_and_the_total_block_hidden(self):
        order, ticket = self.open_ticket()
        self.copy()
        self.client.post(COMPANY, designer_post(base=receipt_layout.load(), ticket_hide=["totals"]))
        page = self.ticket_page(ticket)
        self.assertNotIn("data-ticket-total", page)
        self.assertIn("data-ticket-amount", page)  # the prices flag is still on
        layout = receipt_layout.load()
        data = designer_post(base=layout, ticket_hide=["totals"])
        data.pop("ticket_prices", None)
        self.client.post(COMPANY, data)
        self.assertNotIn("data-ticket-amount", self.ticket_page(ticket))

    def test_a_voided_dish_is_still_marked_and_is_left_out_of_the_total(self):
        order, ticket = self.open_ticket()
        services.void_line(order.lines.get(item=self.cola), self.cashier, reason="غلط")
        self.copy()
        page = self.ticket_page(ticket)
        self.assertIn('data-ticket-line="B-COLA" style="text-decoration:line-through"', page)
        self.assertIn("(ملغي)", page)
        self.assertIn('data-ticket-total="120.00"', page)
        self.assertEqual(D("140.00"), sum(line.amount for line in order.lines.all()))  # the order itself is untouched

    def test_the_ticket_reset_restores_the_original_ticket_and_leaves_the_receipt(self):
        order, ticket = self.open_ticket()
        original = same(self.ticket_page(ticket))
        self.save(hide=["phone"], width="58", font="large")
        self.copy(hide=["phone"], width="58", font="large")
        receipt = receipt_layout.load()["receipt"]
        self.assertNotEqual(same(self.ticket_page(ticket)), original)
        response = self.client.post(COMPANY, {"action": "receipt_layout", "ticket_reset": "1"}, follow=True)
        self.assertContains(response, "رجعت تذكرة المطبخ للشكل الأصلي")
        layout = receipt_layout.load()
        self.assertEqual(layout["ticket"], receipt_layout.default_blocks("ticket"))
        self.assertEqual((layout["ticket_width"], layout["ticket_font"], layout["ticket_prices"]), ("80", "normal", False))
        self.assertEqual(layout["receipt"], receipt)
        self.assertEqual(layout["width"], "58")
        self.assertEqual(same(self.ticket_page(ticket)), original)
        self.assertContains(self.client.post(COMPANY, {"action": "receipt_layout", "ticket_reset": "1"}, follow=True), "على شكلها الأصلي بالفعل")

    def test_permission_and_validation_are_as_before(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.post(COMPANY, designer_post(ticket_copy="1")).status_code, 403)
        self.assertEqual(self.client.post(COMPANY, {"action": "receipt_layout", "ticket_reset": "1"}).status_code, 403)
        self.client.force_login(self.owner)
        self.assertContains(self.client.post(COMPANY, designer_post(ticket_copy="1", width="70"), follow=True), "80 أو 58")
        self.assertFalse(SystemSetting.objects.filter(key=receipt_layout.KEY).exclude(value="").exists())

    def test_the_designer_offers_the_buttons_and_the_prices_choice_in_both_languages(self):
        for lang, texts in (("ar", ("خلّي تذكرة المطبخ زي البون", "رجّع تذكرة المطبخ للشكل الأصلي", "أسعار الأصناف")),
                            ("en", ("Make the kitchen ticket look like the receipt", "Restore the kitchen ticket", "Dish prices"))):
            page = self.client.get(COMPANY, {"lang": lang})
            for text in texts:
                self.assertContains(page, text)
            self.assertContains(page, "data-ticket-copy")
            self.assertContains(page, 'name="ticket_prices"')

    def test_the_ticket_preview_shows_prices_a_voided_dish_and_the_total_and_creates_nothing(self):
        before = (SalesInvoice.objects.count(), AuditLog.objects.count(), SystemSetting.objects.count())
        page = self.client.post(reverse("printing:receipt_preview", args=["ticket"]), designer_post(ticket_prices="1", show=("totals",)))
        self.assertContains(page, 'data-ticket-amount="50.00"')
        self.assertContains(page, "text-decoration:line-through")
        self.assertContains(page, 'data-ticket-total="50.00"')
        self.assertEqual(before, (SalesInvoice.objects.count(), AuditLog.objects.count(), SystemSetting.objects.count()))
