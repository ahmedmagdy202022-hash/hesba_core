"""«اعرض الملغي» / «اخفي الملغي»: the same page with ``?cancelled=1`` added or taken away (config.cancelled)."""

from django import template
from django.utils.html import format_html

from config.cancelled import PARAM

register = template.Library()

WORDS = {"ar": ("اعرض الملغي", "اخفي الملغي"), "en": ("Show cancelled", "Hide cancelled")}


@register.simple_tag(takes_context=True)
def cancelled_toggle(context):
    request = context.get("request")
    if request is None:
        return ""
    lang = "en" if context.get("lang") == "en" else "ar"
    query = request.GET.copy()
    shown = query.get(PARAM) == "1"
    query.pop("page", None)
    if shown:
        query.pop(PARAM, None)
    else:
        query[PARAM] = "1"
    show, hide = WORDS[lang]
    return format_html('<a class="op-secondary hs-cancelled-toggle" href="?{}" data-cancelled-toggle{}>{}</a>', query.urlencode(),
                       " data-cancelled-shown" if shown else "", hide if shown else show)
