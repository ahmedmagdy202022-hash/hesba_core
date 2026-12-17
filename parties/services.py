"""PARTY-001: one customer's or supplier's account, read straight from its ledger.

Read-only. The balance here is exactly the one the customer and supplier
reports show (opening balance + due increases - due decreases), because both
read the same ledger rows; a statement for a period starts from the balance
brought forward to its first day.
"""

from decimal import Decimal

from django.db.models import Max, Sum
from django.utils import timezone

from config.money import money_round
from entities import scope as entity_scope
from master_data.models import Customer, Supplier
from purchases.models import PurchaseInvoice, SupplierLedgerEntry, SupplierPayment
from sales.models import CustomerLedgerEntry, CustomerPayment, SalesInvoice


ZERO = Decimal("0.00")

KINDS = {
    "customer": {
        "model": Customer, "entry": CustomerLedgerEntry, "fk": "customer",
        "refs": (("sales_invoice", "invoice_number", "sales:detail"), ("customer_payment", "payment_number", None),
                 ("sales_return", "return_number", "sales:return_detail"), ("opening_balance_adjustment", "adjustment_number", None)),
    },
    "supplier": {
        "model": Supplier, "entry": SupplierLedgerEntry, "fk": "supplier",
        "refs": (("purchase_invoice", "invoice_number", "purchases:detail"), ("supplier_payment", "payment_number", None),
                 ("purchase_return", "return_number", "purchases:return_detail"), ("opening_balance_adjustment", "adjustment_number", None)),
    },
}


def _entries(kind, party):
    spec = KINDS[kind]
    # HG-034: inside an entity, only the rows its documents wrote.
    here = entity_scope.customer_entries_q() if kind == "customer" else entity_scope.supplier_entries_q()
    return spec["entry"].objects.filter(here, **{spec["fk"]: party})


def _opening(party):
    """Party opening balances belong to the main entity."""

    return party.opening_balance if entity_scope.includes_openings() else ZERO


def _totals(queryset):
    sums = queryset.aggregate(inc=Sum("due_increase"), dec=Sum("due_decrease"))
    return (sums["inc"] or ZERO), (sums["dec"] or ZERO)


def balance(kind, party, as_of=None):
    entries = _entries(kind, party)
    if as_of is not None:
        entries = entries.filter(entry_date__lte=as_of)
    inc, dec = _totals(entries)
    return money_round(_opening(party) + inc - dec)


def balances(kind, parties):
    """UX Wave 2: ``balance(kind, party)`` for many parties at once, as {party pk: balance}, from one aggregate query.

    Read-only, the same figure row for row: the entity's ledger rows only (HG-034), opening balance + due increases -
    due decreases. Used by the customer and supplier lists, a page at a time."""

    spec = KINDS[kind]
    parties = list(parties)
    here = entity_scope.customer_entries_q() if kind == "customer" else entity_scope.supplier_entries_q()
    rows = (spec["entry"].objects.filter(here, **{f"{spec['fk']}__in": [party.pk for party in parties]})
            .order_by().values(spec["fk"]).annotate(inc=Sum("due_increase"), dec=Sum("due_decrease")))
    sums = {row[spec["fk"]]: ((row["inc"] or ZERO), (row["dec"] or ZERO)) for row in rows}
    answer = {}
    for party in parties:
        inc, dec = sums.get(party.pk, (ZERO, ZERO))
        answer[party.pk] = money_round(_opening(party) + inc - dec)
    return answer


def _reference(entry, kind):
    for field, number_attr, url_name in KINDS[kind]["refs"]:
        document = getattr(entry, field, None)
        if document is not None:
            return {"number": getattr(document, number_attr, ""), "url_name": url_name, "pk": document.pk}
    return None


def statement(kind, party, date_from=None, date_to=None, hide_cancelled=False):
    """Brought-forward balance, dated rows with a running balance, and the closing balance.

    ``hide_cancelled`` (HG-145): the rows of a cancelled invoice or payment (the original and its reversal, same document,
    same date) are left out of the window. They net to zero, so the opening, the closing and every balance after a
    complete day are unchanged; only the window's increase and decrease totals drop by the same amount."""

    spec = KINDS[kind]
    entries = _entries(kind, party).select_related(*[field for field, *_ in spec["refs"]]).order_by("entry_date", "id")
    before = entries.filter(entry_date__lt=date_from) if date_from else entries.none()
    inc_before, dec_before = _totals(before)
    opening = money_round(_opening(party) + inc_before - dec_before)
    window = entries
    if hide_cancelled:
        from config.cancelled import without_cancelled_entries

        window = without_cancelled_entries(window, kind)
    if date_from:
        window = window.filter(entry_date__gte=date_from)
    if date_to:
        window = window.filter(entry_date__lte=date_to)
    running, rows, total_inc, total_dec = opening, [], ZERO, ZERO
    for entry in window:
        running = money_round(running + entry.due_increase - entry.due_decrease)
        total_inc += entry.due_increase
        total_dec += entry.due_decrease
        rows.append({"entry": entry, "reference": _reference(entry, kind), "increase": entry.due_increase, "decrease": entry.due_decrease, "balance": running})
    return {"opening": opening, "rows": rows, "increase": money_round(total_inc), "decrease": money_round(total_dec), "closing": running}


def card(kind, party, today=None):
    """What the card shows at a glance."""

    today = today or timezone.localdate()
    if kind == "customer":
        documents = entity_scope.scope(SalesInvoice.objects, entity_scope.SALES_INVOICE).filter(customer=party, status="posted")
        payments = entity_scope.scope(CustomerPayment.objects, entity_scope.CUSTOMER_PAYMENT).filter(customer=party, status="posted")
    else:
        documents = entity_scope.scope(PurchaseInvoice.objects, entity_scope.PURCHASE_INVOICE).filter(supplier=party, status="posted")
        payments = entity_scope.scope(SupplierPayment.objects, entity_scope.SUPPLIER_PAYMENT).filter(supplier=party, status="posted")
    year = documents.filter(invoice_date__year=today.year).aggregate(total=Sum("total_amount"))["total"] or ZERO
    return {
        "balance": balance(kind, party),
        "year_total": money_round(year),
        "invoice_count": documents.count(),
        "last_invoice": documents.order_by("-invoice_date", "-id").first(),
        "last_payment": payments.order_by("-payment_date", "-id").first(),
        "recent_invoices": list(documents.order_by("-invoice_date", "-id")[:8]),
        "recent_payments": list(payments.order_by("-payment_date", "-id")[:8]),
        "last_activity": _entries(kind, party).aggregate(last=Max("entry_date"))["last"],
    }
