"""R-WEIGHT-001: the weight sheet on a screen, and the weight as a reader sees it (``1.250 كجم`` / ``0.526 kg``)."""

import json
from decimal import Decimal, InvalidOperation

from django import template

from barcode.weighing import SHEET_WORDS, is_weighed as _is_weighed

register = template.Library()


@register.inclusion_tag("partials/weight_sheet.html")
def weight_sheet(lang="ar"):
    words = SHEET_WORDS["en" if lang == "en" else "ar"]
    return {"lang": "en" if lang == "en" else "ar", "w": words, "words_json": json.dumps(words, ensure_ascii=False)}


@register.filter
def is_weighed(item):
    return _is_weighed(item)


@register.filter
def kilos(value, lang="ar"):
    """A weighed quantity with its three decimals and the unit: ``1.250 كجم`` on an Arabic screen, ``1.250 kg`` on an English one."""

    try:
        number = Decimal(str(value)).quantize(Decimal("0.001"))
    except (InvalidOperation, ValueError):
        return ""
    return f"{number:.3f} {SHEET_WORDS['en' if lang == 'en' else 'ar']['kg']}"
