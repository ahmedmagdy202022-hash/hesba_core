"""R-RECEIPT-001: the kitchen ticket as the receipt designer draws it, made in memory (nothing is created)."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.shortcuts import render
from django.utils import timezone

from printing import receipt_layout
from printing.company import company_details


def ticket_preview(request, lang, layout):
    from .views import WORDS, _base, ticket_layout

    ui = receipt_layout.UI[lang]
    def dish(code, quantity, price, voided=False):
        item = SimpleNamespace(item_code=code, item_name=f"{ui['dish']} {code[-1]}", unit="")
        line = SimpleNamespace(item=item, quantity=quantity, unit_price=price, amount=price * quantity, voided=voided, bundle="", options="", note="",
                               void_reason=ui["sample_void"] if voided else "")
        return {"line": line, "addons": [], "combo": ""}

    dishes = [dish("S1", 2, Decimal("25.00")), dish("S2", 1, Decimal("40.00"), voided=True)]
    order = SimpleNamespace(pk=0, number="0001", kind="delivery", home_table=None, waiter=None, guests=1, phone="01000000000", notes="", customer=SimpleNamespace(name=ui["sample_customer"]))
    total = sum((row["line"].amount for row in dishes if not row["line"].voided), Decimal("0.00"))
    card = {"ticket": SimpleNamespace(sequence=1, sent_by=None), "dishes": dishes, "total": total, "sent_at": timezone.localtime() - timedelta(minutes=1), "station": ""}
    kind_label = "Delivery" if lang == "en" else "دليفري"
    return render(request, "restaurant/ticket.html", _base(
        request, ticket=card["ticket"], order=order, cards=[card], kind_label=kind_label, company=company_details(), brand_name="",
        tk=ticket_layout(layout, lang), preview=True,
    ))
