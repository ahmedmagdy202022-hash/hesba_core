"""R-CALLER-001 (HG-143): ``{% call_cards %}`` puts the incoming-call cards (and their poller) on a restaurant screen, for whoever takes orders."""

from django import template
from django.urls import reverse

register = template.Library()


@register.inclusion_tag("restaurant/_call_cards.html", takes_context=True)
def call_cards(context):
    from restaurant.views_caller import CARD_WORDS

    lang = context.get("lang") or "ar"
    return {"show": bool(context.get("can_take")), "lang": lang, "dir": context.get("dir") or "rtl", "w": CARD_WORDS[lang if lang in CARD_WORDS else "ar"],
            "feed_url": f"{reverse('restaurant:call_feed')}?lang={lang}", "csrf_token": context.get("csrf_token")}
