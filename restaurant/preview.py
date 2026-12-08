"""R-RECEIPT-001: the kitchen ticket as the receipt designer draws it, made in memory (nothing is created)."""

from datetime import timedelta
from types import SimpleNamespace

from django.shortcuts import render
from django.utils import timezone

from printing import receipt_layout
from printing.company import company_details


def ticket_preview(request, lang, layout):
    from .views import WORDS, _base, ticket_layout

    ui = receipt_layout.UI[lang]
    item = SimpleNamespace(item_code="SAMPLE", item_name=ui["dish"], unit="")
    line = SimpleNamespace(item=item, quantity=2, voided=False, bundle="", options="", note="", void_reason="")
    order = SimpleNamespace(pk=0, number="0001", kind="delivery", home_table=None, waiter=None, guests=1, phone="01000000000", notes="")
    card = {"ticket": SimpleNamespace(sequence=1, sent_by=None), "dishes": [{"line": line, "addons": [], "combo": ""}], "sent_at": timezone.localtime() - timedelta(minutes=1), "station": ""}
    kind_label = "Delivery" if lang == "en" else "دليفري"
    return render(request, "restaurant/ticket.html", _base(
        request, ticket=card["ticket"], order=order, cards=[card], kind_label=kind_label, company=company_details(), brand_name="",
        tk=ticket_layout(layout), preview=True,
    ))
