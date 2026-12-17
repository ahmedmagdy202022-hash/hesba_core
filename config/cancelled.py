"""The contracting client, 11 Dec 2026: cancelled invoices and payments are hidden by default (HG-145).

A cancelled sales or purchase invoice, collection or supplier payment stays in the database as the record. It is
reversed **on its own date**, and the reversing cashbox, customer-ledger and supplier-ledger rows carry the same document
link as the rows they reverse. So hiding the document and both sets of rows leaves every balance exactly as it was: each
pair nets to zero on the same day. What is hidden is only what is shown in lists and statements. No figure is
recalculated, and nothing is deleted.

Returns, cashbox operations and expenses are reversed on a date the user chooses, so their pair can straddle a period.
They stay visible with their «ملغي» status.

«اعرض الملغي» (``?cancelled=1``) shows everything again on any of these screens.
"""

from django.db.models import Q

CANCELLED = "cancelled"
PARAM = "cancelled"

#: The document links that mark a cashbox movement or a ledger row as part of a cancelled document's pair.
MOVEMENT_LINKS = ("sales_invoice", "purchase_invoice", "customer_payment", "supplier_payment")
CUSTOMER_ENTRY_LINKS = ("sales_invoice", "customer_payment")
SUPPLIER_ENTRY_LINKS = ("purchase_invoice", "supplier_payment")


def shows_cancelled(request):
    return request.GET.get(PARAM) == "1"


def _cancelled_q(links, prefix=""):
    q = Q()
    for link in links:
        q |= Q(**{f"{prefix}{link}__status": CANCELLED})
    return q


def cancelled_movement_q(prefix=""):
    """The condition that marks a cashbox movement as one of a cancelled invoice's or payment's pair."""

    return _cancelled_q(MOVEMENT_LINKS, prefix)


def without_cancelled_movements(queryset, prefix=""):
    """Cashbox movements without the rows of a cancelled invoice or payment (the original and its reversal)."""

    return queryset.exclude(_cancelled_q(MOVEMENT_LINKS, prefix))


def without_cancelled_entries(queryset, kind):
    """Customer or supplier ledger rows without the rows of a cancelled invoice or payment."""

    return queryset.exclude(_cancelled_q(CUSTOMER_ENTRY_LINKS if kind == "customer" else SUPPLIER_ENTRY_LINKS))


def without_cancelled_documents(queryset, prefix=""):
    return queryset.exclude(**{f"{prefix}status": CANCELLED})
