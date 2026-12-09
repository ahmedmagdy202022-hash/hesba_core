"""R-COUNTER-001: «كاشير سريع», the counter cashier's one screen.

The counter works on an ordinary ``restaurant.models.Order`` and calls the very functions the order page calls
(``services.open_order``, ``add_item``, ``add_combo``, ``change_line``, ``void_line``, ``send_to_kitchen``, ``pay``,
``cancel_order``): it adds no posting path and changes no accounting. What it adds is only a different way to take them:
one screen where a tap on a dish adds it without reloading the page, and one button that sends the dishes to the kitchen and
pays them.

Which order is «the current ticket» (the simplest rule that cannot lose an order):

* the counter remembers ONE order per signed-in session (``SESSION_ORDER``). It is the current ticket only while it is still
  open, was opened by this user, is in the branch being worked in, and is not a part of a split bill;
* a takeaway order is made lazily, in the same transaction as its first dish (a refused first add leaves no empty order on
  the board). A delivery order (it needs a phone and an address) and a dine-in order (it needs a free table) are made by the
  «ابدأ الطلب» button, because those details never ride on a dish tap;
* its kind is fixed once it exists (no service changes it); «طلب جديد» lets it go without cancelling (it stays open on the
  board), «الغي الطلب» cancels it (the selling right, as on the order page);
* «ادفع وابعت للمطبخ» and «ابعت للمطبخ بس» end the ticket: the screen starts again empty. A sent, unpaid order stays on the
  board (and under «مبعوتة مستنية الدفع» here) and is paid from the order page, as before.
"""

import json
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse

from master_data.models import Category, Item
from permissions.decorators import require_any_permission
from permissions.services import user_has_permission
from settings_core.module_gate import closed_module
from shifts.gate import require_open_shift, shift_missing
from shifts.services import open_shift_for

from . import branches, combos, kitchen_copy, modifiers, services
from .models import Combo, DiningTable, Order, OrderKind, OrderLine, OrderStatus
from .views_combos import COMBO_WORDS
from .views import (DELIVERY_WORDS, TAKE, TAKE_ORDERS, WORDS, _base, _charge_context, _error, _kind_label, _lang, _menu_context, _money, _own_cashbox,
                    _pick, _price_of, _table)


SESSION_ORDER = "restaurant_counter_order"  # the pk of the order the screen is working on
SESSION_LAST = "restaurant_counter_last"  # R-BUTCHER-001: the last order THIS user paid here (kept, unlike SESSION_DONE, so «اطبع آخر أوردر» stays on the screen)
SESSION_DONE = "restaurant_counter_done"  # what the last pay / send did, shown once (a session value, never a URL, so nobody reads another's)
#: How many tile colours the categories cycle through (see restaurant_counter.css: one block per number, from the existing tokens).
TONES = 6
KINDS = (OrderKind.TAKEAWAY, OrderKind.DELIVERY, OrderKind.DINE_IN)

COUNTER_WORDS = {
    "ar": {
        "title": "كاشير سريع", "intro": "اضغط على الصنف يتضاف للطلب. بعدين «ادفع وابعت للمطبخ» وتبدأ طلب جديد.",
        "back": "الطاولات", "kind_title": "نوع الطلب", "takeaway": "تيك أواي", "delivery": "دليفري", "dine_in": "صالة",
        "ticket": "الطلب الحالي", "start": "ابدأ الطلب", "table": "الطاولة", "pick_table": "اختار طاولة فاضية",
        "phone": "الموبايل", "address": "العنوان", "fee": "رسوم التوصيل",
        "start_delivery": "اكتب العنوان والموبايل وابدأ الطلب، وبعدين اختار الأصناف من المنيو.",
        "start_dine_in": "اختار طاولة فاضية وابدأ الطلب، وبعدين اختار الأصناف من المنيو.",
        "no_free_tables": "كل الطاولات عليها طلبات. افتح طلب الطاولة من شاشة الطاولات.",
        "empty": "اضغط على صنف من المنيو يتضاف هنا.", "total": "الإجمالي", "due": "المطلوب بالضريبة",
        "plus": "زوّد", "minus": "قلّل", "remove": "شيل", "sent_note": "السطر ده راح المطبخ. للإلغاء افتح الطلب من شاشة الطلب.",
        "pay_send": "ادفع وابعت للمطبخ", "send_only": "ابعت للمطبخ وادفع بعدين", "pay_title": "الحساب",
        "cashbox": "الخزنة", "tendered": "المدفوع", "cancel": "الغي الطلب", "cancel_confirm": "تلغي الطلب كله؟",
        "new_ticket": "طلب جديد", "new_ticket_hint": "الطلب الحالي هيفضل مفتوح في شاشة الطاولات.",
        "more": "خصم أو دفع بأكتر من طريقة أو كوبون", "open_order": "افتح صفحة الطلب",
        "pay_needs_right": "الدفع للي عنده صلاحية البيع بس. ابعت الطلب للمطبخ والكاشير يحاسب.",
        "waiting": "مبعوتة مستنية الدفع", "none_waiting": "مفيش.",
        "group_mode": "الكاشير السريع بيشتغل جوه فرع واحد. اختار الفرع الأول من القائمة العليا.", "to_board": "افتح شاشة الطاولات",
        "no_order": "ابدأ الطلب الأول.", "start_first": "ابدأ الطلب الأول (العنوان أو الطاولة).", "table_busy": "الطاولة دي عليها طلب مفتوح.",
        "started": "اتفتح الطلب {number}.", "sent_banner": "راح المطبخ: الطلب {number}. الحساب لسه ما اتدفعش.",
        "ticket_link": "اطبع تذكرة المطبخ", "receipt": "اطبع الإيصال", "invoice": "الفاتورة", "done": "تمام",
        "released": "الطلب {number} فضل مفتوح في شاشة الطاولات.",
        "no_line": "السطر ده مش موجود في الطلب.", "network": "مفيش اتصال. جرّب تاني.",
        "calls": "المكالمات", "caller": "المتصل", "caller_unknown": "رقم مش مسجل",
        "reprint_last": "اطبع آخر أوردر", "reprint_kitchen": "تذكرة مطبخ آخر أوردر", "today_sales": "مبيعات النهارده",
        "today_summary": "مبيعاتك النهارده: {count} فاتورة · {total}", "sub_sections": "الأقسام الفرعية",
    },
    "en": {
        "title": "Quick cashier", "intro": "Tap a dish to add it. Then “Pay & send to kitchen” and a new order starts.",
        "back": "Tables", "kind_title": "Order type", "takeaway": "Takeaway", "delivery": "Delivery", "dine_in": "Dine-in",
        "ticket": "Current order", "start": "Start the order", "table": "Table", "pick_table": "Choose a free table",
        "phone": "Mobile", "address": "Address", "fee": "Delivery fee",
        "start_delivery": "Enter the address and mobile and start the order, then pick the dishes from the menu.",
        "start_dine_in": "Choose a free table and start the order, then pick the dishes from the menu.",
        "no_free_tables": "Every table has an order. Open the table's order from the tables screen.",
        "empty": "Tap a dish on the menu to add it here.", "total": "Total", "due": "To pay, VAT included",
        "plus": "More", "minus": "Less", "remove": "Remove", "sent_note": "This line went to the kitchen. To void it, open the order page.",
        "pay_send": "Pay & send to kitchen", "send_only": "Send to kitchen, pay later", "pay_title": "Bill",
        "cashbox": "Cashbox", "tendered": "Paid", "cancel": "Cancel order", "cancel_confirm": "Cancel the whole order?",
        "new_ticket": "New order", "new_ticket_hint": "The current order stays open on the tables screen.",
        "more": "Discount, several ways to pay, or a coupon", "open_order": "Open the order page",
        "pay_needs_right": "Only users who can sell can take payment. Send the order to the kitchen and the cashier collects.",
        "waiting": "Sent, waiting for payment", "none_waiting": "None.",
        "group_mode": "The quick cashier works inside one branch. Choose the branch from the top menu first.", "to_board": "Open the tables screen",
        "no_order": "Start the order first.", "start_first": "Start the order first (the address or the table).", "table_busy": "This table already has an open order.",
        "started": "Order {number} started.", "sent_banner": "Sent to the kitchen: order {number}. Not paid yet.",
        "ticket_link": "Print the kitchen ticket", "receipt": "Print the receipt", "invoice": "Invoice", "done": "Done",
        "released": "Order {number} stays open on the tables screen.",
        "no_line": "That line is not on the order.", "network": "No connection. Try again.",
        "calls": "Calls", "caller": "Caller", "caller_unknown": "Number not saved",
        "reprint_last": "Print last order", "reprint_kitchen": "Last order's kitchen ticket", "today_sales": "Today's sales",
        "today_summary": "Your sales today: {count} invoice(s) · {total}", "sub_sections": "Sub-sections",
    },
}


def _sections(context):
    """R-BUTCHER-001: the counter's category bar in two levels. A category's SECTION is its root ancestor (a category with no parent is its own
    section, so a menu with no sub-categories looks as it always did); its SUB-SECTION is the child of that root on the way down (none for an
    item sitting in the root itself). Each item (and each size family) gets ``root_id`` and ``sub_id`` for its tile, and each section a tile
    colour ``tone`` 1..TONES by its position in the menu's (stable) order, the same number on every tile under it. A dish with no category
    stays neutral and shows only under «الكل». Returns ``[{"category", "pk", "tone", "subs": [Category, ...]}]``: only sections and sub-sections
    that have a dish (a sub-section is a direct child of the section holding a dish at or below it)."""

    parents = dict(Category.objects.values_list("pk", "parent_id"))

    def place(pk):  # (root id, sub id) of a category
        trail = []
        while pk is not None and pk not in trail:
            trail.append(pk)
            pk = parents.get(pk)
        return trail[-1], (trail[-2] if len(trail) > 1 else None)

    order = {}  # root id -> its sub ids, in the menu's order
    for category in context["categories"]:
        root, sub = place(category.pk)
        subs = order.setdefault(root, [])
        if sub is not None and sub not in subs:
            subs.append(sub)
    named = Category.objects.in_bulk({pk for root, subs in order.items() for pk in [root, *subs]})
    sections = [{"category": named[root], "pk": root, "tone": index % TONES + 1, "subs": [named[sub] for sub in subs]} for index, (root, subs) in enumerate(order.items())]
    tones = {section["pk"]: section["tone"] for section in sections}
    for item in context["items"]:
        item.root_id, item.sub_id = place(item.category_id) if item.category_id else (None, None)
        item.tone = tones.get(item.root_id)
    for entry in context["menu"]:
        family = entry.get("sizes")
        if family:
            root, sub = place(family["category_id"]) if family["category_id"] else (None, None)
            family["root_id"], family["sub_id"], family["tone"] = root, sub, tones.get(root)
    return sections


def _current(request):
    """The order the screen is working on (see the module note), else None; a stale remembered one is forgotten."""

    pk = request.session.get(SESSION_ORDER)
    if not pk:
        return None
    order = branches.orders(Order.objects.select_related("table", "customer", "entity", "brand")).filter(
        pk=pk, status=OrderStatus.OPEN, opened_by=request.user, split_from__isnull=True).first()
    if order is None:
        request.session.pop(SESSION_ORDER, None)
    return order


def _counter_url(lang):
    return f"{reverse('restaurant:counter')}?lang={lang}"


def _free_tables():
    """The tables a dine-in order can start on: the working branch's, active, with no open order (``open_order`` would join an open one)."""

    return branches.tables(DiningTable.objects.filter(active=True)).exclude(orders__status=OrderStatus.OPEN)


def _tables_exist():
    return branches.tables(DiningTable.objects.filter(active=True)).exists()


def _ticket_context(request, order, lang, kind):
    """Everything the ticket fragment shows: the order's lines as the order page groups them, its total and what it asks with VAT, the cashboxes
    the pay form lists, and what the user may do. All read from the same functions the order page reads."""

    cw = COUNTER_WORDS[lang]
    context = _base(request, ctw=cw, cw=COMBO_WORDS[lang], order=order, kind=kind, kind_label=_kind_label(order, lang) if order else cw[kind],
                    shift_missing=shift_missing(request.user), dw=DELIVERY_WORDS[lang])
    if order is None:
        free = _free_tables() if kind == OrderKind.DINE_IN else []
        context.update(count=0, lines=[], families=[], total=Decimal("0.00"), pending=False, free_tables=free, cashboxes=[], due=None)
        return context
    lines = list(order.lines.select_related("item", "ticket", "combo__item"))
    families = combos.blocks(modifiers.grouped(lines))
    for family in families:
        if "line" in family:  # a plain dish: its stepper goes one up or one down (down to 0 removes it, as the order page's quantity box does)
            quantity = family["line"].quantity
            family["up"], family["down"] = (format(value.quantize(Decimal("0.001")), "f").rstrip("0").rstrip(".") or "0"
                                            for value in (quantity + 1, max(quantity - 1, Decimal("0"))))
    charge = _charge_context(order, lines, lang)
    live = [line for line in lines if not line.voided]
    cashboxes = branches.cashboxes(order)
    shift = open_shift_for(request.user)
    shift_box = shift.cashbox if shift and cashboxes.filter(pk=shift.cashbox_id).exists() else None
    default_cashbox = shift_box or cashboxes.filter(is_default=True).first() or cashboxes.first()
    due = services.bill_total(order, lines) if live else None
    count = sum(1 for family in families if not (family["voided"] if "combo" in family else family["line"].voided))  # the rows on the ticket
    context.update(count=count, lines=live, families=families, total=charge["total"], charge_rows=charge["charge_rows"], offer_rows=charge["offer_rows"], due=due,
                   pending=any(not line.ticket_id for line in live), cashboxes=cashboxes, default_cashbox=default_cashbox)
    return context


def _fragment(request, order, lang, kind):
    return render_to_string("restaurant/_counter_ticket.html", _ticket_context(request, order, lang, kind), request=request)


def _wants_json(request):
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


def _reply(request, order, lang, kind, *, error=None):
    """The answer to a counter POST. The page's own JavaScript (``X-Requested-With``) gets the ticket as an HTML fragment (400 with the
    refusal when it was refused), nothing is put in the messages box; a plain form post gets the usual post, redirect, message."""

    if _wants_json(request):
        body = {"ok": error is None, "ticket": _fragment(request, order, lang, kind), "locked": order is not None, "error": error or ""}
        return JsonResponse(body, status=200 if error is None else 400)
    if error:
        messages.error(request, error)
    return redirect(_counter_url(lang) + (f"&kind={kind}" if order is None and kind != OrderKind.TAKEAWAY else ""))


def _remember_done(request, order, lang, *, invoice=None, change=None, tickets=None):
    batch = tickets or []
    # R-BUTCHER-001: a ticket with nothing for the kitchen (every dish is off the kitchen) is not offered to print, by hand or by itself
    printable = batch if kitchen_copy.printable(batch) else []
    done = {"number": order.number, "kind": "paid" if invoice else "sent",
            "tickets": [{"pk": printable[0].pk, "upto": printable[-1].sequence if len(printable) > 1 else None}] if printable else []}
    if invoice is not None:
        done.update(invoice=invoice.pk, invoice_number=invoice.invoice_number, total=str(invoice.total_amount), change=str(change or 0))
        request.session[SESSION_LAST] = json.dumps({"number": order.number, "invoice": invoice.pk, "invoice_number": invoice.invoice_number, "tickets": done["tickets"]})
    request.session[SESSION_DONE] = json.dumps(done)
    request.session.pop(SESSION_ORDER, None)


def _start(request, lang):
    """«ابدأ الطلب»: a delivery order (phone, address, fee) or a dine-in order (a free table) or a plain takeaway, through ``services.open_order``."""

    cw = COUNTER_WORDS[lang]
    kind = request.POST.get("kind")
    kind = kind if kind in KINDS else OrderKind.TAKEAWAY
    table = None
    if kind == OrderKind.DINE_IN:
        table = _table(request.POST.get("table"))
        if table is not None and Order.objects.filter(table=table, status=OrderStatus.OPEN).exists():
            raise ValidationError(cw["table_busy"])  # ``open_order`` would silently join that table's order
    order = services.open_order(request.user, kind=kind, table=table, address=request.POST.get("address", ""), phone=request.POST.get("phone", ""),
                                lang=lang, delivery_fee=request.POST.get("delivery_fee"))
    request.session[SESSION_ORDER] = order.pk
    messages.success(request, cw["started"].format(number=order.number))
    return order


def _add(request, order, action, lang):
    """A dish (or a combo) onto the ticket, through the order page's own services and sheets' fields. With no order yet it is a takeaway, made in the
    same transaction as the dish, so a refusal (a missing choice, a combo with no picks) leaves no empty order behind."""

    from .views_combos import posted_choices, posted_component_options
    from .views_modifiers import posted_options

    with transaction.atomic():
        if order is None:
            order = services.open_order(request.user, kind=OrderKind.TAKEAWAY, lang=lang)
        if action == "add":
            services.add_item(order, _pick(Item, request.POST.get("item"), active=True), request.user, request.POST.get("quantity") or 1,
                              request.POST.get("note", ""), lang, options=posted_options(request.POST))
        else:
            picks = posted_choices(request.POST)
            services.add_combo(order, _pick(Combo, request.POST.get("combo")), request.user, picks, request.POST.get("quantity") or 1,
                               request.POST.get("note", ""), lang, options=posted_component_options(request.POST, picks))
    request.session[SESSION_ORDER] = order.pk
    return order


def _pay_send(request, order, lang):
    """«ادفع وابعت للمطبخ»: the new lines go to the kitchen and the bill is paid, in ONE transaction, so a refused payment (no open shift, a
    short amount, a bad cashbox) also takes the kitchen ticket back and the kitchen never cooks an unpaid counter order. The checks the order
    page makes in its view come first and in the same order: the selling right, then the shift, then the cashbox."""

    if not user_has_permission(request.user, TAKE):
        raise PermissionDenied("Billing an order needs sales.create_sales_invoice.")
    require_open_shift(request.user, lang)  # the till's own rule (AN4), before anything is sent or posted
    words = WORDS[lang]
    cashbox = _own_cashbox(request.POST.get("cashbox"), order)
    raw = (request.POST.get("tendered") or "").strip()
    tendered = _money(raw, words) if raw else None
    with transaction.atomic():
        sent = services.send_to_kitchen(order, request.user, lang)
        if tendered is None:  # nothing typed: the exact amount the bill asks, VAT included
            tendered = services.bill_total(order, list(order.lines.select_related("item", "combo__item")))
        invoice, change = services.pay(order, request.user, cashbox=cashbox, discount=Decimal("0"), tendered=tendered, lang=lang)
    _remember_done(request, order, lang, invoice=invoice, change=change, tickets=sent.batch if sent else None)


def _send_only(request, order, lang):
    ticket = services.send_to_kitchen(order, request.user, lang)
    if ticket is None:
        messages.info(request, WORDS[lang]["nothing_new"])
        return
    _remember_done(request, order, lang, tickets=ticket.batch)


@require_any_permission(TAKE, TAKE_ORDERS)
def counter(request):
    lang = _lang(request)
    cw = COUNTER_WORDS[lang]
    if branches.group_mode():  # a whole-group view has no one branch to sell in: the board asks for a branch per order, the counter does not
        return render(request, "restaurant/counter.html", _base(request, ctw=cw, group_mode=True, page_title=cw["title"]))
    kind = request.GET.get("kind")
    kind = kind if kind in KINDS else OrderKind.TAKEAWAY
    if request.method == "POST":
        return _post(request, lang, kind)
    order = _current(request)
    taking = order is not None or kind == OrderKind.TAKEAWAY
    items_context = {}
    if taking:
        brand = order.brand if order else _default_brand()
        context = _menu_context(brand, _price_of(order) if order else None, lang, True)
        context["sections"] = _sections(context)
        items_context = context
    done = request.session.pop(SESSION_DONE, None)
    ticket_context = _ticket_context(request, order, lang, order.kind if order else kind)
    return render(request, "restaurant/counter.html", {**ticket_context, **items_context, "page_title": cw["title"], "taking": taking,
                                                       "kinds": _kind_tabs(order, kind, lang), "locked": order is not None, "done": _done_context(done, request, lang),
                                                       "waiting": _waiting(request), "caller": _caller(request),
                                                       "reprint": _reprint_last(request, lang), "today": _today(request, lang)})


def _caller(request):
    """R-CALLER-001 (HG-143): «تيك أواي» from a call card comes here with ``?call=<id>``: the caller's name and number are shown above the screen, and
    nothing else changes (the order is taken and paid exactly as before). A call of another branch, or one that is not there, shows nothing."""

    from . import caller

    raw = request.GET.get("call", "")
    call = caller.calls(caller.IncomingCall.objects.select_related("customer").filter(pk=raw)).first() if raw.isdigit() else None
    return {"phone": call.phone, "name": call.customer.name if call.customer_id else ""} if call is not None else None


def _default_brand():
    from . import brands

    return brands.default_for(branches.working_entity())


def _kind_tabs(order, kind, lang):
    """The order-type bar: takeaway, delivery, and dine-in only where the branch has tables. Fixed (one tab, current) once an order exists."""

    cw = COUNTER_WORDS[lang]
    shown = [OrderKind.TAKEAWAY, OrderKind.DELIVERY] + ([OrderKind.DINE_IN] if _tables_exist() else [])
    current = order.kind if order else kind
    return [{"kind": one, "label": cw[one], "current": one == current, "url": f"{reverse('restaurant:counter')}?lang={lang}&kind={one}"}
            for one in shown if not order or one == current]


def _done_context(raw, request, lang):
    """The banner of what the last pay or send did, from the session. Receipt and invoice links as the order page offers them."""

    if not raw:
        return None
    try:
        done = json.loads(raw)
    except ValueError:
        return None
    words = WORDS[lang]
    cw = COUNTER_WORDS[lang]
    done["links"] = []
    if done.get("kind") == "paid":
        done["text"] = words["paid"].format(number=done["number"], invoice=done["invoice_number"], total=f"{Decimal(done['total']):,.2f}")
        if Decimal(done.get("change") or 0):
            done["text"] += " " + words["change"].format(change=f"{Decimal(done['change']):,.2f}")
        if closed_module("/print/") is None:
            done["links"].append({"label": cw["receipt"], "url": f"/print/sales/{done['invoice']}/?lang={lang}&format=receipt&autoprint=1", "key": "receipt"})
        if user_has_permission(request.user, "sales.view_sales_invoices"):
            done["links"].append({"label": f"{cw['invoice']} {done['invoice_number']}", "url": f"{reverse('sales:detail', args=[done['invoice']])}?lang={lang}", "key": "invoice"})
    else:
        done["text"] = cw["sent_banner"].format(number=done["number"])
    for one in done.get("tickets", []):
        done["links"].append({"label": cw["ticket_link"], "url": _ticket_url(one, lang), "key": "ticket"})
    if done.get("kind") == "paid":  # R-BUTCHER-001: print by itself, from hidden frames of this page (no popup), when the shop switched it on
        receipt = next((link["url"] for link in done["links"] if link["key"] == "receipt"), None)
        done["autoprint"] = ([{"key": "ticket", "url": _ticket_url(one, lang)} for one in done.get("tickets", [])] if kitchen_copy.auto_print_kitchen() else []) \
            + ([{"key": "receipt", "url": receipt}] if receipt and kitchen_copy.auto_print_receipt() and user_has_permission(request.user, "sales.view_sales_invoices") else [])
    return done


def _ticket_url(one, lang):
    upto = f"&upto={one['upto']}" if one.get("upto") else ""
    return f"{reverse('restaurant:ticket', args=[one['pk']])}?lang={lang}&autoprint=1{upto}"


def _reprint_last(request, lang):
    """«اطبع آخر أوردر»: the receipt (and the kitchen ticket) of the last order THIS user paid at the counter, from the session. The invoice is looked up
    again, in the branch being worked in and made by this user, so a stale or foreign id shows nothing. The receipt needs the right to view invoices and
    the printing module (the print page's own rule); the kitchen ticket needs the floor right the counter already requires."""

    raw = request.session.get(SESSION_LAST)
    try:
        last = json.loads(raw) if raw else None
    except ValueError:
        last = None
    if not isinstance(last, dict) or not str(last.get("invoice", "")).isdigit():
        return None
    from entities import scope as entity_scope
    from sales.models import SalesInvoice

    if not entity_scope.scope(SalesInvoice.objects, entity_scope.SALES_INVOICE).filter(pk=last["invoice"], created_by=request.user).exists():
        return None
    receipt = f"/print/sales/{last['invoice']}/?lang={lang}&format=receipt&autoprint=1" if closed_module("/print/") is None and user_has_permission(request.user, "sales.view_sales_invoices") else None
    tickets = [one for one in last.get("tickets", []) if str(one.get("pk", "")).isdigit()]
    kitchen = _ticket_url(tickets[0], lang) if tickets else None
    if not receipt and not kitchen:
        return None
    return {"number": last.get("number", ""), "invoice_number": last.get("invoice_number", ""), "receipt": receipt, "kitchen": kitchen}


def _today(request, lang):
    """«مبيعات النهارده»: the link to the sales report for today (the report's own date filter and right) and the user's own count and total
    for today, the till's summary. Each shows only to who may see it."""

    from django.utils import timezone

    day = timezone.localdate().isoformat()
    link = f"{reverse('reports:sales')}?lang={lang}&date_from={day}&date_to={day}" if user_has_permission(request.user, "reports.view_sales_report") else None
    summary = None
    if user_has_permission(request.user, TAKE):
        from sales.pos import today_summary

        figures = today_summary(request.user)
        summary = {"count": figures["count"], "total": figures["total"]}
        summary["text"] = COUNTER_WORDS[lang]["today_summary"].format(count=figures["count"], total=f"{Decimal(figures['total'] or 0):,.2f}")
    return {"link": link, "summary": summary} if link or summary else None


def _waiting(request):
    """The user's own takeaway and delivery orders already sent to the kitchen and not paid: where to find them again (the order page pays them)."""

    found = branches.orders(Order.objects.filter(status=OrderStatus.OPEN, opened_by=request.user, table__isnull=True, split_from__isnull=True,
                                                  lines__ticket__isnull=False).distinct().order_by("-opened_at"))
    return list(found[:8])


def _post(request, lang, kind):
    """Every counter action. Same gates as ``order_detail``: taking orders (the decorator), and the selling right for what it gates there
    (pay, cancel)."""

    cw = COUNTER_WORDS[lang]
    action = request.POST.get("action", "")
    if action in ("pay_send", "cancel") and not user_has_permission(request.user, TAKE):
        raise PermissionDenied("Billing or cancelling an order needs sales.create_sales_invoice.")
    order = _current(request)
    try:
        if action == "start":
            if order is not None:
                raise ValidationError(cw["no_order"])  # one ticket at a time: «طلب جديد» first
            order = _start(request, lang)
        elif action in ("add", "combo"):
            order = _add(request, order, action, lang)
        elif action == "release":
            if order is not None:
                request.session.pop(SESSION_ORDER, None)
                messages.info(request, cw["released"].format(number=order.number))
            order = None
        elif order is None:
            raise ValidationError(cw["no_order"])
        elif action in ("qty", "void"):
            line = _pick(OrderLine, request.POST.get("line"), order=order)
            if line is None:
                raise ValidationError(cw["no_line"])
            if action == "qty":
                services.change_line(line, request.user, quantity=request.POST.get("quantity"), lang=lang)
            else:
                services.void_line(line, request.user, lang, reason=request.POST.get("reason", ""))
        elif action == "send":
            _send_only(request, order, lang)
            order = _current(request)
        elif action == "pay_send":
            _pay_send(request, order, lang)
            order = None
        elif action == "cancel":
            services.cancel_order(order, request.user, request.POST.get("reason", ""), lang)
            request.session.pop(SESSION_ORDER, None)
            messages.success(request, WORDS[lang]["cancelled"])
            order = None
    except ValidationError as exc:
        order = _current(request)  # what is left after the refusal (a refused first add leaves no order at all)
        return _reply(request, order, lang, order.kind if order else kind, error=_error(exc, lang))
    return _reply(request, order, lang, order.kind if order else kind)
