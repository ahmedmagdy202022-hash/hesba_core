"""R-WEIGHT-001 «البيع بالوزن»: selling by the kilo at the till and at the restaurant's quick counter.

Nothing here touches stock, cost, the cashbox or a ledger: it only works out the decimal quantity that the sale services already
accept (``Decimal(12,3)``). Three small parts:

* ``is_weighed``: an item is sold by weight when its ``unit`` says kilo, in any of the ways a shop writes it. No schema.
* the weight sheet's sums (``weight_for_amount``, ``total_for``): the amount a customer asks for becomes a weight, rounded to
  three decimals (half up); the price is never altered, and the real total (weight x price) is what is shown and sold.
* scale labels: a label-printing scale prints an EAN-13 ``2 PP PLU VALUE C``. ``parse_scale_barcode`` reads it, with the check digit,
  and ``pos.js`` carries the same rules (``static/hesba/js/weight_sheet.js``) so the till and the tests agree.

The shop's scale settings are one JSON value in ``SystemSetting`` (key ``pos.scale_barcode``), edited on the till settings page.
"""

import json
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from config.money import money_round
from settings_core.models import SystemSetting

from .symbology import ean13_check_digit


#: Item.unit values that mean "by the kilo", after ``normalize_unit`` (lower case, no spaces, no dots, no diacritics).
WEIGHED_UNITS = frozenset({"kg", "kilo", "kilogram", "كجم", "كيلو", "كيلوجرام", "كغ", "ك"})

MAX_WEIGHT = Decimal("999")  # restaurant.services.MAX_QUANTITY: the counter refuses more
WEIGHT_QUANT = Decimal("0.001")


def normalize_unit(unit):
    text = unicodedata.normalize("NFKD", str(unit or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))  # Arabic tashkeel and Latin accents
    text = text.replace("ـ", "")  # tatweel
    return re.sub(r"[\s.]+", "", text).casefold()


def is_weighed(item_or_unit):
    """True when an item (or a bare unit text) is sold by the kilo."""

    unit = item_or_unit if isinstance(item_or_unit, str) or item_or_unit is None else getattr(item_or_unit, "unit", "")
    return normalize_unit(unit) in WEIGHED_UNITS


def weight_for_amount(amount, unit_price):
    """The weight that ``amount`` of money buys at ``unit_price`` per kilo, to three decimals (half up). None when it cannot be worked out."""

    try:
        amount, unit_price = Decimal(str(amount)), Decimal(str(unit_price))
    except InvalidOperation:
        return None
    if not (amount.is_finite() and unit_price.is_finite()) or amount <= 0 or unit_price <= 0:
        return None
    return (amount / unit_price).quantize(WEIGHT_QUANT, rounding=ROUND_HALF_UP)


def total_for(weight, unit_price):
    """What the weight really costs: weight x price, to the piastre. The sheet shows this, never the amount that was asked for."""

    return money_round(Decimal(str(weight)) * Decimal(str(unit_price)))


# --- scale labels ----------------------------------------------------------------------------------------------------------------

SCALE_KEY = "pos.scale_barcode"
DEFAULT_SCALE = {"enabled": True, "prefixes": ["20", "21", "22", "23", "24", "25", "26", "27", "28", "29"], "plu_digits": 5, "value": "weight",
                 "value_digits": 5, "value_decimals": 3}
EAN13_LENGTH = 13


def _clean_prefixes(raw):
    parts = raw if isinstance(raw, (list, tuple)) else str(raw or "").replace("،", ",").replace(" ", ",").split(",")
    seen = []
    for part in parts:
        part = str(part).strip()
        if part and part not in seen:
            seen.append(part)
    return seen


def scale_problem(config):
    """None when the config is usable, else a short code: ``prefix``, ``plu``, ``value``, ``decimals`` or ``length`` (the parts must make 13)."""

    prefixes = config.get("prefixes") or []
    if not prefixes or any(not prefix.isascii() or not prefix.isdigit() or len(prefix) != len(prefixes[0]) or not 1 <= len(prefix) <= 4 for prefix in prefixes):
        return "prefix"
    if not 4 <= config.get("plu_digits", 0) <= 6:
        return "plu"
    if config.get("value") not in ("weight", "price"):
        return "value"
    if not 3 <= config.get("value_digits", 0) <= 7:
        return "value"
    if not 0 <= config.get("value_decimals", -1) <= min(4, config.get("value_digits", 0)):
        return "decimals"
    if len(prefixes[0]) + config["plu_digits"] + config["value_digits"] + 1 != EAN13_LENGTH:
        return "length"
    return None


def build_scale_config(enabled, prefixes, plu_digits, value, value_digits, value_decimals):
    """A config from the settings form's raw text. Returns (config, problem code or None)."""

    def number(raw):
        raw = str(raw).strip()
        return int(raw) if raw.isascii() and raw.isdigit() else -1

    config = {"enabled": bool(enabled), "prefixes": _clean_prefixes(prefixes), "plu_digits": number(plu_digits), "value": str(value),
              "value_digits": number(value_digits), "value_decimals": number(value_decimals)}
    return config, scale_problem(config)


def scale_config():
    """The shop's scale-label settings: what was saved, else the defaults. A saved value that cannot be used counts as not saved."""

    raw = SystemSetting.objects.filter(key=SCALE_KEY, active=True).values_list("value", flat=True).first()
    try:
        saved = json.loads(raw or "{}")
    except ValueError:
        saved = {}
    if not isinstance(saved, dict) or not saved:
        return dict(DEFAULT_SCALE, prefixes=list(DEFAULT_SCALE["prefixes"]))
    config = {"enabled": bool(saved.get("enabled", True)), "prefixes": _clean_prefixes(saved.get("prefixes", [])), "value": saved.get("value", "weight")}
    for key in ("plu_digits", "value_digits", "value_decimals"):
        config[key] = saved.get(key, -1) if isinstance(saved.get(key), int) and not isinstance(saved.get(key), bool) else -1
    return config if scale_problem(config) is None else dict(DEFAULT_SCALE, prefixes=list(DEFAULT_SCALE["prefixes"]), enabled=config["enabled"])


def save_scale_config(config):
    SystemSetting.objects.update_or_create(key=SCALE_KEY, defaults={
        "value": json.dumps(config), "data_type": SystemSetting.DataType.JSON, "active": True,
        "description": "R-WEIGHT-001: how the till reads a label printed by a scale (EAN-13: prefix, item number, weight or price, check digit)."})


def ean13_valid(code):
    return len(code) == EAN13_LENGTH and code.isascii() and code.isdigit() and ean13_check_digit(code[:12]) == code[12]


def parse_scale_barcode(code, config=None):
    """Read a scale label. Returns ``{"prefix", "plu", "key", "kind", "value"}`` or None when ``code`` is not one.

    ``key`` is prefix + PLU (the 7 characters an item's barcode may carry), ``kind`` is "weight" (``value`` in kilos) or "price"
    (``value`` in money). Not a label (so the caller looks the code up as an ordinary barcode): scale reading off, not 13 digits, a wrong
    check digit, a prefix that is not configured, or no weight or price in it.
    """

    config = scale_config() if config is None else config
    code = str(code or "").strip()
    if not config.get("enabled") or scale_problem(config) is not None or not ean13_valid(code):
        return None
    prefix_length, plu_digits, value_digits = len(config["prefixes"][0]), config["plu_digits"], config["value_digits"]
    prefix = code[:prefix_length]
    if prefix not in config["prefixes"]:
        return None
    plu = code[prefix_length:prefix_length + plu_digits]
    raw = code[prefix_length + plu_digits:prefix_length + plu_digits + value_digits]
    value = Decimal(int(raw)).scaleb(-config["value_decimals"])
    if value <= 0:
        return None
    return {"prefix": prefix, "plu": plu, "key": prefix + plu, "kind": config["value"], "value": value}


def find_scale_item(label, items=None):
    """The item a label names: the one whose barcode is its prefix + PLU, else the weighed one whose item_code is the PLU (as printed, or without
    its leading zeros). None when no active item has it. ``items`` limits the search (a queryset); the default is every active item."""

    from master_data.models import Item

    items = Item.objects.filter(active=True) if items is None else items
    item = items.filter(barcode=label["key"]).order_by("pk").first()
    if item is not None:
        return item
    codes = {label["plu"]}
    stripped = label["plu"].lstrip("0")
    if stripped:  # "00000" never stands for an item whose code is empty
        codes.add(stripped)
    # By code only for an item sold by weight: a piece item never gets a fraction from a stray 2x code.
    return next((item for item in items.filter(item_code__in=codes).order_by("pk") if is_weighed(item)), None)


def resolve_scale_label(code, unit_price_of=None, config=None, items=None):
    """From a scanned code to ``(item, quantity)``, or None when it is no label or names no item.

    An ordinary barcode comes first: a shop's own EAN-13 (``assign_missing_barcodes`` writes prefix 20) is also a valid scale-looking
    code, and it must stay the item it was printed for. A price label needs ``unit_price_of(item)``; without a price above zero it gives None.
    """

    from master_data.models import Item

    code = str(code or "").strip()
    scope = Item.objects.filter(active=True) if items is None else items
    if scope.filter(barcode=code).exists():
        return None
    label = parse_scale_barcode(code, config)
    if label is None:
        return None
    item = find_scale_item(label, scope)
    if item is None:
        return None
    if label["kind"] == "weight":
        quantity = label["value"].quantize(WEIGHT_QUANT, rounding=ROUND_HALF_UP)
    else:
        price = unit_price_of(item) if unit_price_of else item.default_sale_price
        quantity = weight_for_amount(label["value"], price)
    if quantity is None or quantity <= 0 or quantity > MAX_WEIGHT:
        return None
    return item, quantity


# --- the weight sheet's words (shared by the till and the counter) -------------------------------------------------------------------

SHEET_WORDS = {
    "ar": {
        "title": "وزن الصنف", "mode": "طريقة الإدخال", "by_weight": "الوزن بالكيلو", "by_amount": "بالمبلغ",
        "weight_field": "الوزن بالكيلو", "weight_hint": "مثلًا 1.250", "amount_field": "المبلغ اللي العميل عايزه", "amount_hint": "مثلًا 200",
        "price_per": "سعر الكيلو", "weight": "الوزن", "total": "الإجمالي الفعلي", "kg": "كجم",
        "note": "الوزن بيتقرّب لأقرب جرام، والإجمالي هو الوزن × السعر. سعر الكيلو مبيتغيّرش.",
        "add": "أضف للسلة", "close": "قفل",
        "err_number": "اكتب رقم أكبر من صفر.", "err_places": "الوزن لحد 3 أرقام بعد العلامة، والمبلغ لحد رقمين.",
        "err_big": "الوزن لازم يكون أقل من 1000 كجم.", "err_price": "الصنف ده مالوش سعر، فمينفعش البيع بالمبلغ.", "err_small": "المبلغ أقل من أقل وزن (جرام واحد).",
    },
    "en": {
        "title": "Weigh the item", "mode": "How to enter it", "by_weight": "Weight in kg", "by_amount": "By amount",
        "weight_field": "Weight in kg", "weight_hint": "e.g. 1.250", "amount_field": "The amount the customer wants", "amount_hint": "e.g. 200",
        "price_per": "Price per kg", "weight": "Weight", "total": "Real total", "kg": "kg",
        "note": "The weight is rounded to the nearest gram and the total is weight × price. The price per kg never changes.",
        "add": "Add to basket", "close": "Close",
        "err_number": "Type a number above zero.", "err_places": "The weight takes up to 3 decimals, the amount up to 2.",
        "err_big": "The weight must be under 1000 kg.", "err_price": "This item has no price, so it cannot be sold by amount.", "err_small": "The amount is under the smallest weight (one gram).",
    },
}
