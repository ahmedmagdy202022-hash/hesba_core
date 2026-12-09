"""R-RECEIPT-001 «شكل البون»: how the shop's receipt and kitchen ticket look.

One SystemSetting row (``print.receipt_layout``, JSON) holds the paper width, the font size and, for the sales receipt and for the
kitchen ticket, a list of blocks: each block can be shown or hidden, moved up or down, aligned and (for text) made smaller, larger or
bold. Nothing here touches an amount: only the item lines and the grand total are always printed, every other row is the owner's
choice, and hiding is display only. The defaults are today's receipt and ticket, so a shop that never opens the designer gets the
same page as before (the views draw the old markup unless the layout was changed).

A block the tax authority may ask for (tax number, commercial register, the e-receipt QR) can be hidden like any other; the settings
page then shows a non-blocking warning and the audit entry records which of them were hidden.
"""

import json

from django.core.exceptions import ValidationError
from django.db import transaction

from audit.models import AuditEventType, AuditLog
from settings_core.models import SystemSetting

KEY = "print.receipt_layout"
TEXT_MAX = 80
WIDTHS = ("80", "58")
FONTS = ("small", "normal", "large")
SIZES = ("small", "normal", "large", "bold")
ALIGNS = ("start", "center", "end")

# id, Arabic label, English label, kind, shown by default, default alignment, may be hidden without a warning
RECEIPT_BLOCKS = (
    ("header_line", "سطر في أول البون", "Line at the top", "text", False, "center", True),
    ("logo", "اللوجو", "Logo", "image", True, "center", True),
    ("company_name", "اسم الشركة", "Company name", "text", True, "center", True),
    ("address", "العنوان", "Address", "text", True, "center", True),
    ("phone", "التليفون", "Phone", "text", True, "center", True),
    ("tax_number", "الرقم الضريبي", "Tax registration number", "text", True, "center", False),
    ("commercial_register", "السجل التجاري", "Commercial register", "text", True, "center", False),
    ("doc_info", "عنوان الفاتورة ورقمها وتاريخها", "Invoice title, number and date", "text", True, "center", True),
    ("order_info", "نوع الأوردر ورقمه", "Order type and number", "text", False, "center", True),
    ("customer", "العميل", "Customer", "text", True, "start", True),
    ("customer_phone", "تليفون العميل", "Customer phone", "text", True, "start", True),
    ("items", "الأصناف", "Item lines", "table", True, "start", True),
    ("totals", "الإجماليات", "Totals", "table", True, "start", True),
    ("amount_words", "المبلغ بالحروف", "Amount in words", "text", True, "start", True),
    ("notes", "ملاحظات الفاتورة", "Invoice notes", "text", True, "start", True),
    ("ereceipt_qr", "كود الإيصال الإلكتروني", "E-receipt QR code", "qr", True, "center", False),
    ("footer_note", "ملاحظة أسفل البون", "Note at the bottom", "text", True, "center", True),
    ("cashier", "الكاشير ووقت الطباعة", "Cashier and print time", "text", True, "center", True),
    ("extra_line", "سطر حر في آخر البون", "Free line at the end", "text", False, "center", True),
)
#: The rows of the totals block the owner may hide. The grand total is never one of them.
TOTALS_ROWS = (
    ("subtotal", "الإجمالي قبل الخصم", "Subtotal"),
    ("discount", "الخصم", "Discount"),
    ("tax", "الضريبة", "Tax"),
    ("paid", "المدفوع", "Paid"),
    ("remaining", "المتبقي / المطلوب تحصيله", "Remaining / to collect"),
)
#: The blocks that are the receipt itself and are never hidden.
ALWAYS_SHOWN = ("items", "totals")

TICKET_BLOCKS = (
    ("header_line", "سطر في أول التذكرة", "Line at the top", "text", False, "center", True),
    ("logo", "اللوجو", "Logo", "image", False, "center", True),
    ("company_name", "اسم الشركة", "Company name", "text", False, "center", True),
    ("address", "العنوان", "Address", "text", False, "center", True),
    ("phone", "التليفون", "Phone", "text", False, "center", True),
    ("tax_number", "الرقم الضريبي", "Tax registration number", "text", False, "center", True),
    ("commercial_register", "السجل التجاري", "Commercial register", "text", False, "center", True),
    ("title", "عنوان التذكرة", "Ticket title", "text", True, "center", True),
    ("brand", "اسم البراند", "Brand name", "text", True, "center", True),
    ("station", "المحطة", "Station", "text", True, "center", True),
    ("where", "الترابيزة أو نوع الأوردر", "Table or order type", "text", True, "center", True),
    ("customer_phone", "تليفون العميل (على أوردر الدليفري)", "Customer phone (on a delivery order)", "text", True, "center", True),
    ("customer", "اسم العميل", "Customer name", "text", False, "start", True),
    ("order_number", "رقم الأوردر", "Order number", "text", True, "start", True),
    ("time", "وقت الإرسال", "Time sent", "text", True, "start", True),
    ("staff", "اللي بعت والجرسون وعدد الأفراد", "Sent by, waiter and guests", "text", True, "start", True),
    ("lines", "الأصناف", "Dishes", "table", True, "start", True),
    ("totals", "إجمالي أصناف التذكرة", "Total of the ticket's dishes", "text", False, "start", True),
    ("notes", "ملاحظات الأوردر", "Order notes", "text", True, "start", True),
    ("footer_note", "ملاحظة أسفل التذكرة", "Note at the bottom", "text", False, "center", True),
    ("extra_line", "سطر حر في آخر التذكرة", "Free line at the end", "text", False, "center", True),
)
#: What a receipt block becomes on the ticket when the ticket is made to look like the receipt. A receipt block with no ticket twin is left out.
RECEIPT_TO_TICKET = {
    "header_line": "header_line", "logo": "logo", "company_name": "company_name", "address": "address", "phone": "phone", "tax_number": "tax_number",
    "commercial_register": "commercial_register", "doc_info": "order_number", "customer": "customer", "customer_phone": "customer_phone", "items": "lines",
    "totals": "totals", "notes": "notes", "footer_note": "footer_note", "cashier": "staff", "extra_line": "extra_line",
}
TICKET_ALWAYS_SHOWN = ("lines",)

WORDS = {
    "ar": {
        "width": "عرض الورق لازم يكون 80 أو 58 مم.", "font": "حجم الخط لازم يكون صغير أو عادي أو كبير.", "size": "حجم البلوك لازم يكون صغير أو عادي أو كبير أو عريض.",
        "align": "محاذاة البلوك لازم تكون بداية أو منتصف أو نهاية.", "long": "السطر لازم يكون أقل من {max} حرف.", "newline": "السطر لازم يكون في سطر واحد.",
    },
    "en": {
        "width": "The paper width must be 80 or 58 mm.", "font": "The font size must be small, normal or large.", "size": "The block size must be small, normal, large or bold.",
        "align": "The block alignment must be start, center or end.", "long": "The line must be under {max} characters.", "newline": "The line must be a single line.",
    },
}

#: What the ticket and the receipt used to say, so the settings page can name a block by its id in either language.
LABELS = {
    "receipt": {row[0]: (row[1], row[2]) for row in RECEIPT_BLOCKS},
    "ticket": {row[0]: (row[1], row[2]) for row in TICKET_BLOCKS},
}


def _spec(which):
    return RECEIPT_BLOCKS if which == "receipt" else TICKET_BLOCKS


def _always(which):
    return ALWAYS_SHOWN if which == "receipt" else TICKET_ALWAYS_SHOWN


def default_blocks(which):
    return [{"id": row[0], "show": row[4], "align": row[5], "size": "normal"} for row in _spec(which)]


def defaults():
    return {
        "width": "80", "font": "normal", "ticket_width": "80", "ticket_font": "normal", "header_text": "", "extra_text": "",
        "receipt": default_blocks("receipt"), "ticket": default_blocks("ticket"), "ticket_prices": False, "rows": {key: True for key, *_ in TOTALS_ROWS},
    }


def _choice(value, allowed, default):
    return value if value in allowed else default


def _blocks(raw, which, strict=False, lang="ar"):
    """The blocks in the given order, one entry per known id: an unknown id is dropped, a missing one is appended at its default place."""

    spec = {row[0]: row for row in _spec(which)}
    by_id, order = {}, []
    for entry in raw if isinstance(raw, list) else []:
        if isinstance(entry, dict) and entry.get("id") in spec and entry["id"] not in by_id:
            by_id[entry["id"]] = entry
            order.append(entry["id"])
    order += [key for key in spec if key not in by_id]
    out = []
    for key in order:
        _, _, _, kind, show, align, _ = spec[key]
        entry = by_id.get(key, {})
        item = {"id": key, "show": bool(entry.get("show", show)), "align": entry.get("align", align), "size": entry.get("size", "normal")}
        if strict:
            if item["align"] not in ALIGNS:
                raise ValidationError(WORDS[lang]["align"])
            if item["size"] not in SIZES:
                raise ValidationError(WORDS[lang]["size"])
        item["align"] = _choice(item["align"], ALIGNS, align)
        item["size"] = _choice(item["size"], SIZES, "normal") if kind == "text" else "normal"
        if kind == "table":
            item["align"] = align
        if key in _always(which):
            item["show"] = True
        out.append(item)
    return out


def normalize(data):
    """A layout from whatever was stored: a value that is missing or not allowed falls back to the default, so a damaged row never breaks a print."""

    data = data if isinstance(data, dict) else {}
    base = defaults()
    layout = {
        "width": _choice(data.get("width"), WIDTHS, base["width"]), "font": _choice(data.get("font"), FONTS, base["font"]),
        "ticket_width": _choice(data.get("ticket_width"), WIDTHS, base["ticket_width"]), "ticket_font": _choice(data.get("ticket_font"), FONTS, base["ticket_font"]),
        "header_text": _line(data.get("header_text")), "extra_text": _line(data.get("extra_text")),
        "receipt": _blocks(data.get("receipt"), "receipt"), "ticket": _blocks(data.get("ticket"), "ticket"), "ticket_prices": data.get("ticket_prices") is True,
    }
    rows = data.get("rows") if isinstance(data.get("rows"), dict) else {}
    layout["rows"] = {key: bool(rows.get(key, True)) for key, *_ in TOTALS_ROWS}
    return layout


def _line(value):
    return " ".join(value.split())[:TEXT_MAX] if isinstance(value, str) else ""


def load():
    """The shop's layout. Never raises."""

    raw = SystemSetting.objects.filter(key=KEY, active=True).values_list("value", flat=True).first() or ""
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return normalize(data)


def receipt_is_default(layout):
    base = defaults()
    return layout["receipt"] == base["receipt"] and layout["rows"] == base["rows"] and not layout["header_text"] and not layout["extra_text"]


def ticket_is_default(layout):
    return layout["ticket"] == default_blocks("ticket") and not layout["ticket_prices"]


def _text(post, name, lang):
    value = post.get(name, "")
    if "\n" in value or "\r" in value:
        raise ValidationError(WORDS[lang]["newline"])
    value = value.strip()
    if len(value) > TEXT_MAX:
        raise ValidationError(WORDS[lang]["long"].format(max=TEXT_MAX))
    return value


def _posted_blocks(post, prefix, which, lang):
    order = post.getlist(f"{prefix}_order") if hasattr(post, "getlist") else list(post.get(f"{prefix}_order", []))
    raw = []
    spec = {row[0]: row for row in _spec(which)}
    for key in order:
        if key in spec:
            raw.append({"id": key, "show": post.get(f"{prefix}_show_{key}") in ("1", "on", "true", True),
                        "align": post.get(f"{prefix}_align_{key}") or spec[key][5], "size": post.get(f"{prefix}_size_{key}") or "normal"})
    return _blocks(raw, which, strict=True, lang=lang)


def move(layout, token):
    """Apply a ``rb:items:up`` / ``tb:lines:down`` button (the same move the page's own buttons make without a script)."""

    try:
        prefix, key, direction = token.split(":")
    except ValueError:
        return layout
    name = {"rb": "receipt", "tb": "ticket"}.get(prefix)
    if name is None:
        return layout
    blocks = layout[name]
    at = next((i for i, block in enumerate(blocks) if block["id"] == key), None)
    if at is None:
        return layout
    to = at - 1 if direction == "up" else at + 1
    if 0 <= to < len(blocks):
        blocks[at], blocks[to] = blocks[to], blocks[at]
    return layout


def clean_post(post, lang="ar"):
    """The layout a posted designer form asks for. A value that is not allowed raises a ValidationError and nothing is saved."""

    words = WORDS[lang]
    width, ticket_width = post.get("width", "80"), post.get("ticket_width", "80")
    font, ticket_font = post.get("font", "normal"), post.get("ticket_font", "normal")
    if width not in WIDTHS or ticket_width not in WIDTHS:
        raise ValidationError(words["width"])
    if font not in FONTS or ticket_font not in FONTS:
        raise ValidationError(words["font"])
    layout = {
        "width": width, "font": font, "ticket_width": ticket_width, "ticket_font": ticket_font,
        "header_text": _text(post, "header_text", lang), "extra_text": _text(post, "extra_text", lang),
        "receipt": _posted_blocks(post, "rb", "receipt", lang), "ticket": _posted_blocks(post, "tb", "ticket", lang),
        "ticket_prices": post.get("ticket_prices") in ("1", "on", "true"),
        "rows": {key: post.get(f"rb_rows_{key}") in ("1", "on", "true") for key, *_ in TOTALS_ROWS},
    }
    if post.get("move"):
        move(layout, post.get("move"))
    return layout


def ticket_like_receipt(layout):
    """The ticket made to look like the receipt: the receipt's blocks in the receipt's order with its visibility, alignment and size, its paper
    width and font, and the dishes' prices. A ticket block the receipt has no twin for (the title, the brand, the station, the table or order type,
    the time) keeps what it had and sits after the block it followed. The dish lines stay shown. Returns the layout."""

    spec = {row[0]: row for row in TICKET_BLOCKS}
    ids = [row[0] for row in TICKET_BLOCKS]
    mapped = []
    for block in layout["receipt"]:
        twin = RECEIPT_TO_TICKET.get(block["id"])
        if twin is not None:
            kind = spec[twin][3]
            mapped.append({"id": twin, "show": block["show"], "align": block["align"],
                           "size": block["size"] if kind == "text" else "normal"})
    have = {block["id"] for block in mapped}
    old = {block["id"]: block for block in layout["ticket"]}
    result = list(mapped)
    for key in ids:
        if key in have:
            continue
        before = ids[:ids.index(key)]
        at = max((i for i, block in enumerate(result) if block["id"] in before), default=-1) + 1
        result.insert(at, dict(old[key]))
        have.add(key)
    for block in result:
        if block["id"] in TICKET_ALWAYS_SHOWN:
            block["show"] = True
    layout["ticket"] = result
    layout["ticket_width"], layout["ticket_font"], layout["ticket_prices"] = layout["width"], layout["font"], True
    return layout


def ticket_original(layout):
    layout["ticket"], layout["ticket_width"], layout["ticket_font"], layout["ticket_prices"] = default_blocks("ticket"), "80", "normal", False
    return layout


def hidden_legal(layout):
    """The blocks the tax authority may ask for that the owner has hidden: tax number and commercial register always, the e-receipt
    QR when the e-receipt is switched on. The page warns about them; it never refuses."""

    from ereceipt.services import enabled

    hidden = []
    shown = {block["id"]: block["show"] for block in layout["receipt"]}
    for key in ("tax_number", "commercial_register"):
        if not shown[key]:
            hidden.append(key)
    if not shown["ereceipt_qr"] and enabled():
        hidden.append("ereceipt_qr")
    return hidden


def _audit(user, action, before, after):
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="settings", action=action, object_type="SystemSetting",
                            object_id="receipt_layout", before_data=before, after_data=after)


@transaction.atomic
def save(layout, user):
    """Store the layout and record who changed what. An unchanged layout writes nothing. Returns True when it changed."""

    before = load()
    if layout == before:
        return False
    SystemSetting.objects.update_or_create(key=KEY, defaults={"value": json.dumps(layout, ensure_ascii=False), "data_type": SystemSetting.DataType.JSON,
                                                              "active": True, "description": "How the receipt and the kitchen ticket look"})
    after = dict(layout, legal_hidden=hidden_legal(layout))
    _audit(user, "update_receipt_layout", before, after)
    return True


@transaction.atomic
def reset(user):
    """«رجّع الشكل الأصلي»: back to today's receipt and ticket."""

    before = load()
    if before == defaults():
        return False
    SystemSetting.objects.filter(key=KEY).update(value="")
    _audit(user, "reset_receipt_layout", before, defaults())
    return True


def css_classes(block):
    """The classes a block carries for its alignment and size."""

    return f"rb rb-al-{block['align']}" + (f" rb-sz-{block['size']}" if block["size"] != "normal" else "")


def for_template(blocks):
    return [dict(block, css=css_classes(block)) for block in blocks]


UI = {
    "ar": {
        "title": "شكل البون", "intro": "اختار عرض الورق وحجم الخط، وإيه اللي يظهر على بون المبيعات وتذكرة المطبخ وبأي ترتيب. ده بيغيّر الشكل بس، ومبالغ الفاتورة زي ما هي.",
        "paper": "عرض الورق", "w80": "80 مم (الأصلي)", "w58": "58 مم", "font": "حجم الخط", "small": "صغير", "normal": "عادي", "large": "كبير", "bold": "عريض",
        "receipt": "بون المبيعات", "ticket": "تذكرة المطبخ", "show": "إظهار", "align": "المحاذاة", "size": "الحجم", "up": "فوق", "down": "تحت",
        "start": "بداية", "center": "منتصف", "end": "نهاية", "always": "ظاهر دايمًا", "rows": "صفوف الإجماليات (إجمالي الفاتورة بيفضل ظاهر دايمًا)",
        "header_text": "سطر في أول البون", "extra_text": "سطر حر في آخر البون", "text_hint": "لحد 80 حرف، سطر واحد.",
        "warn": "الفاتورة الإلكترونية/الضرايب ممكن تطلب البيان ده على البون. إخفاؤه على مسؤوليتك.",
        "save": "حفظ شكل البون", "reset": "رجّع الشكل الأصلي", "preview": "معاينة", "preview_note": "المعاينة بتتحدّث لما تغيّر أي اختيار، من غير ما تحفظ.",
        "saved": "تم حفظ شكل البون.", "unchanged": "مفيش تغيير في شكل البون.", "reset_done": "رجع الشكل الأصلي للبون والتذكرة.", "reset_none": "الشكل أصلي بالفعل.",
        "legal_warning_saved": "اتحفظ، بس خد بالك: {names} مخفي. الفاتورة الإلكترونية/الضرايب ممكن تطلبه على البون.",
        "sample_note": "بون تجريبي: مفيش فاتورة مبيعات لسه، فالأصناف والأرقام هنا للمعاينة بس.", "sample_item": "صنف تجريبي",
        "real_note": "المعاينة على آخر فاتورة مبيعات.", "ticket_sample": "تذكرة تجريبية", "dish": "طبق تجريبي", "preview_receipt": "معاينة البون", "preview_ticket": "معاينة التذكرة",
        "ticket_prices": "أسعار الأصناف وإجمالي كل صنف على التذكرة", "ticket_total": "إجمالي الأصناف", "ticket_copy": "خلّي تذكرة المطبخ زي البون", "ticket_reset": "رجّع تذكرة المطبخ للشكل الأصلي",
        "sample_void": "ملغي (تجريبي)", "sample_customer": "عميل تجريبي", "ticket_copied": "تذكرة المطبخ بقت زي البون. تقدر تعدّل عليها.", "ticket_reset_done": "رجعت تذكرة المطبخ للشكل الأصلي.", "ticket_reset_none": "تذكرة المطبخ على شكلها الأصلي بالفعل.",
    },
    "en": {
        "title": "Receipt layout", "intro": "Choose the paper width and font size, and what shows on the sales receipt and the kitchen ticket, in what order. This changes the look only; the invoice amounts stay as they are.",
        "paper": "Paper width", "w80": "80 mm (original)", "w58": "58 mm", "font": "Font size", "small": "Small", "normal": "Normal", "large": "Large", "bold": "Bold",
        "receipt": "Sales receipt", "ticket": "Kitchen ticket", "show": "Show", "align": "Alignment", "size": "Size", "up": "Up", "down": "Down",
        "start": "Start", "center": "Center", "end": "End", "always": "Always shown", "rows": "Totals rows (the invoice total is always shown)",
        "header_text": "Line at the top", "extra_text": "Free line at the end", "text_hint": "Up to 80 characters, one line.",
        "warn": "The e-invoice / tax authority may ask for this on the receipt. Hiding it is your responsibility.",
        "save": "Save receipt layout", "reset": "Restore the original layout", "preview": "Preview", "preview_note": "The preview updates as you change any choice, without saving.",
        "saved": "Receipt layout saved.", "unchanged": "No change to the receipt layout.", "reset_done": "The receipt and ticket are back to the original layout.", "reset_none": "The layout is already the original.",
        "legal_warning_saved": "Saved, but note: {names} is hidden. The e-invoice / tax authority may ask for it on the receipt.",
        "sample_note": "Sample receipt: there is no sales invoice yet, so the items and numbers here are for the preview only.", "sample_item": "Sample item",
        "real_note": "The preview uses your latest sales invoice.", "ticket_sample": "Sample ticket", "dish": "Sample dish", "preview_receipt": "Receipt preview", "preview_ticket": "Ticket preview",
        "ticket_prices": "Dish prices and each dish's total on the ticket", "ticket_total": "Dishes total", "ticket_copy": "Make the kitchen ticket look like the receipt", "ticket_reset": "Restore the kitchen ticket's original layout",
        "sample_void": "Voided (sample)", "sample_customer": "Sample customer", "ticket_copied": "The kitchen ticket now looks like the receipt. You can adjust it.", "ticket_reset_done": "The kitchen ticket is back to its original layout.", "ticket_reset_none": "The kitchen ticket already has its original layout.",
    },
}


def describe(layout, which, lang):
    """The designer's rows for one list of blocks: label, state and what each block can be given, in the order they print."""

    spec = {row[0]: row for row in _spec(which)}
    always = _always(which)
    legal = {"tax_number", "commercial_register", "ereceipt_qr"} if which == "receipt" else set()
    rows = []
    for index, block in enumerate(layout[which]):
        _, label_ar, label_en, kind, *_ = spec[block["id"]]
        rows.append({**block, "label": label_en if lang == "en" else label_ar, "locked": block["id"] in always, "legal": block["id"] in legal,
                     "can_align": kind != "table", "can_size": kind == "text", "first": index == 0, "last": index == len(layout[which]) - 1})
    return rows


def totals_rows(layout, lang):
    return [{"key": key, "label": label_en if lang == "en" else label_ar, "on": layout["rows"][key]} for key, label_ar, label_en in TOTALS_ROWS]


def label_of(which, key, lang):
    ar, en = LABELS[which][key]
    return en if lang == "en" else ar
