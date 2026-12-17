"""AN7 (G07, Ahmed approved): the till's tap-to-add buttons, chosen by the shop.

Bread, vegetables and fruit sold by weight carry no barcode, so the cashier
typed their name on every sale. The shop picks which items get a button; the
choice is one list of item ids in a system setting, no schema. Items the shop
has not picked still show after the picked ones: what sells without a barcode
first, then what sells most (sales.pos.quick_pick_ids).
"""

import json
from urllib.parse import quote

from django.contrib import messages
from django.shortcuts import redirect, render

from master_data.models import Item
from permissions.decorators import require_permission
from settings_core.models import SystemSetting


SETTING_KEY = "pos.quick_items"
MAX_PINNED = 24
SUGGESTIONS = 30


def pinned_ids():
    """The items the shop picked for a button, in the order it put them."""

    raw = SystemSetting.objects.filter(key=SETTING_KEY, active=True).values_list("value", flat=True).first()
    try:
        ids = json.loads(raw or "[]")
    except ValueError:
        return []
    return [int(item_id) for item_id in ids if isinstance(item_id, int) or str(item_id).isdigit()][:MAX_PINNED]


def save_pinned(ids):
    seen = []
    for item_id in ids:
        if item_id not in seen:
            seen.append(item_id)
    SystemSetting.objects.update_or_create(key=SETTING_KEY, defaults={
        "value": json.dumps(seen[:MAX_PINNED]), "data_type": SystemSetting.DataType.JSON, "active": True,
        "description": "AN7: the items with a tap-to-add button on the till, in order."})


CARD_KEY = "pos.card_cashbox"


def card_cashbox(cashboxes=None):
    """AN8 (Ahmed: "ضيف طرق دفع زي كاش او فيزا"): where a card payment at the till lands, a cashbox of its own
    (the card machine's account) so the drawer's cash and the shift count never include it. None until chosen."""

    from cashboxes.models import Cashbox

    raw = SystemSetting.objects.filter(key=CARD_KEY, active=True).values_list("value", flat=True).first()
    if not (raw or "").isdigit():
        return None
    return (cashboxes if cashboxes is not None else Cashbox.objects).filter(pk=int(raw), active=True).first()


def save_card_cashbox(cashbox):
    SystemSetting.objects.update_or_create(key=CARD_KEY, defaults={
        "value": str(cashbox.pk) if cashbox else "", "data_type": SystemSetting.DataType.INTEGER, "active": True,
        "description": "AN8: the cashbox a card payment at the till goes to."})


WORDS = {
    "ar": {"title": "أزرار الكاشير", "intro": "الأصناف اللي هيبقى ليها زرار في شاشة الكاشير، تضغط عليه يتضاف للسلة. مفيد للأصناف اللي من غير باركود (العيش، الخضار والفاكهة بالوزن). لو مختارتش حاجة، الشاشة بتعرض لوحدها الأكتر بيعًا من غير باركود.",
           "picked": "الأزرار اللي اخترتها", "none": "لسه مختارتش أزرار. الكاشير بيعرض الأكتر بيعًا لوحده.", "find": "دوّر على صنف تضيفه",
           "suggest": "أصناف من غير باركود", "results": "نتايج البحث", "add": "+ زرار", "remove": "شيل", "up": "لفوق", "full": "وصلت لأقصى عدد (24 زرار).",
           "no_barcode": "من غير باركود", "back": "رجوع للكاشير", "search": "دوّر", "nothing": "مفيش أصناف بالاسم ده.", "saved": "اتحفظت أزرار الكاشير.",
           "card": "الدفع بالفيزا", "card_intro": "الفلوس اللي بتتدفع بالفيزا بتروح الخزنة دي (حساب ماكينة الفيزا)، مش درج الكاشير، علشان عدّ الوردية يطلع مظبوط.",
           "card_none": "— الفيزا مقفولة —", "card_save": "احفظ", "card_saved": "اتحفظت خزنة الفيزا.", "card_same": "اختار خزنة غير خزنة الكاشير.", "title_full": "إعدادات الكاشير",
           "scale": "باركود الميزان", "scale_intro": "الميزان اللي بيطبع ملصق بالوزن أو بالسعر بيطبع باركود من 13 رقم: بادئة، رقم الصنف، الوزن أو السعر، ورقم تحقق. الكاشير بيقراه ويضيف الصنف بوزنه. أي كود مش مطابق للإعداد أو رقم التحقق فيه غلط بيتدور عليه كباركود عادي. الأصناف اللي وحدتها كيلو أو كجم بتفتح شاشة الوزن لما تضغط عليها.",
           "scale_on": "اقرا ملصقات الميزان", "scale_prefixes": "بادئات الملصق (مفصولة بفاصلة)", "scale_plu": "عدد خانات رقم الصنف (من 4 لـ 6)",
           "scale_value": "الملصق فيه", "scale_weight": "الوزن", "scale_price": "السعر", "scale_value_digits": "عدد خانات الوزن أو السعر",
           "scale_decimals": "عدد الأرقام بعد العلامة", "scale_layout": "المجموع لازم يبقى 13: بادئة + رقم الصنف + الوزن أو السعر + رقم التحقق (1).",
           "scale_item": "الصنف بيتلاقى بالباركود (البادئة + رقم الصنف) أو بكود الصنف نفسه.", "scale_save": "احفظ", "scale_saved": "اتحفظت إعدادات باركود الميزان.",
           "scale_err_prefix": "البادئات لازم تكون أرقام، كلها بنفس الطول (من رقم لـ 4 أرقام).", "scale_err_plu": "عدد خانات رقم الصنف من 4 لـ 6.",
           "scale_err_value": "اختار وزن أو سعر، وعدد خانات القيمة من 3 لـ 7.", "scale_err_decimals": "عدد الأرقام بعد العلامة مش مظبوط.",
           "scale_err_length": "البادئة + رقم الصنف + الوزن أو السعر + رقم التحقق لازم يبقوا 13 رقم بالظبط."},
    "en": {"title": "Till buttons", "intro": "Items that get a button on the till: tap it and it goes in the basket. Handy for items without a barcode (bread, vegetables and fruit by weight). With none picked, the till shows what sells most without a barcode by itself.",
           "picked": "Your buttons", "none": "No buttons picked yet. The till shows the best sellers by itself.", "find": "Find an item to add",
           "suggest": "Items without a barcode", "results": "Search results", "add": "+ button", "remove": "Remove", "up": "Up", "full": "That is the most buttons (24).",
           "no_barcode": "no barcode", "back": "Back to the till", "search": "Search", "nothing": "No items by that name.", "saved": "Till buttons saved.",
           "card": "Card payments", "card_intro": "Money paid by card goes to this cashbox (the card machine's account), not the till drawer, so the shift count stays right.",
           "card_none": "— No card payments —", "card_save": "Save", "card_saved": "Card cashbox saved.", "card_same": "Pick a cashbox other than the till's.", "title_full": "Till settings",
           "scale": "Scale labels", "scale_intro": "A scale that prints a weight or price label prints a 13-digit barcode: a prefix, the item number, the weight or price, and a check digit. The till reads it and adds the item with that weight. A code that does not match these settings, or whose check digit is wrong, is looked up as an ordinary barcode. Items whose unit is kilo or kg open the weight sheet when tapped.",
           "scale_on": "Read scale labels", "scale_prefixes": "Label prefixes (separated by commas)", "scale_plu": "Digits in the item number (4 to 6)",
           "scale_value": "The label carries", "scale_weight": "The weight", "scale_price": "The price", "scale_value_digits": "Digits in the weight or price",
           "scale_decimals": "Digits after the decimal point", "scale_layout": "Together they must make 13: prefix + item number + weight or price + check digit (1).",
           "scale_item": "The item is found by its barcode (prefix + item number) or by the item code itself.", "scale_save": "Save", "scale_saved": "Scale label settings saved.",
           "scale_err_prefix": "Prefixes must be digits, all the same length (1 to 4 digits).", "scale_err_plu": "The item number takes 4 to 6 digits.",
           "scale_err_value": "Choose weight or price, and 3 to 7 digits for the value.", "scale_err_decimals": "The digits after the decimal point are not valid.",
           "scale_err_length": "Prefix + item number + weight or price + check digit must be exactly 13 digits."},
}


def _scale_form():
    """The scale settings as the form shows them: what is saved (or the defaults)."""

    from barcode.weighing import scale_config

    config = scale_config()
    return {"enabled": config["enabled"], "prefixes": ", ".join(config["prefixes"]), "plu_digits": config["plu_digits"], "value": config["value"],
            "value_digits": config["value_digits"], "value_decimals": config["value_decimals"]}


def _fee_code():
    from deposits.services import FEE_ITEM_CODE

    return FEE_ITEM_CODE


@require_permission("master_data.manage_items")
def pos_buttons(request):
    lang = "en" if (request.POST.get("lang") or request.GET.get("lang")) == "en" else "ar"
    words = WORDS[lang]
    pinned = pinned_ids()
    from cashboxes.models import Cashbox
    from entities import scope as entity_scope

    cashboxes = entity_scope.cashboxes(Cashbox.objects).filter(active=True)
    if request.method == "POST" and request.POST.get("action") == "card":
        chosen = request.POST.get("card_cashbox", "")
        cashbox = cashboxes.filter(pk=chosen).first() if chosen.isdigit() else None
        if cashbox is not None and cashbox.is_default:  # the drawer's own cashbox would mix card money into the cash count
            messages.error(request, words["card_same"])
            return redirect(f"/sales/pos/buttons/?lang={lang}#card")
        save_card_cashbox(cashbox)
        messages.success(request, words["card_saved"])
        return redirect(f"/sales/pos/buttons/?lang={lang}")
    scale_form = None  # R-WEIGHT-001: the scale form as typed, shown again with its refusal
    if request.method == "POST" and request.POST.get("action") == "scale":
        from barcode.weighing import build_scale_config, save_scale_config

        typed = {"enabled": request.POST.get("scale_enabled") == "1", "prefixes": request.POST.get("scale_prefixes", ""), "plu_digits": request.POST.get("scale_plu", ""),
                 "value": request.POST.get("scale_value", ""), "value_digits": request.POST.get("scale_value_digits", ""), "value_decimals": request.POST.get("scale_decimals", "")}
        config, problem = build_scale_config(typed["enabled"], typed["prefixes"], typed["plu_digits"], typed["value"], typed["value_digits"], typed["value_decimals"])
        if problem is None:
            save_scale_config(config)
            messages.success(request, words["scale_saved"])
            return redirect(f"/sales/pos/buttons/?lang={lang}#scale")
        messages.error(request, words["scale_err_" + problem])
        scale_form = typed
    elif request.method == "POST":
        item_id = request.POST.get("item", "")
        action = request.POST.get("action", "")
        if item_id.isdigit():
            item_id = int(item_id)
            if action == "add" and item_id not in pinned and Item.objects.filter(pk=item_id, active=True).exclude(item_code=_fee_code()).exists():
                if len(pinned) >= MAX_PINNED:
                    messages.error(request, words["full"])
                else:
                    save_pinned(pinned + [item_id])
                    messages.success(request, words["saved"])
            elif action == "remove" and item_id in pinned:
                save_pinned([pk for pk in pinned if pk != item_id])
                messages.success(request, words["saved"])
            elif action == "up" and item_id in pinned and pinned.index(item_id) > 0:
                at = pinned.index(item_id)
                pinned[at - 1], pinned[at] = pinned[at], pinned[at - 1]
                save_pinned(pinned)
        query = request.POST.get("q", "")
        return redirect(f"/sales/pos/buttons/?lang={lang}" + (f"&q={quote(query)}" if query else ""))

    by_id = Item.objects.filter(pk__in=pinned, active=True).in_bulk()
    chosen = [by_id[pk] for pk in pinned if pk in by_id]
    query = request.GET.get("q", "").strip()[:80]
    others = Item.objects.filter(active=True).exclude(pk__in=pinned).exclude(item_code=_fee_code())  # the internal fee item is never a till button
    if query:
        from django.db.models import Q

        others = others.filter(Q(item_name__icontains=query) | Q(item_code__icontains=query) | Q(barcode=query))
    else:
        others = others.filter(barcode="")
    others = list(others.order_by("item_name")[:SUGGESTIONS])
    return render(request, "sales/pos_buttons.html", {
        "lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": words, "page_title": words["title"], "section": "sales",
        "chosen": chosen, "others": others, "query": query, "full": len(chosen) >= MAX_PINNED,
        "cashboxes": cashboxes, "card_cashbox": card_cashbox(cashboxes),
        "scale": scale_form or _scale_form(), "scale_failed": scale_form is not None,
    })
