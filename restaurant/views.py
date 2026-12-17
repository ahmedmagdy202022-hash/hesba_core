"""RESTO-001 screens: the tables board, one order, the kitchen ticket, and the tables list."""

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin

from barcode.weighing import is_weighed
from config.money import money_round
from master_data.models import Customer, Item
from permissions.decorators import require_any_permission, require_permission
from permissions.services import user_has_permission
from printing.company import company_details
from settings_core.display_labels import choice_label
from settings_core.module_gate import closed_module
from shifts.gate import require_open_shift, shift_missing
from shifts.services import open_shift_for
from staff.models import Employee

from . import branches, brands, kitchen_copy, services
from .models import DiningTable, KitchenTicket, Order, OrderKind, OrderLine, OrderStatus
from entities.services import is_multi_entity


VIEW, TAKE, TABLES = "sales.view_sales_invoices", "sales.create_sales_invoice", "master_data.manage_items"
#: HG-048: the floor (tables, orders, kitchen tickets) without selling: a waiter holds this and not TAKE,
#: so they never take money, see the invoices or pick a cashbox.
TAKE_ORDERS = "restaurant.take_orders"
FLOOR = (VIEW, TAKE_ORDERS)


def _takes_orders(user):
    return user_has_permission(user, TAKE) or user_has_permission(user, TAKE_ORDERS)
WORDS = {
    "ar": {
        "page_title": "الطاولات والطلبات", "title": "الطاولات والطلبات", "intro": "اختار طاولة فاضية تفتح لها طلب، أو طاولة مشغولة تكمّل طلبها.",
        "free": "فاضية", "busy": "مشغولة", "seats": "كراسي", "minutes": "دقيقة", "open": "افتح", "tables": "الطاولات", "no_tables": "لسه مفيش طاولات. ضيف طاولات الصالة الأول.",
        "add_tables": "ضيف الطاولات", "others": "تيك أواي ودليفري مفتوحة", "none": "مفيش.", "new_takeaway": "تيك أواي جديد", "new_delivery": "دليفري جديد",
        "customer": "العميل", "walk_in": "— عميل نقدي —", "phone": "الموبايل", "address": "العنوان", "notes": "ملاحظات", "guests": "عدد الأفراد", "waiter": "الويتر",
        "back": "الطاولات", "menu": "المنيو", "search": "دوّر في المنيو", "all": "الكل", "no_items": "مفيش أصناف. ضيف أصناف المنيو من شاشة الأصناف.",
        "add": "ضيف", "qty": "الكمية", "note": "ملاحظة للمطبخ", "item": "الصنف", "price": "السعر", "amount": "القيمة", "total": "الإجمالي", "empty": "الطلب فاضي؛ اختار من المنيو.",
        "sent": "راح المطبخ", "new": "جديد", "voided": "ملغي", "remove": "شيل", "void": "إلغاء السطر", "void_confirm": "السطر ده راح المطبخ. تلغيه؟", "void_reason": "سبب الإلغاء",
        "send": "ابعت للمطبخ", "sent_ok": "اتبعتت تذكرة المطبخ رقم {n}.", "nothing_new": "مفيش أصناف جديدة تتبعت.", "tickets": "تذاكر المطبخ", "reprint": "اطبع تاني", "kitchen_copy_title": "نسخة المطبخ", "no_kitchen_copy": "مفيش أصناف للمطبخ في التذكرة دي (الأصناف اللي فيها مش بتطلع نسخة مطبخ).",
        "move": "انقل لطاولة", "moved": "اتنقل الطلب.", "dispatched": "الطلب خرج مع الطيار.", "cancel": "إلغاء الطلب", "cancel_confirm": "تلغي الطلب كله؟", "cancelled": "اتلغى الطلب.", "reason": "السبب",
        "pay": "الحساب", "cashbox": "الخزنة", "discount": "خصم", "tendered": "المدفوع", "print": "اطبع الإيصال", "pay_btn": "ادفع واقفل الطلب",
        "paid": "اتقفل الطلب {number} بفاتورة {invoice} بإجمالي {total}.", "change": "الباقي للعميل: {change}.", "view_only": "أخذ الطلبات للي عنده صلاحية البيع بس.",
        "closed_order": "الطلب ده مقفول.", "invoice": "الفاتورة", "table": "الطاولة", "kind": "النوع", "status": "الحالة", "opened": "اتفتح",
        "kitchen": "المطبخ", "ticket": "تذكرة", "tables_title": "طاولات الصالة", "name": "الاسم / الرقم", "area": "المكان", "sort": "الترتيب", "active": "شغالة",
        "save": "حفظ", "saved": "اتحفظت الطاولة.", "new_table": "طاولة جديدة", "edit": "تعديل", "bad_number": "اكتب رقم صحيح.",
        "ready": "جاهز", "ready_n": "جاهز {n}", "void_why": "السبب", "kitchen_screen": "شاشة المطبخ", "stations_title": "محطات المطبخ",
        "counter_title": "كاشير سريع", "calls_title": "المكالمات", "modifiers_title": "الإضافات والاختيارات", "combos_title": "الكومبو", "call_title": "دليفري برقم العميل", "zones_title": "مناطق التوصيل", "brands_title": "البراندات", "reservations_title": "الحجوزات", "preorders_title": "طلبات مسبقة", "brand": "البراند", "brand_default": "الافتراضي",
        "sent_many": "اتبعتت {count} للمطبخ ({stations}).",
        "branch": "الفرع", "choose_branch": "اختار الفرع", "no_branch_tables": "لسه مفيش طاولات في الفرع ده.",
        "split": "ادفع بأكتر من طريقة", "split_hint": "وزّع الحساب على أكتر من خزنة، زي كاش وفيزا. المجموع لازم يساوي المطلوب بالظبط.",
        "split_due": "المطلوب بالضريبة", "split_left": "الباقي", "split_row": "طريقة",
        # R2a (HG-111): «ادفع جزء» and «ادمج مع طاولة»
        "part_pay": "ادفع جزء", "part_title": "ادفع جزء من الحساب",
        "part_hint": "اختار الأصناف والكميات اللي هتتدفع دلوقتي. الجزء بيتدفع بفاتورة لوحده، والباقي يفضل على الطاولة.",
        "part_rule": "الأصناف بتتقسم بالعدد، مش بالفلوس. لو هتقسموا الحساب بالتساوي، استخدموا «ادفع بأكتر من طريقة».",
        "part_amount": "قيمة الجزء قبل الضريبة", "part_open": "افتح حساب الجزء", "part_less": "أقل", "part_more": "أكتر", "part_each": "للواحد",
        "part_made": "اتفتح حساب الجزء {number} بـ {amount}. ادفعه من هنا.", "part_of": "جزء من حساب الطاولة {table}",
        "part_of_order": "جزء من حساب {number}", "part_back": "حساب الطاولة", "put_back": "رجّع للحساب",
        "put_back_confirm": "ترجّع أصناف الجزء ده لحساب الطاولة؟", "put_back_ok": "رجعت أصناف الجزء لحساب الطاولة.",
        "parts": "أجزاء الحساب", "part_open_tag": "لسه ما اتدفعش", "part_paid_tag": "اتدفع", "part_short": "جزء مفتوح",
        "merge": "ادمج مع طاولة", "merge_hint": "حساب الطاولة اللي تختارها هيتنقل هنا بكل أصنافه وتذاكره وأفراده، وطاولتها تفضى.",
        "merge_btn": "ادمج هنا", "merged_ok": "اتدمج حساب الطاولة {table} في الحساب ده.", "merged_into": "الطلب ده اتدمج في {number}.",
    },
    "en": {
        "page_title": "Tables & orders", "title": "Tables & orders", "intro": "Tap a free table to open an order, or a busy one to carry on with its order.",
        "free": "Free", "busy": "Busy", "seats": "seats", "minutes": "min", "open": "Open", "tables": "Tables", "no_tables": "No tables yet. Add the hall's tables first.",
        "add_tables": "Add tables", "others": "Open takeaway & delivery", "none": "None.", "new_takeaway": "New takeaway", "new_delivery": "New delivery",
        "customer": "Customer", "walk_in": "— walk-in —", "phone": "Mobile", "address": "Address", "notes": "Notes", "guests": "Guests", "waiter": "Waiter",
        "back": "Tables", "menu": "Menu", "search": "Search the menu", "all": "All", "no_items": "No items. Add the menu items from the items screen.",
        "add": "Add", "qty": "Qty", "note": "Note for the kitchen", "item": "Item", "price": "Price", "amount": "Amount", "total": "Total", "empty": "The order is empty; pick from the menu.",
        "sent": "Sent", "new": "New", "voided": "Void", "remove": "Remove", "void": "Void line", "void_confirm": "This line went to the kitchen. Void it?", "void_reason": "Why it is voided",
        "send": "Send to kitchen", "sent_ok": "Kitchen ticket {n} sent.", "nothing_new": "Nothing new to send.", "tickets": "Kitchen tickets", "reprint": "Print again", "kitchen_copy_title": "Kitchen copy", "no_kitchen_copy": "Nothing for the kitchen on this ticket (its dishes do not get a kitchen copy).",
        "move": "Move to table", "moved": "Order moved.", "dispatched": "The order is out with the driver.", "cancel": "Cancel order", "cancel_confirm": "Cancel the whole order?", "cancelled": "Order cancelled.", "reason": "Reason",
        "pay": "Bill", "cashbox": "Cashbox", "discount": "Discount", "tendered": "Paid", "print": "Print the receipt", "pay_btn": "Pay and close",
        "paid": "Order {number} closed with invoice {invoice}, total {total}.", "change": "Change due: {change}.", "view_only": "Only users who can sell can take orders.",
        "closed_order": "This order is closed.", "invoice": "Invoice", "table": "Table", "kind": "Type", "status": "Status", "opened": "Opened",
        "kitchen": "Kitchen", "ticket": "Ticket", "tables_title": "Hall tables", "name": "Name / number", "area": "Area", "sort": "Order", "active": "Active",
        "save": "Save", "saved": "Table saved.", "new_table": "New table", "edit": "Edit", "bad_number": "Enter a valid number.",
        "ready": "Ready", "ready_n": "{n} ready", "void_why": "Reason", "kitchen_screen": "Kitchen screen", "stations_title": "Kitchen stations",
        "counter_title": "Quick cashier", "calls_title": "Calls", "modifiers_title": "Add-ons and choices", "combos_title": "Combos", "call_title": "Delivery by caller", "zones_title": "Delivery zones", "brands_title": "Brands", "reservations_title": "Reservations", "preorders_title": "Pre-orders", "brand": "Brand", "brand_default": "Default",
        "sent_many": "{count} sent to the kitchen ({stations}).",
        "branch": "Branch", "choose_branch": "Choose the branch", "no_branch_tables": "No tables in this branch yet.",
        "split": "Pay several ways", "split_hint": "Spread the bill over several cashboxes, such as cash and card. Together they must equal the amount to pay exactly.",
        "split_due": "To pay, VAT included", "split_left": "Left", "split_row": "Way",
        "part_pay": "Pay a part", "part_title": "Pay a part of the bill",
        "part_hint": "Choose the items and quantities paid now. The part is paid on its own invoice; the rest stays on the table.",
        "part_rule": "Items are split by count, not by money. To share the bill equally, use “Pay several ways”.",
        "part_amount": "The part before VAT", "part_open": "Open the part's bill", "part_less": "Less", "part_more": "More", "part_each": "each",
        "part_made": "Part {number} opened for {amount}. Pay it here.", "part_of": "Part of the bill of table {table}",
        "part_of_order": "Part of the bill of {number}", "part_back": "The table's bill", "put_back": "Put back on the bill",
        "put_back_confirm": "Put this part's items back on the table's bill?", "put_back_ok": "The part's items are back on the table's bill.",
        "parts": "Parts of the bill", "part_open_tag": "Not paid yet", "part_paid_tag": "Paid", "part_short": "Open part",
        "merge": "Merge with a table", "merge_hint": "The bill of the table you choose comes here with all its items, tickets and guests, and its table is free.",
        "merge_btn": "Merge here", "merged_ok": "Table {table}'s bill is merged into this one.", "merged_into": "This order was merged into {number}.",
    },
}
#: R8 (HG-118): the bill box's deposit rows (only when the table's seated reservation holds a deposit; R10: or the order's collected pre-order).
DEPOSIT_BILL_WORDS = {
    "ar": {"deposit": "عربون الحجز", "due": "المطلوب بعد العربون", "note": "العربون بيتخصم من الحساب لو اتدفع باسم عميل الحجز نفسه.",
           # R10 (HG-119): the same rows for a collected pre-order's deposit
           "preorder_deposit": "عربون الطلب المسبق", "preorder_note": "العربون بيتخصم من الحساب لو اتدفع باسم عميل الطلب نفسه."},
    "en": {"deposit": "Booking deposit", "due": "To pay after the deposit", "note": "The deposit comes off the bill when it is paid in the booking customer's name.",
           "preorder_deposit": "Pre-order deposit", "preorder_note": "The deposit comes off the bill when it is paid in the pre-order customer's name."},
}
KIND_AR = {OrderKind.DINE_IN: "صالة", OrderKind.TAKEAWAY: "تيك أواي", OrderKind.DELIVERY: "دليفري"}


def _lang(request):
    return "en" if request.GET.get("lang") == "en" or request.POST.get("lang") == "en" else "ar"


def _pick(model, raw, **filters):
    raw = str(raw or "")
    return model.objects.filter(pk=raw, **filters).first() if raw.isdigit() else None


def _own_cashbox(raw, order):
    """The cashbox a bill is paid into: only one the pay form itself lists (the order's entity's, active, never a held kind; R12)."""

    raw = str(raw or "")
    return branches.cashboxes(order).filter(pk=raw).first() if raw.isdigit() else None


#: R2b (HG-110): how many (cashbox, amount) rows the bill's «ادفع بأكتر من طريقة» box offers at most.
SPLIT_ROWS = 4


def _tenders(post, order, words):
    """R2b (HG-110): the bill's split rows as [(cashbox, amount), ...]. A row with no amount is skipped; a row whose cashbox
    is not one the form lists (another branch's, inactive, a held kind) keeps ``None`` so the bill is refused, not shortened."""

    rows = []
    for index in range(SPLIT_ROWS):
        raw = (post.get(f"tender_amount_{index}") or "").strip()
        if raw:
            rows.append((_own_cashbox(post.get(f"tender_cashbox_{index}"), order), _money(raw, words)))
    return rows


def _split_defaults(cashboxes, first):
    """R2b: the cashbox each split row starts on: the bill's own default first, then the card machine, then the rest."""

    from sales.pos_buttons import card_cashbox

    boxes = list(cashboxes)
    machine = card_cashbox(cashboxes)
    ordered = [box for box in (first, machine) if box is not None]
    ordered += [box for box in boxes if box not in ordered]
    count = min(SPLIT_ROWS, max(2, len(boxes)))
    return [ordered[index] if index < len(ordered) else None for index in range(count)]


def _table(raw):
    """A table by a pk as a form sends it, in the entity being worked in only (R12): another branch's is as if none was sent."""

    raw = str(raw or "")
    return branches.tables().filter(pk=raw).first() if raw.isdigit() else None


def _money(raw, words):
    try:
        value = Decimal(str(raw or "0").strip().replace(",", ""))
    except InvalidOperation:
        raise ValidationError(words["bad_number"])
    if not value.is_finite() or value < 0:
        raise ValidationError(words["bad_number"])
    return value


def _kind_label(order, lang):
    return KIND_AR.get(order.kind, order.kind) if lang == "ar" else order.get_kind_display()


def _base(request, **extra):
    lang = _lang(request)
    context = {"lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": WORDS[lang], "page_title": WORDS[lang]["page_title"],
               "can_take": _takes_orders(request.user), "can_sell": user_has_permission(request.user, TAKE),
               "can_see_invoices": user_has_permission(request.user, VIEW), "can_tables": user_has_permission(request.user, TABLES),
               "can_report": user_has_permission(request.user, REPORT_VIEW), "can_costing": user_has_permission(request.user, COST_VIEW),
               "can_kds": user_has_permission(request.user, TAKE_ORDERS), "links": INSIGHT_WORDS[lang]}
    context.update(extra)
    return context


def _order_url(order, lang):
    return f"{reverse('restaurant:order', args=[order.pk])}?lang={lang}"


def _error(exc, lang):
    from sales.pos import WORDS as POS_WORDS, _error_text
    from settings_core.ui_messages import translate  # I18N-001: engine refusals in the screen's language

    return translate(_error_text(exc, POS_WORDS[lang]), lang)


def _ready_count(order):
    """R4: how many of an order's live lines the kitchen marked ready (there is no «served» step yet, so this stays until the bill)."""

    return sum(1 for line in order.lines.all() if line.ready_at and not line.voided and not line.parent_id)  # R1a: dishes, not their add-ons


@require_any_permission(*FLOOR)
def board(request):
    lang = _lang(request)
    words = WORDS[lang]
    if request.method == "POST":
        if not _takes_orders(request.user):
            raise PermissionDenied("Taking orders needs sales.create_sales_invoice or restaurant.take_orders.")
        kind = request.POST.get("kind", OrderKind.DINE_IN)
        if kind == "platform":  # R14 (HG-120): «طلب منصة», a delivery order for the platform with its number, in the platform's branch
            from . import platforms

            chosen = next((one for one in platforms.active() if str(one.customer.pk) == str(request.POST.get("platform") or "")), None)
            try:
                order = platforms.open_order(request.user, chosen, request.POST.get("number"), address=request.POST.get("address", ""),
                                             phone=request.POST.get("phone", ""), brand=request.POST.get("brand") or None, lang=lang)
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect(f"{reverse('restaurant:board')}?lang={lang}")
            return redirect(_order_url(order, lang))
        entity = None
        if kind != OrderKind.DINE_IN and branches.group_mode():  # R12: across the group, a takeaway or a delivery names its branch
            entity = branches.pick(request.user, request.POST.get("entity"))
            if entity is None:
                messages.error(request, services.MESSAGES[lang]["branch"])
                return redirect(f"{reverse('restaurant:board')}?lang={lang}")
        try:
            order = services.open_order(
                request.user, kind=kind, table=_table(request.POST.get("table")), guests=request.POST.get("guests") or 1, entity=entity,
                customer=_pick(Customer, request.POST.get("customer"), active=True), waiter=_pick(Employee, request.POST.get("waiter"), active=True),
                address=request.POST.get("address", ""), phone=request.POST.get("phone", ""), notes=request.POST.get("notes", ""), lang=lang,
                delivery_fee=request.POST.get("delivery_fee"), brand=request.POST.get("brand") if kind != OrderKind.DINE_IN else None,  # R11 (HG-117)
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect(f"{reverse('restaurant:board')}?lang={lang}")
        return redirect(_order_url(order, lang))
    tables, others = services.board()
    now = timezone.now()
    for row in tables:
        if row["order"]:
            row["minutes"] = int((now - row["order"].opened_at).total_seconds() // 60)
            row["ready"] = _ready_count(row["order"])
            row["ready_label"] = words["ready_n"].format(n=row["ready"])
    ready = {order.pk: _ready_count(order) for order in others}
    from . import qr
    from .views_qr import requests_context

    waiting = qr.waiting()  # R5a (HG-115): what the guests asked from the tables' QR pages (stale ones are swept first)
    asked = qr.counts(waiting)
    for row in tables:
        row["requests"] = asked.get(row["table"].pk, 0)
    grouped = branches.group_mode()
    groups = [{**choice, "tables": [row for row in tables if row["table"].entity_id == choice["pk"]]} for choice in branches.choices(request.user, lang)] if grouped else []
    return render(request, "restaurant/board.html", _base(
        request, tables=tables, others=[{"order": order, "kind_label": _kind_label(order, lang), "ready": ready[order.pk],
                                         "ready_label": words["ready_n"].format(n=ready[order.pk]),
                                         "branch": order.entity.display(lang) if grouped else ""} for order in others],
        customers=Customer.objects.filter(active=True).order_by("name"), waiters=Employee.objects.filter(active=True),
        platform_choices=_platform_choices(), pfw=_platform_words(lang),
        branch_groups=groups, branch_choices=branches.choices(request.user, lang) if grouped else [],
        **brand_pickers(request.user, lang, grouped),
        **requests_context(waiting, lang, _takes_orders(request.user)),
    ))


def _platform_words(lang):
    from .views_platforms import PLATFORM_ORDER_WORDS

    return PLATFORM_ORDER_WORDS[lang]


def _platform_choices():
    """R14 (HG-120): the board's «طلب منصة» picker: the platforms an order can be opened for in the branch being worked in."""

    from entities.current import current_entity

    from . import platforms

    working = current_entity()
    found = platforms.active()
    if working is None:
        return found
    return [one for one in found if platforms._entity_pk(one.courier.cashbox.entity_id) == working.pk]


def _platform_box(order, lang):
    """R14 (HG-120): a platform order's own panel: its platform and number, and once paid its steps through T14's shipment
    (posted on the account → with the platform's rider → collected → settled), read from ``shipping``. None for any other order."""

    from shipping.models import ShipmentStatus

    from . import platforms

    platform = platforms.of_order(order)
    if platform is None:
        return None
    box = {"platform": platform, "name": platform.name, "number": platforms.number_of(order), "percent": f"{platform.commission.normalize():f}",
           "shipment": None, "step": "open", "fee": None, "words": _platform_words(lang)}
    if order.status != OrderStatus.PAID or not order.invoice_id:
        return _platform_text(box)
    found = platforms.shipment(order)
    box["fee"] = found.fee if found is not None else platform.commission_on(order.invoice.total_amount)
    box["shipment"] = found
    steps = {None: "posted", ShipmentStatus.WITH_COURIER: "handed", ShipmentStatus.DELIVERED: "collected", ShipmentStatus.SETTLED: "settled"}
    box["step"] = steps.get(found.status if found is not None else None, "other")
    if box["step"] == "other":
        box["state"] = choice_label(found, "status", lang)
    order_of_steps = ["posted", "handed", "collected", "settled"]
    reached = order_of_steps.index(box["step"]) if box["step"] in order_of_steps else 0
    box["track"] = [{"key": key, "label": box["words"][key], "done": index < reached, "now": index == reached} for index, key in enumerate(order_of_steps)]
    return _platform_text(box)


def _platform_text(box):
    values = {"name": box["name"], "percent": box["percent"], "fee": f"{box['fee']:,.2f}" if box["fee"] is not None else "", "state": box.get("state", "")}
    box["text"] = {key: value.format(**values) for key, value in box["words"].items()}
    return box


def brand_pickers(user, lang, grouped):
    """R11 (HG-117): the brand pickers of the takeaway and the delivery forms: ``brand_groups`` is ``[{label, brands: [{pk, label, default}]}]`` for the
    branches that have an active brand, and empty when none has (the forms are then exactly as before). Across the group each branch is a group of
    options; the server accepts only a brand of the very branch the order opens in."""

    entities = [choice["entity"] for choice in branches.choices(user, lang)] if grouped else [branches.working_entity()]
    rows = [{"label": entity.display(lang), "brands": [{"pk": one.pk, "label": one.label(lang), "default": one.is_default} for one in found]}
            for entity, found in brands.choices(entities)]
    return {"brand_groups": rows, "brand_grouped": grouped}


def _price_of(order):
    """R14 (HG-120): ``price_of(item)`` for the order page's menu when the order's customer has an active price list (the price
    ``services.add_item`` will give the line), else None (the menu price, as before)."""

    if not order.customer_id:
        return None
    from pricing.services import customer_list, list_prices

    book = customer_list(order.customer)
    if book is None:
        return None
    prices = list_prices(book)
    return lambda item: prices[item.pk] if item.pk in prices else money_round(item.default_sale_price)


def _raw_ingredient_ids():
    """RS-02: items the waiter's menu keeps out of the way: an ingredient of some dish that is not itself a dish (no recipe of
    its own) and has never been put on an order. The recipe link is the only existing signal that tells rice from a dish, and it
    is a guess, so these are never removed: the order page leaves them off the «الكل» view and still shows them under their own
    category and in the search, so an ingredient that is also sold as it is (bread, milk) can always be ordered. A flag on the
    item would do this exactly (the planned restaurants task)."""

    from .models import DishIngredient

    ingredients = set(DishIngredient.objects.values_list("ingredient_id", flat=True))
    if not ingredients:
        return set()
    dishes = set(DishIngredient.objects.values_list("dish_id", flat=True))
    ordered = set(OrderLine.objects.filter(item_id__in=ingredients).values_list("item_id", flat=True))
    return ingredients - dishes - ordered


def _menu(brand=None):
    items = Item.objects.filter(active=True).exclude(item_code__in=services.OFF_MENU_CODES).select_related("category").order_by("category__category_code", "item_name")
    items = brands.menu_items(items, brand)  # R11 (HG-117): the brand's categories; the whole menu when it has none
    categories, seen = [], set()
    for item in items:
        if item.category_id and item.category_id not in seen:
            seen.add(item.category_id)
            categories.append(item.category)
    return items, categories


def _menu_context(brand, price_of, lang, taking):
    """The menu half of a screen that takes orders (the order page and the counter), built once so they cannot drift apart: the dish tiles,
    the categories, the choice sheets (R1a), the combo sheets (R1b), the size families, and the ingredient guess (RS-02).
    ``taking`` False builds no sheets (a closed order shows none). ``price_of`` is R14's customer-list price, or None for the menu's."""

    from .models import Combo
    from .views_combos import COMBO_WORDS, combo_sheets
    from .views_modifiers import MODIFIER_WORDS, menu_entries, sheets

    items, categories = _menu(brand)
    raw_ids = _raw_ingredient_ids()
    choice_sheets = sheets(items, lang, price_of) if taking else []  # R1a
    combo_choice_sheets = combo_sheets(items, lang) if taking else []  # R1b
    on_sheet = {sheet["combo"].item_id: sheet["combo"].pk for sheet in combo_choice_sheets}
    for item in items:  # R1b: a combo's tile opens its sheet (the same objects the menu's tiles show)
        item.combo_sheet = on_sheet.get(item.pk)
    hidden = set(Combo.objects.values_list("item_id", flat=True)) - set(on_sheet)  # a combo with nothing to choose now is not a dish
    if hidden:
        items = [item for item in items if item.pk not in hidden]
    for item in items:
        item.shown_price = price_of(item) if price_of else item.default_sale_price
        item.weighed = is_weighed(item)  # R-WEIGHT-001: sold by the kilo; the counter's tile asks for the weight
    sheet_items = {sheet["item"].pk for sheet in choice_sheets}
    menu, size_sheets = menu_entries(items, sheet_items, lang, price_of)
    return {"items": items, "categories": categories, "raw_ids": raw_ids, "sheets": choice_sheets, "sheet_items": sheet_items, "mw": MODIFIER_WORDS[lang],
            "combo_sheets": combo_choice_sheets, "cw": COMBO_WORDS[lang], "menu": menu, "size_sheets": size_sheets}


@require_any_permission(*FLOOR)
def order_detail(request, pk):
    lang = _lang(request)
    words = WORDS[lang]
    order = get_object_or_404(branches.orders(Order.objects.select_related("table", "customer", "waiter", "invoice", "entity", "split_from__table", "merged_into", "brand")),
                              pk=pk)  # R12: another branch's is a 404
    if request.method == "POST":
        if not _takes_orders(request.user):
            raise PermissionDenied("Taking orders needs sales.create_sales_invoice or restaurant.take_orders.")
        action = request.POST.get("action", "")
        if action in SELLING_ACTIONS and not user_has_permission(request.user, TAKE):
            raise PermissionDenied("Billing, dispatching or cancelling an order needs sales.create_sales_invoice.")
        line = _pick(OrderLine, request.POST.get("line"), order=order)
        try:
            if action == "add":
                from .views_modifiers import posted_options

                services.add_item(order, _pick(Item, request.POST.get("item"), active=True), request.user, request.POST.get("quantity") or 1,
                                  request.POST.get("note", ""), lang, options=posted_options(request.POST))  # R1a: the sheet's choices
            elif action == "combo":  # R1b (HG-112): the combo sheet's one choice per slot, and each component's own add-ons
                from .models import Combo
                from .views_combos import posted_choices, posted_component_options

                picks = posted_choices(request.POST)
                services.add_combo(order, _pick(Combo, request.POST.get("combo")), request.user, picks, request.POST.get("quantity") or 1,
                                   request.POST.get("note", ""), lang, options=posted_component_options(request.POST, picks))
            elif action == "qty" and line:
                services.change_line(line, request.user, quantity=request.POST.get("quantity"), note=request.POST.get("note"), lang=lang)
            elif action == "void" and line:
                services.void_line(line, request.user, lang, reason=request.POST.get("reason", ""))
            elif action == "send":
                ticket = services.send_to_kitchen(order, request.user, lang)
                if ticket is None:
                    messages.info(request, words["nothing_new"])
                else:
                    batch = ticket.batch
                    if len(batch) == 1:
                        messages.success(request, words["sent_ok"].format(n=ticket.sequence))
                    else:  # R4: one ticket per station, each printed on its own page
                        names = ("، " if lang == "ar" else ", ").join(dict.fromkeys(t.station.label(lang) if t.station_id else words["kitchen"] for t in batch))
                        count = ("تذكرتين" if len(batch) == 2 else f"{len(batch)} تذاكر") if lang == "ar" else f"{len(batch)} tickets"
                        messages.success(request, words["sent_many"].format(count=count, stations=names))
                    if request.POST.get("print", "1") == "1" and kitchen_copy.printable(batch):  # R-BUTCHER-001: nothing for the kitchen, nothing to print
                        upto = f"&upto={batch[-1].sequence}" if len(batch) > 1 else ""
                        return redirect(f"{reverse('restaurant:ticket', args=[ticket.pk])}?lang={lang}&autoprint=1{upto}")
            elif action == "move":
                services.move_table(order, _table(request.POST.get("table")), request.user, lang)
                messages.success(request, words["moved"])
            elif action == "split":  # R2a (HG-111): «ادفع جزء»
                parts = {key[len("part_"):]: value for key, value in request.POST.items() if key.startswith("part_")}
                part = services.split_order(order, parts, request.user, lang)
                messages.success(request, words["part_made"].format(number=part.number, amount=f"{part.total:,.2f}"))
                return redirect(_order_url(part, lang))
            elif action == "put_back":
                parent = services.put_back(order, request.user, lang)
                messages.success(request, words["put_back_ok"])
                return redirect(_order_url(parent, lang))
            elif action == "merge":
                other = _open_order(request.POST.get("other"))
                services.merge_orders(order, other, request.user, lang)
                messages.success(request, words["merged_ok"].format(table=other.table.name if other.table else other.number))
            elif action == "dispatch":
                services.dispatch(order, _pick(Employee, request.POST.get("driver"), active=True), request.user,
                                  delivery_fee=request.POST.get("delivery_fee"), lang=lang)
                messages.success(request, words["dispatched"])
            elif action in ("platform_hand_over", "platform_collected"):  # R14 (HG-120): T14's ship and deliver, unchanged
                from . import platforms

                if action == "platform_hand_over":
                    platforms.hand_over(order, request.user, lang)
                else:
                    platforms.collected(order, request.user, lang)
                messages.success(request, _platform_words(lang)["handed_ok" if action == "platform_hand_over" else "collected_ok"].format(name=order.customer.name))
            elif action == "cancel_pay_link":  # R5b (HG-121): unlock an order the guest is paying from the table
                from . import pay_at_table

                if not user_has_permission(request.user, pay_at_table.RECEIVE):
                    raise PermissionDenied("Cancelling a table's payment link needs sales.receive_customer_payment.")
                pay_at_table.cancel(order, request.user, lang)
                messages.success(request, TABLE_PAY_WORDS[lang]["cancelled"])
            elif action == "cancel":
                services.cancel_order(order, request.user, request.POST.get("reason", ""), lang)
                messages.success(request, words["cancelled"])
                return redirect(f"{reverse('restaurant:board')}?lang={lang}")
            elif action == "pay":
                require_open_shift(request.user, lang)  # Restaurants R13: the till's own rule (AN4), before anything is made or posted
                split = request.POST.get("split") == "1"  # R2b (HG-110): with it off, the split rows are not read at all
                invoice, change = services.pay(
                    order, request.user, cashbox=_own_cashbox(request.POST.get("cashbox"), order),
                    discount=_money(request.POST.get("discount"), words), tendered=_money(request.POST.get("tendered"), words),
                    customer=_pick(Customer, request.POST.get("customer"), active=True), lang=lang,
                    **({"tenders": _tenders(request.POST, order, words)} if split else {}),
                    **_posted_offer(request, lang),  # R6 (HG-114): the coupon, the points and the gift card the bill box worked out
                )
                text = words["paid"].format(number=order.number, invoice=invoice.invoice_number, total=f"{invoice.total_amount:,.2f}")
                if change:
                    text += " " + words["change"].format(change=f"{change:,.2f}")
                messages.success(request, text)
                if request.POST.get("print") == "1" and closed_module("/print/") is None:
                    return redirect(f"/print/sales/{invoice.pk}/?lang={lang}&format=receipt&autoprint=1")
                if order.split_from_id:  # R2a: a part paid, back to the rest of its table's bill
                    return redirect(_order_url(order.split_from, lang))
                if _is_platform_order(order):  # R14 (HG-120): back to the order, where it is handed to the platform's rider
                    return redirect(_order_url(order, lang))
                return redirect(f"{reverse('restaurant:board')}?lang={lang}")
        except ValidationError as exc:
            messages.error(request, _error(exc, lang))
        return redirect(_order_url(order, lang) + ("#menu" if action in ("add", "combo") else ""))
    from . import combos, modifiers

    lines = list(order.lines.select_related("item", "ticket", "combo__item"))
    taking = order.status == OrderStatus.OPEN and _takes_orders(request.user)
    price_of = _price_of(order)  # R14 (HG-120): the menu shows what a dish costs on this order (its customer's list)
    menu_context = _menu_context(order.brand, price_of, lang, taking)
    cashboxes = branches.cashboxes(order)  # R12: the order's branch's, whatever entity the biller works in
    shift = open_shift_for(request.user)
    shift_box = shift.cashbox if shift and cashboxes.filter(pk=shift.cashbox_id).exists() else None
    default_cashbox = shift_box or cashboxes.filter(is_default=True).first() or cashboxes.first()
    free_tables = DiningTable.objects.filter(active=True, entity_id=order.entity_id).exclude(orders__status=OrderStatus.OPEN)
    families = combos.blocks(modifiers.grouped(lines))  # R1b: each combo taken is one block of its components
    platform_box = _platform_box(order, lang)  # R14 (HG-120)
    # R6 (HG-114); R14: a platform order takes no offer, coupon, points or gift card of ours (it is posted on credit to the platform)
    offer_box = _offer_box(request, order, lines, lang) if order.status == OrderStatus.OPEN and platform_box is None else None
    from . import qr
    from .views_qr import requests_context

    asked = qr.waiting(order.table) if order.status == OrderStatus.OPEN and order.table_id else []  # R5a (HG-115)
    due_total = (offer_box["summary"]["cash_due"] if offer_box else services.bill_total(order, lines)) if order.status == OrderStatus.OPEN else None
    # R8 (HG-118): the seated reservation's held deposit, shown in the bill box and taken off what the drawer is asked for. None with no deposit.
    deposit_box = services.deposit_due(order, order.customer, due_total) if due_total is not None and order.customer_id else None
    return render(request, "restaurant/order.html", _base(
        request, order=order, lines=lines, **menu_context, **_charge_context(order, lines, lang, offer_box), offer_box=offer_box,
        kind_label=_kind_label(order, lang),
        families=families, **_split_merge_context(order, families, request.user, lang),
        drivers=Employee.objects.filter(active=True) if order.kind == OrderKind.DELIVERY else [], dw=DELIVERY_WORDS[lang],
        status_label=choice_label(order, "status", lang), is_open=order.status == OrderStatus.OPEN,
        pending=any(not line.ticket_id and not line.voided for line in lines), tickets=order.tickets.select_related("station"),
        cashboxes=cashboxes, default_cashbox=default_cashbox,
        split_rows=_split_defaults(cashboxes, default_cashbox) if order.status == OrderStatus.OPEN and len(cashboxes) > 1 else [],  # R2b
        bill_total=deposit_box["due"] if deposit_box else due_total, deposit_box=deposit_box, deposit_words=DEPOSIT_BILL_WORDS[lang],
        branch_label=order.entity.display(lang) if is_multi_entity() else "", brand_label=brands.label(order, lang),
        shift_missing=shift_missing(request.user),
        customers=Customer.objects.filter(active=True).order_by("name"), free_tables=free_tables, platform_box=platform_box,
        can_collect=user_has_permission(request.user, "sales.receive_customer_payment"),
        **requests_context(asked, lang, _takes_orders(request.user)), requests_order=order.pk,
        table_pay=_table_pay(order, request.user, lang), tpw=TABLE_PAY_WORDS[lang],
    ))


#: R5b (HG-121): the order page's «الدفع من الطاولة» box and the tables page's online-payments user.
TABLE_PAY_WORDS = {
    "ar": {
        "title": "الدفع من الطاولة", "amount": "مبلغ الرابط", "until": "الرابط شغال لحد",
        "waiting": "الضيف بيدفع الحساب من الطاولة دلوقتي، والطلب مقفول: مفيش إضافة ولا تعديل ولا إلغاء ولا تقسيم ولا دمج ولا نقل ولا دفع لحد ما الدفع يخلص أو تلغي الرابط.",
        "paid": "الحساب اتدفع من الطاولة واترحّل في حساب «بوابة الدفع».",
        "review": "الضيف دفع {amount} أونلاين ومفيش حاجة اترحّلت، والطلب مفتوح. راجع العملية في شاشة بوابة الدفع، ولو الفلوس وصلت حاسب الطاولة بنفسك في حساب «بوابة الدفع».",
        "ended": "رابط الدفع من الطاولة انتهى أو اتلغى، والطلب مفتوح عادي.",
        "cancel": "الغي رابط الدفع", "cancel_confirm": "لو الضيف دفع بعد الإلغاء، الدفعة مش هتترحّل وهتحتاج مراجعة. تكمّل؟",
        "cancelled": "اتلغى رابط الدفع، والطلب اتفتح تاني.", "states": {"waiting": "مستني الدفع", "paid": "اتدفع", "review": "محتاج مراجعة", "ended": "انتهى"},
        "setting_title": "الدفع من الطاولة", "setting_user": "مستخدم الدفع أونلاين", "setting_none": "مفيش (الدفع من الطاولة مقفول)",
        "setting_intro": "الضيف بيدفع حساب الطاولة من صفحة الـ QR على صفحة شركة الدفع، والحساب بيترحّل باسم المستخدم ده في حساب «بوابة الدفع». من غير مستخدم، زرار «ادفع» مش بيظهر.",
        "setting_rights": "اعمل له دور فيه صلاحيتين بس: «البيع» و«تجهيز الأطباق الناقصة من خاماتها عند الحساب».",
        "setting_save": "احفظ", "setting_saved": "اتحفظ مستخدم الدفع أونلاين.",
    },
    "en": {
        "title": "Paying from the table", "amount": "Link amount", "until": "Link live until",
        "waiting": "The guest is paying the bill from the table now, so the order is locked: nothing can be added, changed, voided, split, merged, moved or paid until the payment finishes or you cancel the link.",
        "paid": "The bill was paid from the table and posted into the “بوابة الدفع” account.",
        "review": "The guest paid {amount} online and nothing was posted; the order is open. Check the transaction on the payment gateway screen and, if the money arrived, settle the table yourself into the “بوابة الدفع” account.",
        "ended": "The table's payment link expired or was cancelled; the order is open as usual.",
        "cancel": "Cancel the payment link", "cancel_confirm": "If the guest pays after this, the payment is not posted and needs a review. Continue?",
        "cancelled": "The payment link was cancelled and the order is open again.", "states": {"waiting": "Waiting for payment", "paid": "Paid", "review": "Needs review", "ended": "Ended"},
        "setting_title": "Paying from the table", "setting_user": "Online payments user", "setting_none": "None (paying from the table is off)",
        "setting_intro": "The guest pays the table's bill from the QR page on the payment company's page, and the bill is posted as this user into the “بوابة الدفع” account. With no user chosen, “Pay” does not show.",
        "setting_rights": "Give it a role with two permissions only: selling, and making missing plates from their ingredients at payment.",
        "setting_save": "Save", "setting_saved": "The online payments user was saved.",
    },
}


def _table_pay(order, user, lang):
    """R5b (HG-121): the order's latest table pay link for the order page, or None when it never had one."""

    from settings_core.templatetags.hesba_format import money

    from . import pay_at_table

    found = pay_at_table.state(order)
    if found is None:
        return None
    link, kind = found["link"], found["kind"]
    words = TABLE_PAY_WORDS[lang]
    paid = link.paid_amount if link.paid_amount is not None else link.amount
    note = link.transactions.filter(needs_review=True).values_list("note", flat=True).first() or ""
    return {"link": link, "kind": kind, "label": words["states"][kind], "text": words[kind].format(amount=money(paid)), "note": note if kind == "review" else "",
            "until": timezone.localtime(link.expires_at).strftime("%H:%M"),
            "can_cancel": kind == "waiting" and order.status == OrderStatus.OPEN and user_has_permission(user, pay_at_table.RECEIVE)}


CHARGE_WORDS = {
    "ar": {"title": "الخدمة والحد الأدنى", "percent": "نسبة الخدمة (%)", "kinds": "الخدمة بتتحسب على", "minimum": "الحد الأدنى للفرد (صالة بس)",
           "intro": "الخدمة بتتحسب على الأكل بعد خصومات الكومبو، والحد الأدنى للفرد على طلبات الصالة بس. سيب الخانة فاضية لو مش مستخدمها.",
           "rules": "خصم الحساب بيتخصم بعد الضريبة ومش بيقلّل الخدمة، ورسوم التوصيل مش بتدخل في الخدمة. لو الطاولة دفعت على أجزاء، كل جزء عليه خدمة أكله بس، وفرق الحد الأدنى بيتحسب مرة واحدة على حساب الطاولة نفسه على أكل الطاولة كله.",
           "save": "احفظ الخدمة والحد الأدنى", "saved": "اتحفظت الخدمة والحد الأدنى.", "off": "مش مستخدمة",
           "codes": "الإيصال الإلكتروني: {codes} من شاشة الأصناف. لحد ما يتسجل، إيصال الحساب اللي فيه خدمة أو فرق حد أدنى بيتحجز «ما اتصدرش»، وبعد التسجيل تصدره تاني.",
           "check": "اطبع الشيك", "check_title": "الشيك", "check_note": "ده مش فاتورة: الحساب بيتقفل عند الكاشير، وأي خصم بيتخصم وقت الدفع.",
           "subtotal": "قبل الضريبة", "vat": "الضريبة", "total": "الإجمالي", "print": "اطبع", "guests": "أفراد",
           "part_note": "الحد الأدنى بيتحسب على حساب الطاولة نفسه، مش على الجزء.",
           "parent_note": "فرق الحد الأدنى هنا محسوب على أكل الطاولة كله، ومنه الأجزاء اللي اتدفعت.",
           "kind_dine_in": "صالة", "kind_takeaway": "تيك أواي", "kind_delivery": "دليفري"},
    "en": {"title": "Service charge and minimum", "percent": "Service charge (%)", "kinds": "The service charge applies to", "minimum": "Minimum per guest (dine-in only)",
           "intro": "The service charge is worked out on the food after combo discounts; the minimum per guest applies to dine-in bills only. Leave a box empty to switch it off.",
           "rules": "The bill discount comes after VAT and does not reduce the service charge, and the delivery fee is never in it. When a table pays in parts, each part pays service on its own food, and the minimum's top-up is settled once, on the table's own bill, against all the table's food.",
           "save": "Save the service charge and minimum", "saved": "Service charge and minimum saved.", "off": "Not used",
           "codes": "E-receipt: {codes} from the items screen. Until it has one, the receipt of a bill with a service charge or a top-up is held as “not issued”; issue it again once the code is in.",
           "check": "Print the check", "check_title": "Check", "check_note": "This is not an invoice: the bill is closed at the till, and any discount is taken when paying.",
           "subtotal": "Before VAT", "vat": "VAT", "total": "Total", "print": "Print", "guests": "guests",
           "part_note": "The minimum is settled on the table's own bill, never on a part.",
           "parent_note": "The top-up here counts all the table's food, the paid parts included.",
           "kind_dine_in": "Dine in", "kind_takeaway": "Takeaway", "kind_delivery": "Delivery"},
}


def _charge_context(order, lines, lang, offer_box=None):
    """R3 (HG-113): the bill box's top-up and service rows and its total before VAT, from the same preview that ``pay`` posts.
    A closed order shows the charge lines its invoice really has. With both settings off and no charge line, the page is as
    before: ``total`` is ``Order.total`` and nothing else is added.

    R6 (HG-114): the offer is a row too, «عرض: …» with what it takes off, before the charges (the service is worked out after
    it). An open order reads the preview whenever promotions are on (or the bill box's own, with its coupon and customer); a
    paid one shows the offer its invoice recorded. With promotions off, or no offer running, nothing changes."""

    from . import charges, offers

    words = CHARGE_WORDS[lang]
    config = charges.settings()
    rows, note, offer_rows, bill = [], "", [], None
    if order.status == OrderStatus.OPEN:
        if offer_box is not None:
            bill = offer_box["bill"]
        elif config.on or offers.promotions_on():
            bill = charges.preview(order, lines, lang, config)
        if bill is not None:
            rows = [{"kind": row["kind"], "description": row["description"], "amount": row["net"]} for row in bill["rows"] if row["kind"] in ("min", "service")]
            if bill["offer"]:
                offer_rows = [{"description": offers.words(lang)["offer_row"].format(name=bill["promotion"].name), "amount": bill["offer"]}]
            if config.minimum is not None and order.kind == OrderKind.DINE_IN:
                if order.split_from_id:
                    note = words["part_note"]
                elif order.splits.filter(status=OrderStatus.PAID).exists():
                    note = words["parent_note"]
    elif order.invoice_id:
        kinds = {charges.MIN_ITEM_CODE: "min", charges.SERVICE_ITEM_CODE: "service"}
        rows = [{"kind": kinds[line.item.item_code], "description": line.description or line.item.item_name, "amount": line.line_total_amount}
                for line in order.invoice.lines.select_related("item").filter(item__item_code__in=charges.CHARGE_CODES).order_by("line_number")]
        from promotions.models import InvoicePromotion

        offer_rows = [{"description": offers.words(lang)["offer_row"].format(name=use.promotion.name), "amount": use.discount}
                      for use in InvoicePromotion.objects.filter(invoice_id=order.invoice_id).select_related("promotion")]
    offer_off = sum((row["amount"] for row in offer_rows), Decimal("0"))
    total = money_round(order.total - offer_off + sum((row["amount"] for row in rows), Decimal("0")))
    shown = bool(offer_rows) or bool(offer_box and offer_box["active"])
    return {"total": total, "charge_rows": rows, "charge_note": note, "chw": words, "offer_rows": offer_rows,
            "can_check": (config.on or shown) and order.status == OrderStatus.OPEN and any(not line.voided for line in lines)}


def _offer_fields(data):
    """R6 (HG-114): the bill box's «خصم أو نقاط أو كارت هدية» as typed (the page's query, or the pay form's copy of it)."""

    return {key: str(data.get(key) or "").strip()[:60] for key in ("phone", "customer", "coupon", "redeem_points", "gift_code", "gift_amount")}


def _offer_box(request, order, lines, lang):
    """R6 (HG-114): the bill worked out with what the cashier typed in the bill box (sent as the page's query, so the printed
    check can carry it too): the customer by mobile (POS-002's directory) or by the list, the coupon, the points and the gift
    card, each checked by the till's own rules. A refused one is named and left out; the rest still count. None when
    promotions, loyalty and gift cards are all off (the page is then exactly as before R6)."""

    from sales.pos import WALK_IN_CODE, _gift_card_part

    from . import charges, offers

    user = request.user
    if not offers.any_on(user):
        return None
    text = offers.words(lang)
    fields = _offer_fields(request.GET)
    errors = []
    customer = _pick(Customer, fields["customer"], active=True)
    if fields["phone"] and customer is None:
        customer = offers.find_customer(fields["phone"])
        if customer is None:
            errors.append(text["no_customer"])
    named = customer or order.customer
    payer = named or Customer.objects.filter(customer_code=WALK_IN_CODE).first()  # never made here: the page writes nothing
    config = charges.settings()
    coupon = fields["coupon"] if offers.promotions_on() else ""
    try:
        bill = charges.preview(order, lines, lang, config, offers.Offer(coupon=coupon, customer=payer))
    except ValidationError as exc:
        errors.append(_error(exc, lang))
        coupon = ""
        bill = charges.preview(order, lines, lang, config, offers.Offer(customer=payer))
    spent, points_off = 0, Decimal("0.00")
    raw_points = fields["redeem_points"] if offers.loyalty_on() else ""
    if raw_points:
        try:
            spent, points_off = offers.points_part(payer, raw_points, bill["rows"], lang)
        except ValidationError as exc:
            errors.append(text["points_walk_in"] if named is None else _error(exc, lang))
    gift = None
    if fields["gift_code"] and offers.gift_cards_on(user):
        try:
            gift = _gift_card_part({"gift_code": fields["gift_code"], "gift_amount": fields["gift_amount"]}, lang, user)
            _check_gift(gift, order, bill["total"] - points_off, lang)
        except ValidationError as exc:
            errors.append(_error(exc, lang))
            gift = None
    balance = None
    if named is not None and offers.loyalty_on():
        from loyalty.services import balance as points_balance

        balance = points_balance(named)
    kept = {"phone": fields["phone"], "customer": str(named.pk) if named else "", "coupon": coupon, "redeem_points": str(spent) if spent else "",
            "gift_code": fields["gift_code"] if gift else "", "gift_amount": f"{gift[1]:.2f}" if gift else ""}
    from urllib.parse import urlencode

    from settings_core.templatetags.hesba_format import money

    lines_text = {"customer_line": text["customer_found"].format(name=named.name) if named else "",
                  "balance_line": text["balance"].format(points=max(balance["points"], 0), value=money(balance["value"])) if balance else "",
                  "points_line": text["points_row"].format(points=spent) if spent else "",
                  "gift_line": text["gift_row"].format(card=gift[0].number) if gift else ""}
    return {"fields": fields, "kept": kept, "errors": errors, "bill": bill, "customer": named, "balance": balance, "words": text, **lines_text,
            "summary": offers.summary(bill, spent, points_off, gift), "active": any(fields.values()),
            "query": urlencode({key: value for key, value in kept.items() if value and key != "phone"}),
            "coupon_on": offers.promotions_on(), "points_on": offers.loyalty_on(), "gift_on": offers.gift_cards_on(user)}


def _check_gift(gift, order, due, lang):
    """The card's own refusals, said on the bill box before paying (the payment checks them again in ``giftcards.redeem``):
    a card of another branch's entity (R12, HG-034), a balance below the amount, an amount above what the bill asks."""

    from giftcards import services as giftcards

    from . import branches

    card, amount = gift
    text = giftcards.MESSAGES["en" if lang == "en" else "ar"]
    location = branches.selling_location(order)
    entity = getattr(location, "entity", None) if location is not None else None
    if entity is None:
        from entities.services import main_entity

        entity = main_entity()
    giftcards.check_card(card, entity, text)
    held = giftcards.balance(card)
    if amount > held:
        raise ValidationError(text["above_balance"].format(balance=f"{held:,.2f}"))
    if amount > due:
        raise ValidationError("err_gift_amount")


def _posted_offer(request, lang):
    """R6 (HG-114): the pay form's copy of the bill box (hidden fields), as ``services.pay`` takes it. Nothing when none was
    sent, so a bill paid without the box is the plain payment it always was."""

    from sales.pos import _gift_card_part

    from . import offers

    post = request.POST
    extra = {}
    if (post.get("coupon") or "").strip():
        extra["coupon"] = post["coupon"].strip()
    if (post.get("redeem_points") or "").strip():
        extra["points"] = post["redeem_points"].strip()
    gift = _gift_card_part(post, lang, request.user)  # the till's own check: the switch, giftcards.sell, the code, the amount
    if gift is not None:
        extra["gift"] = gift
    for key, name in (("promotion_seen", "promotion_seen"), ("points_seen", "points_seen")):
        if name in post:
            extra[key] = offers.seen_value(post.get(name))
    return extra


@require_any_permission(*FLOOR)
def check(request, pk):
    """R3 (HG-113): «اطبع الشيك»: the bill before paying, row by row as ``pay`` will post it (``charges.preview``). It closes
    and posts nothing; printing it is audited. The floor's own permission, as the kitchen ticket's."""

    from django.http import Http404

    from . import charges

    lang = _lang(request)
    order = get_object_or_404(branches.orders(Order.objects.select_related("table", "waiter", "split_from__table", "brand")), pk=pk)  # R12
    if order.status != OrderStatus.OPEN:
        raise Http404("Only an open order has a check to print.")
    lines = list(order.lines.select_related("item", "combo__item"))
    offer_box = _offer_box(request, order, lines, lang)  # R6 (HG-114): the bill box's coupon, customer, points and card ride on the link
    bill = offer_box["bill"] if offer_box is not None else charges.preview(order, lines, lang=lang)
    rows, seen = [], set()
    for row in bill["rows"]:
        line = row["line"]
        head = ""
        if line is not None and line.bundle and line.bundle not in seen:
            seen.add(line.bundle)
            head = line.combo.label(lang)
        if row["kind"] == "food":
            name = line.item.item_name
        elif row["kind"] == "addon":
            name = "+ " + (line.options or line.item.item_name)
        else:
            name = row["description"]
        rows.append({"row": row, "name": name, "combo": head, "bundle": line.bundle if line is not None else None})
    services._audit(order, request.user, "print_check", {"number": order.number, "subtotal": f"{bill['subtotal']:.2f}", "tax": f"{bill['tax']:.2f}",
                                                         "total": f"{bill['total']:.2f}", "service": f"{bill['service']:.2f}", "topup": f"{bill['topup']:.2f}",
                                                         "rows": len(rows), **({"offer": f"{bill['offer']:.2f}"} if bill["offer"] else {})})
    summary = offer_box["summary"] if offer_box is not None else None
    saved_text = ""
    if bill["offer"]:  # R6: the offer is already in the rows above (each «− …»); the guest is told what it saved, not shown it twice
        from settings_core.templatetags.hesba_format import money

        from . import offers

        saved_text = offers.words(lang)["saved"].format(amount=money(bill["offer"]), name=bill["promotion"].name)
    return render(request, "restaurant/check.html", _base(request, order=order, bill=bill, rows=rows, chw=CHARGE_WORDS[lang], kind_label=_kind_label(order, lang),
                                                        company=company_details(), now=timezone.localtime(), summary=summary, saved_text=saved_text, brand_name=brands.label(order, lang), brand_header=order.brand.header if order.brand_id else "",
                                                        ow=offer_box["words"] if offer_box is not None else None, ck=check_layout()))


def _save_charges(request, lang):
    """R3 (HG-113): the tables page's «الخدمة والحد الأدنى» form, with the page's own permission to change things."""

    from . import charges

    if not user_has_permission(request.user, TABLES):
        raise PermissionDenied("Changing the service charge and minimum needs master_data.manage_items.")
    try:
        charges.save_settings({"percent": request.POST.get("percent", ""), "kinds": request.POST.getlist("kinds"), "minimum": request.POST.get("minimum", "")},
                              request.user, lang)
    except ValidationError as exc:
        return " ".join(exc.messages)
    messages.success(request, CHARGE_WORDS[lang]["saved"])
    return ""


def _charges_form(lang, posted=None):
    from . import charges

    words = CHARGE_WORDS[lang]
    config = charges.settings()
    if posted is not None:
        values = {"percent": posted.get("percent", ""), "minimum": posted.get("minimum", ""), "kinds": posted.getlist("kinds")}
    else:
        values = {"percent": f"{config.percent.normalize():f}" if config.percent is not None else "",
                  "minimum": f"{config.minimum:.2f}" if config.minimum is not None else "", "kinds": list(config.kinds)}
    kinds = [{"value": kind, "label": words[f"kind_{kind}"], "checked": kind in values["kinds"]} for kind in OrderKind.values]
    uncoded = charges.uncoded_items() if config.on else []
    return {"charges_form": values, "charge_kinds": kinds, "chw": words,
            "charge_codes": words["codes"].format(codes=_uncoded_text(uncoded, lang)) if uncoded else ""}


def _uncoded_text(codes, lang):
    if lang == "en":
        return f"item {codes[0]} needs an EGS or GS1 code" if len(codes) == 1 else f"items {' and '.join(codes)} need an EGS or GS1 code"
    return f"الصنف {codes[0]} محتاج كود EGS أو GS1" if len(codes) == 1 else f"الصنفين {' و'.join(codes)} محتاجين كود EGS أو GS1"


def _open_order(raw):
    """R2a: another open order by a pk as the merge form sends it, in the entity being worked in only (R12)."""

    raw = str(raw or "")
    return branches.orders(Order.objects.filter(status=OrderStatus.OPEN)).select_related("table").filter(pk=raw).first() if raw.isdigit() else None


def _split_merge_context(order, families, user, lang):
    """R2a (HG-111): what the order page shows for «ادفع جزء» and «ادمج مع طاولة». An order that never splits or merges gets
    nothing that changes the page: no parts, and the two tools only where they can do something."""

    is_open = order.status == OrderStatus.OPEN
    may = is_open and _takes_orders(user) and not order.split_from_id
    rows = []
    if may and order.kind != OrderKind.DELIVERY:
        for family in families:
            if "combo" in family:  # R1b: a combo is one row, split whole, at what it charges
                if not family["voided"]:
                    members = family["members"]
                    rows.append({"line": family["head"], "addons": [], "each": family["amount"], "whole": True, "name": family["combo"].label(lang),
                                 "detail": " + ".join(member["line"].item.item_name for member in members)})
                continue
            line = family["line"]
            if line.voided:
                continue
            each = line.unit_price + sum((addon.unit_price for addon in family["addons"]), Decimal("0"))
            rows.append({"line": line, "addons": family["addons"], "each": each, "whole": line.quantity % 1 == 0, "name": line.item.item_name, "detail": ""})
    splittable = len(rows) > 1 or any(row["line"].quantity >= 2 for row in rows)
    merge_choices = []
    if may and order.kind == OrderKind.DINE_IN:
        merge_choices = list(branches.orders(Order.objects.filter(status=OrderStatus.OPEN, kind=OrderKind.DINE_IN, entity_id=order.entity_id, split_from=None))
                             .exclude(pk=order.pk).exclude(table=None).select_related("table").order_by("table__sort_order", "table__name"))
    parts = list(order.splits.exclude(status=OrderStatus.MERGED).select_related("invoice").prefetch_related("lines").order_by("pk"))
    for part in parts:  # R3 (HG-113): a part at what its bill asks (open) or asked (paid), service included; Order.total with the settings off
        part.bill = _charge_context(part, list(part.lines.all()), lang)["total"]
    words = WORDS[lang]
    heading = ""
    if order.split_from_id:
        table = order.home_table
        heading = words["part_of"].format(table=table.name) if table else words["part_of_order"].format(number=order.split_from.number)
    return {"part_heading": heading, "merged_text": words["merged_into"].format(number=order.merged_into.number) if order.merged_into_id else "","part_rows": rows if splittable else [], "merge_choices": merge_choices, "parts": parts,
            "parent": order.split_from if order.split_from_id else None,
            "merged_into": order.merged_into if order.merged_into_id else None}


#: What only someone who sells may do on an order: take the money, send it out with a driver (it carries a fee), cancel it.
SELLING_ACTIONS = frozenset({"pay", "dispatch", "cancel", "platform_hand_over", "platform_collected"})  # R14: a platform order's own steps too


def _is_platform_order(order):
    from . import platforms

    return platforms.of_order(order) is not None


@xframe_options_sameorigin  # R-BUTCHER-001: the counter prints the ticket from a hidden frame of its own page
@require_any_permission(*FLOOR)
def ticket(request, pk):
    """The kitchen ticket to print. ``upto`` (from a send that made several, one per station) adds the tickets up to that
    sequence: each is its own page, so each station's printer takes its own."""

    lang = _lang(request)
    first = get_object_or_404(branches.tickets(KitchenTicket.objects.select_related("order", "order__table", "order__waiter", "order__brand", "sent_by", "station")), pk=pk)
    upto = request.GET.get("upto", "")
    tickets = [first]
    if upto.isdigit() and int(upto) > first.sequence:
        tickets += list(first.order.tickets.select_related("order", "order__table", "order__waiter", "sent_by", "station")
                        .filter(sequence__gt=first.sequence, sequence__lte=int(upto)))
    from .modifiers import addon_label, grouped

    skip = kitchen_copy.no_kitchen_ids()  # R-BUTCHER-001: dishes that do not go to the kitchen are left off the ticket

    def dishes(ticket):
        # R1a (HG-109): each dish with its free choices and its add-ons printed under it; an add-on is never a dish of its own.
        # R1b (HG-112): a combo's name is printed once over its components on this ticket.
        rows, seen = [], set()
        for line, addons in grouped(ticket.lines.select_related("item", "combo__item")):
            if line.item_id in skip:
                continue
            head = line.combo.label(lang) if line.bundle and line.bundle not in seen else ""
            if line.bundle:
                seen.add(line.bundle)
            rows.append({"line": line, "addons": [{"line": addon, "label": addon_label(addon)} for addon in addons], "combo": head})
        return rows

    cards = [{"ticket": one, "dishes": dishes(one), "sent_at": timezone.localtime(one.sent_at), "station": one.station.label(lang) if one.station_id else ""}
             for one in tickets]
    for card in cards:  # R-RECEIPT-001: shown only when the shop puts the total on its ticket; display only, read from the lines as they are
        card["total"] = sum((row["line"].amount + sum((add["line"].amount for add in row["addons"] if not add["line"].voided), Decimal("0.00"))
                             for row in card["dishes"] if not row["line"].voided), Decimal("0.00"))
    cards = [card for card in cards if card["dishes"]]  # a ticket left with no dish prints nothing; if none is left the page says so and does not print
    return render(request, "restaurant/ticket.html", _base(
        request, ticket=first, order=first.order, cards=cards, kind_label=_kind_label(first.order, lang), company=company_details(),
        brand_name=brands.label(first.order, lang), tk=ticket_layout(lang=lang),
    ))


def ticket_layout(layout=None, lang="ar"):
    """R-RECEIPT-001: the shop's ticket paper width, font and blocks; None while it is all as it was, so the page is the one it always was."""

    from printing import receipt_layout

    layout = layout or receipt_layout.load()
    if layout["ticket_width"] == "80" and layout["ticket_font"] == "normal" and receipt_layout.ticket_is_default(layout):
        return None
    return {"width": layout["ticket_width"], "font": layout["ticket_font"], "prices": layout["ticket_prices"], "header_text": layout["header_text"],
            "extra_text": layout["extra_text"], "total_label": receipt_layout.UI["en" if lang == "en" else "ar"]["ticket_total"],
            "blocks": None if receipt_layout.ticket_is_default(layout) else receipt_layout.for_template(layout["ticket"])}


def check_layout(layout=None):
    from printing import receipt_layout

    layout = layout or receipt_layout.load()
    return None if layout["width"] == "80" and layout["font"] == "normal" else {"width": layout["width"], "font": layout["font"]}


@require_permission(VIEW)
def tables(request):
    lang = _lang(request)
    words = WORDS[lang]
    error = ""
    form = {"seats": 4, "active": True}
    raw = str(request.GET.get("edit") or request.POST.get("pk") or "")
    editing = get_object_or_404(branches.tables(), pk=int(raw)) if raw.isdigit() else None  # R12: another branch's table is a 404
    grouped = branches.group_mode()
    charges_error, posted = "", None
    if request.method == "POST" and request.POST.get("action") == "online_pay":  # R5b (HG-121): its own form; never a table save
        from . import pay_at_table

        if not (user_has_permission(request.user, TABLES) and user_has_permission(request.user, pay_at_table.RECEIVE)):
            raise PermissionDenied("Choosing the online payments user needs master_data.manage_items and sales.receive_customer_payment.")
        try:
            pay_at_table.save_online_user(request.POST.get("online_user", ""), request.user, lang)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, TABLE_PAY_WORDS[lang]["setting_saved"])
        return redirect(f"{reverse('restaurant:tables')}?lang={lang}#online-pay")
    if request.method == "POST" and request.POST.get("action") == "charges":  # R3 (HG-113): its own form; never a table save
        charges_error = _save_charges(request, lang)
        if not charges_error:
            return redirect(f"{reverse('restaurant:tables')}?lang={lang}")
        posted = request.POST
    elif request.method == "POST":
        if not user_has_permission(request.user, TABLES):
            raise PermissionDenied("Changing tables needs master_data.manage_items.")
        form = request.POST
        data = {key: request.POST.get(key, "") for key in ("name", "area", "seats", "sort_order")}
        data["active"] = request.POST.get("active") == "on"
        try:
            entity = branches.pick(request.user, request.POST.get("entity")) if grouped else None  # a branch works in its own
            if grouped and entity is None and editing is None:
                raise ValidationError(services.MESSAGES[lang]["branch"])
            services.save_table(data, request.user, editing, lang, entity=entity)
        except ValidationError as exc:
            error = " ".join(exc.messages)
        else:
            messages.success(request, words["saved"])
            return redirect(f"{reverse('restaurant:tables')}?lang={lang}")
    elif editing:
        form = {"name": editing.name, "area": editing.area, "seats": editing.seats, "sort_order": editing.sort_order, "active": editing.active,
                "entity": editing.entity_id}
    chosen = str(form.get("entity") or "")
    return render(request, "restaurant/tables.html", _base(request, rows=branches.tables(DiningTable.objects.select_related("entity")), form=form, editing=editing,
                                                         error=error, branch_choices=branches.choices(request.user, lang) if grouped else [], chosen_branch=chosen,
                                                         charges_error=charges_error, qw=_qr_words(lang), **_charges_form(lang, posted),
                                                         online_pay=_online_pay_form(request.user, lang)))


def _online_pay_form(user, lang):
    """R5b (HG-121): the tables page's «الدفع من الطاولة» section, shown while the online-payment capability is on."""

    from payments import services as payments

    from . import pay_at_table

    if not payments.enabled():
        return None
    chosen = pay_at_table.online_user()
    return {"words": TABLE_PAY_WORDS[lang], "chosen": chosen, "users": pay_at_table.eligible_users(),
            "can_change": user_has_permission(user, TABLES) and user_has_permission(user, pay_at_table.RECEIVE)}


def _qr_words(lang):
    from .views_qr import QR_WORDS

    return QR_WORDS[lang]


REPORT_VIEW, COST_VIEW = "reports.view_all_sales_report", "inventory.view_cost"
DELIVERY_WORDS = {
    "ar": {"fee": "رسوم التوصيل", "driver": "الطيار", "dispatch": "خرج مع الطيار", "change_driver": "غيّر الطيار", "out": "خرج", "at": "الساعة",
           "deliveries": "الدليفري", "deliveries_intro": "طلبات الدليفري المدفوعة لكل طيار: عددها ورسوم التوصيل ووقت التوصيل من خروجه لحد ما اتقفل.",
           "count": "طلبات", "fees": "رسوم التوصيل", "minutes": "متوسط التوصيل (دقيقة)", "no_driver": "من غير طيار"},
    "en": {"fee": "Delivery fee", "driver": "Driver", "dispatch": "Out with the driver", "change_driver": "Change the driver", "out": "Left", "at": "at",
           "deliveries": "Deliveries", "deliveries_intro": "Paid delivery orders per driver: how many, the delivery fees, and the time from leaving to closing.",
           "count": "Orders", "fees": "Delivery fees", "minutes": "Average delivery (min)", "no_driver": "No driver"},
}
INSIGHT_WORDS = {
    "ar": {"costing": "تكلفة الأطباق", "costing_intro": "مكوّنات الطبق الواحد وتكلفتها بمتوسط تكلفة الخامة النهارده، قصاد سعر البيع. ده حساب تقديري للتسعير. الطبق اللي عليه «بيتخصم من المخزن» بيتحضّر من مكوناته قبل ما يتباع؛ غيره البيع مش بيخصم خامات.",
           "dish": "الطبق", "price": "سعر البيع", "cost": "تكلفة الطبق", "margin": "الهامش", "margin_pct": "نسبة الهامش", "ingredients": "المكوّنات",
           "no_recipe": "لسه مالوش مكوّنات", "edit": "المكوّنات", "ingredient": "الخامة", "quantity": "الكمية للطبق", "save": "حفظ", "saved": "اتحفظت المكوّنات.",
           "back": "تكلفة الأطباق", "add_row": "سطر زيادة", "report": "تقرير المطعم",
           "others": "فيه كمان فواتير بيع من غير طلب مطعم (فواتير شركات أو من شاشة البيع) بـ {other}، فكل مبيعات الفترة {all}، وده رقم لوحة القيادة.",
           "report_intro": "الطلبات المدفوعة اللي فاتورتها مترحّلة. قيمة الطلب صافي البيع (قبل الضريبة وبعد المرتجعات)، وقيمة الطبق بسعر المنيو قبل خصم الطلب.",
           "from": "من", "to": "لحد", "go": "اعرض", "orders": "طلبات", "sales": "المبيعات", "average": "متوسط الطلب", "guests": "أفراد في الصالة",
           "minutes": "دقيقة متوسط القعدة", "by_hour": "حسب الساعة", "hour": "الساعة", "peak": "أزحم ساعة", "top": "الأكثر مبيعًا", "qty": "الكمية",
           "tables": "الطاولات", "table": "الطاولة", "per_day": "طلب في اليوم", "stay": "متوسط القعدة (دقيقة)", "waiters": "الويترز", "waiter": "الويتر",
           "no_waiter": "من غير ويتر", "kinds": "نوع الطلب", "kind": "النوع", "waste": "الهالك والفاقد", "waste_intro": "اللي اتشال من المخزن بتسوية في الفترة دي، بسببها.",
           "item": "الصنف", "date": "التاريخ", "reason": "السبب", "value": "القيمة", "no_waste": "مفيش هالك متسجّل في الفترة دي.", "nothing": "مفيش طلبات مدفوعة في الفترة دي.",
           "bad_period": "الفترة مش مظبوطة؛ اتعرض الشهر ده.", "delivery_fee": "رسوم التوصيل", "dine_in": "صالة", "takeaway": "تيك أواي", "delivery": "دليفري", "total": "الإجمالي",
           "combo_discount": "خصم الكومبو", "combo_discount_note": "الأطباق فوق بسعر المنيو؛ ده اللي الكومبو وفّره على العملاء منها، فالأطباق ناقص الرقم ده بتساوي صافي سطورها.",
           "service": "الخدمة", "min_topup": "فرق الحد الأدنى",
           "by_brand": "حسب البراند", "brand": "البراند", "no_brand": "من غير براند",
           "brand_note": "الطلب المتفتح قبل ما تتعمل البراندات بيظهر في «من غير براند»؛ الفاتورة والضريبة والمخزن واحدة لكل البراندات.",
           "charges_note": "الخدمة وفرق الحد الأدنى سطور على الفواتير، مش أطباق، فمش داخلين في الأكثر مبيعًا. الأطباق ناقص خصم الكومبو زائد الخدمة وفرق الحد الأدنى بتساوي مبيعات الطلبات قبل الضريبة (من غير رسوم التوصيل والمرتجعات)."},
    "en": {"costing": "Dish costs", "costing_intro": "What one plate uses and what it costs at today's average ingredient cost, against its price. An estimate for pricing. A dish marked “Taken from stock” is made from its ingredients before it sells; selling any other dish takes nothing out of stock.",
           "dish": "Dish", "price": "Price", "cost": "Plate cost", "margin": "Margin", "margin_pct": "Margin %", "ingredients": "Ingredients",
           "no_recipe": "No ingredients yet", "edit": "Ingredients", "ingredient": "Ingredient", "quantity": "Quantity per plate", "save": "Save", "saved": "Ingredients saved.",
           "back": "Dish costs", "add_row": "Another row", "report": "Restaurant report",
           "others": "There are also sales invoices without a restaurant order (company invoices or from the sales screen) worth {other}, so the period's sales are {all}, the dashboard figure.",
           "report_intro": "Paid orders whose invoice is posted. An order's value is its net sales (before tax, after returns); a dish's is at menu price, before the order's discount.",
           "from": "From", "to": "To", "go": "Show", "orders": "Orders", "sales": "Sales", "average": "Average order", "guests": "Guests seated",
           "minutes": "min average stay", "by_hour": "By hour", "hour": "Hour", "peak": "Busiest hour", "top": "Best sellers", "qty": "Qty",
           "tables": "Tables", "table": "Table", "per_day": "orders a day", "stay": "Average stay (min)", "waiters": "Waiters", "waiter": "Waiter",
           "no_waiter": "No waiter", "kinds": "Order type", "kind": "Type", "waste": "Waste and losses", "waste_intro": "What was taken out of stock by adjustment in this period, with its reason.",
           "item": "Item", "date": "Date", "reason": "Reason", "value": "Value", "no_waste": "No waste recorded in this period.", "nothing": "No paid orders in this period.",
           "bad_period": "The period was not valid; showing this month.", "delivery_fee": "Delivery fee", "dine_in": "Dine in", "takeaway": "Takeaway", "delivery": "Delivery", "total": "Total",
           "combo_discount": "Combo discount", "combo_discount_note": "The dishes above are at menu price; this is what combos saved customers on them, so the dishes less this figure come to their lines' net value.",
           "service": "Service charge", "min_topup": "Minimum charge top-up",
           "by_brand": "By brand", "brand": "Brand", "no_brand": "No brand",
           "brand_note": "An order opened before brands were set up shows under “No brand”; the invoice, the tax and the stock are one for every brand.",
           "charges_note": "The service charge and the minimum's top-up are invoice lines, not dishes, so they are not among the best sellers. The dishes less the combo discount plus the service charge and the top-up come to the orders' sales before VAT (delivery fees and returns aside)."},
}


def _dishes():
    """The menu's dishes: services, and (RESTO-004) the stock dishes made in the kitchen from a recipe."""

    from django.db.models import Q

    from . import kitchen

    return (Item.objects.filter(Q(is_stock_tracked=False) | Q(pk__in=kitchen.kitchen_dish_ids()), active=True)
            .exclude(item_code__in=services.OFF_MENU_CODES).order_by("item_name"))


KITCHEN_WORDS = {
    "ar": {"title": "الخصم من المخزن", "off": "الطبق ده خدمة: بيعه مش بيخصم خامات من المخزن، والتكلفة اللي فوق تقديرية.",
           "on": "الطبق ده بيتحضّر في المطبخ: كل طبق بيتعمل من مكوّناته (بتتخصم من المخزن بتكلفتها) قبل ما يتباع، وتكلفته الحقيقية بتدخل في تكلفة المبيعات.",
           "switch": "اخصم الخامات لما الطبق يتباع", "switch_hint": "لو الطبق اتباع قبل كده، هيتعمل له صنف مخزني جديد بنفس الاسم والسعر يحل محله في المنيو، والقديم يفضل لفواتيره.",
           "switched": "اتحوّل الطبق: من دلوقتي بيتحضّر من مكوّناته قبل ما يتباع.", "prepare": "حضّر كمية دلوقتي", "quantity": "عدد الأطباق",
           "prepared": "اتحضّر {quantity} طبق.", "in_stock": "جاهز في المخزن", "auto": "لو الجاهز مش كفاية وقت الحساب: اللي عنده صلاحية تسوية المخزون الناقص بيتحضّر له لوحده، والكاشير بيبيع من الجاهز بس. ولو خامة ناقصة، الحساب بيقف ويقول هي إيه.",
           "badge": "بيتخصم من المخزن",
           # HG-107: «إلغاء التحضير»
           "preps": "آخر التحضيرات", "no_preps": "لسه مفيش تحضيرات للطبق ده.", "plates": "طبق", "per_plate": "تكلفة الطبق", "by": "سجّله",
           "cancel": "إلغاء التحضير", "reason": "سبب الإلغاء", "cancelled_state": "اتلغى", "why": "السبب",
           "cancel_note": "الإلغاء بيخرّج أطباق التحضير من المخزن ويرجّع كل مكوّناتها بنفس التكلفة اللي خرجت بيها. لو في أطباق منه خرجت من المخزن بعده، مينفعش يتلغي.",
           "cancelled": "اتلغى التحضير: الأطباق خرجت من المخزن وكل المكوّنات رجعت بتكلفتها.", "waiting": "طلب إلغاء التحضير ده مستني موافقة."},
    "en": {"title": "Taking it out of stock", "off": "This dish is a service: selling it takes no ingredients out of stock, and the cost above is an estimate.",
           "on": "This dish is made in the kitchen: each plate is made from its ingredients (taken out of stock at their cost) before it is sold, and its real cost goes into the cost of sales.",
           "switch": "Take the ingredients out of stock when it sells", "switch_hint": "If the dish was sold before, a new stock item with the same name and price takes its place on the menu; the old one stays for its invoices.",
           "switched": "Switched: from now on the dish is made from its ingredients before it is sold.", "prepare": "Prepare a quantity now", "quantity": "Plates",
           "prepared": "{quantity} plates prepared.", "in_stock": "Ready in stock", "auto": "If not enough is ready at the bill: for someone who may adjust stock the rest is made on the spot; a cashier sells only what is ready. If an ingredient is short, the bill stops and says which.",
           "badge": "Taken from stock",
           "preps": "Recent preparations", "no_preps": "No preparations of this dish yet.", "plates": "plates", "per_plate": "Cost a plate", "by": "By",
           "cancel": "Cancel the preparation", "reason": "Reason for cancelling", "cancelled_state": "Cancelled", "why": "Reason",
           "cancel_note": "Cancelling takes the preparation's plates out of stock and brings every ingredient back at the cost it left at. Once some of its plates have left stock since, it cannot be cancelled.",
           "cancelled": "Preparation cancelled: the plates left stock and every ingredient came back at its cost.", "waiting": "Cancelling this preparation is waiting for approval."},
}


@require_permission(COST_VIEW)
def menu_costing(request):
    from . import insights

    lang = _lang(request)
    words = INSIGHT_WORDS[lang]
    from . import kitchen

    dishes = list(_dishes())
    rows = insights.menu_costing(dishes)
    return render(request, "restaurant/costing.html", _base(request, page_title=words["costing"], iw=words, rows=rows,
                                                          kitchen_ids=kitchen.kitchen_dish_ids(dishes), kw=KITCHEN_WORDS[lang],
                                                          can_edit=user_has_permission(request.user, TABLES)))


@require_permission(COST_VIEW)
def dish_ingredients(request, pk, run=None):
    from . import insights

    lang = _lang(request)
    words = INSIGHT_WORDS[lang]
    dish = get_object_or_404(_dishes(), pk=pk)
    from django.db.models import Q

    kept = dish.dish_ingredients.values_list("ingredient_id", flat=True)  # one made inactive since still shows, so the page saves
    ingredients = Item.objects.filter(Q(active=True) | Q(pk__in=kept), is_stock_tracked=True).order_by("item_name")
    from . import kitchen

    kw = KITCHEN_WORDS[lang]
    error = ""
    if request.method == "POST" and request.POST.get("action") == "cancel_preparation":  # HG-107
        return _cancel_preparation(request, dish, lang)
    if request.method == "POST" and request.POST.get("action") == "groups":  # R1a: its own form; never reaches the ingredients' save below
        if not user_has_permission(request.user, TABLES):
            raise PermissionDenied("Changing a dish's add-ons and choices needs master_data.manage_items.")
        from .views_modifiers import save_dish_groups

        return save_dish_groups(request, dish, lang)
    if request.method == "POST" and request.POST.get("action") in ("kitchen", "prepare"):
        try:
            if request.POST["action"] == "kitchen":  # RESTO-004
                dish = kitchen.make_in_kitchen(dish, request.user, lang)
                messages.success(request, kw["switched"])
            else:
                run = kitchen.prepare(dish, request.POST.get("quantity", ""), request.user, lang)
                from settings_core.templatetags.hesba_format import qty

                messages.success(request, kw["prepared"].format(quantity=qty(run.output_quantity)))
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
        return redirect(f"{reverse('restaurant:dish', args=[dish.pk])}?lang={lang}")
    if request.method == "POST":
        if not user_has_permission(request.user, TABLES):
            raise PermissionDenied("Changing a dish's ingredients needs master_data.manage_items.")
        chosen = ingredients.in_bulk([int(raw) for raw in request.POST.getlist("ingredient") if str(raw).isdigit()])
        lines = [(chosen.get(int(raw)) if str(raw).isdigit() else None, qty)
                 for raw, qty in zip(request.POST.getlist("ingredient"), request.POST.getlist("quantity"))]
        try:
            insights.save_ingredients(dish, lines, request.user, lang)
        except ValidationError as exc:
            error = " ".join(exc.messages)
        else:
            messages.success(request, words["saved"])
            return redirect(f"{reverse('restaurant:costing')}?lang={lang}")
    from .views_modifiers import dish_groups_context

    current = list(dish.dish_ingredients.select_related("ingredient"))
    rows = [{"ingredient": row.ingredient_id, "quantity": row.quantity} for row in current] + [{"ingredient": None, "quantity": ""}] * 3
    if request.method == "POST":
        rows = [{"ingredient": int(raw) if str(raw).isdigit() else None, "quantity": qty}
                for raw, qty in zip(request.POST.getlist("ingredient"), request.POST.getlist("quantity"))]
    return render(request, "restaurant/dish_ingredients.html", _base(request, page_title=dish.item_name, iw=words, dish=dish, rows=rows,
                                                                   ingredients=ingredients, cost=insights.plate_cost(dish, current), error=error,
                                                                   can_edit=user_has_permission(request.user, TABLES), kw=kw,
                                                                   kitchen_made=kitchen.is_kitchen_made(dish), in_stock=_in_stock(dish),
                                                                   preparations=_preparations(dish, lang, run), can_cancel=kitchen.may_cancel(request.user),
                                                                   **dish_groups_context(dish, lang)))


def _preparations(dish, lang, asked=None):
    """HG-107: the dish's recent preparations, each with why it cannot be cancelled now and whether a request waits.

    ``asked``: a preparation the person was sent here for (from the stock screen or the approvals inbox). It is listed
    first even when it is older than the recent ones, so a preparation that can still be cancelled is never out of reach;
    one that is not this dish's here is a 404."""

    from approvals.models import ApprovalRequest, ApprovalStatus
    from django.http import Http404

    from . import kitchen

    runs = kitchen.preparations(dish)
    if asked is not None:
        found = kitchen.preparation_of(dish, asked)
        if found is None:
            raise Http404("Not one of this dish's preparations here.")
        runs = [found] + [run for run in runs if run.pk != found.pk]
    waiting = set(ApprovalRequest.objects.filter(action=kitchen.CANCEL_RUN, status=ApprovalStatus.PENDING, object_id__in=[run.pk for run in runs])
                  .values_list("object_id", flat=True))
    return [{"run": run, "posted": run.status == "posted", "why_not": kitchen.why_not(run, lang), "waiting": run.pk in waiting} for run in runs]


def _cancel_preparation(request, dish, lang):
    """HG-107: «إلغاء التحضير». The order is the run page's (``manufacturing.views.run_detail``): who may, the run in
    this entity and of this dish, what ``cancel_run`` would refuse said now, then the approval hold, then the cancel."""

    from approvals.gate import held
    from django.http import Http404
    from manufacturing.services import check_cancellable
    from settings_core.ui_messages import translate

    from . import kitchen

    back = redirect(f"{reverse('restaurant:dish', args=[dish.pk])}?lang={lang}")
    words = kitchen._words(lang)
    if not kitchen.may_cancel(request.user):
        messages.error(request, words["cancel_manage"])
        return back
    run = kitchen.preparation_of(dish, request.POST.get("run")) if kitchen.on_menu(dish) else None
    if run is None:
        raise Http404("Not one of this dish's preparations here.")
    try:
        reason = check_cancellable(run, request.POST.get("reason", ""), lang)
        if held(request, kitchen.CANCEL_RUN, run.pk, {"reason": reason, "lang": lang}, run.number):
            return back
        kitchen.cancel_preparation(run, request.user, reason, lang, dish=dish)
    except ValidationError as exc:
        messages.error(request, translate(" ".join(exc.messages), lang))
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, KITCHEN_WORDS[lang]["cancelled"])
    return back


def _in_stock(dish):
    """Plates of a kitchen dish ready in the selling location, else None."""

    from inventory.services import get_item_location_stock_quantity

    from . import kitchen

    if not dish.is_stock_tracked:
        return None
    location = kitchen._location()
    return get_item_location_stock_quantity(dish, location) if location is not None else None


def _period(request, words):
    from datetime import date

    today = timezone.localdate()
    first, last, note = today.replace(day=1), today, ""
    if request.GET.get("from") or request.GET.get("to"):
        try:
            last = min(date.fromisoformat(request.GET.get("to")), today) if request.GET.get("to") else last  # days still to come never dilute it
            first = date.fromisoformat(request.GET.get("from")) if request.GET.get("from") else last.replace(day=1)
            if first > last or (last - first).days > 366:
                raise ValueError
        except ValueError:
            first, last, note = today.replace(day=1), today, words["bad_period"]
    return first, last, note


@require_permission(REPORT_VIEW)
def report(request):
    from . import insights

    lang = _lang(request)
    words = INSIGHT_WORDS[lang]
    first, last, note = _period(request, words)
    data = insights.period_report(first, last)
    for row in data["kinds"]:
        row["label"] = words.get(row["kind"], row["kind"])
    show_brands = brands.exist()  # R11 (HG-117): «حسب البراند» only where a brand was ever set up
    for row in data["brands"]:
        row["label"] = row["brand"].label(lang) if row["brand"] else words["no_brand"]
        row["branch"] = row["brand"].entity.display(lang) if row["brand"] and branches.group_mode() else ""
    waste_rows, waste_total = insights.waste(first, last)
    # TRACK-ACTS W14: the report counts restaurant orders only; name the rest so it agrees with the dashboard.
    from reports.selectors import profit_totals
    from settings_core.templatetags.hesba_format import money

    all_sales = profit_totals(date_from=first, date_to=last)["sales"]
    others = words["others"].format(other=money(all_sales - data["totals"]["sales"]), all=money(all_sales)) if all_sales > data["totals"]["sales"] else ""
    return render(request, "restaurant/report.html", _base(request, page_title=words["report"], iw=words, first=first, last=last, note=note, others=others,
                                                         deliveries=insights.deliveries(first, last), dw=DELIVERY_WORDS[lang],
                                                         today=timezone.localdate(), waste=waste_rows, waste_total=waste_total, show_brands=show_brands,
                                                         pfw=_platform_words(lang),
                                                         can_cost=user_has_permission(request.user, COST_VIEW), **data))
