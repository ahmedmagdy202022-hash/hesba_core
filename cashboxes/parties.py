"""Who a cash movement was with (the client's request, 11 Dec 2026): the customer, the supplier, the payee of an expense
or the other cashbox of a transfer. Read-only: it names what the movement already points at and changes nothing."""

#: Everything ``party_of`` reads, fetched with the movements in one query.
PARTY_RELATED = (
    "sales_invoice__customer",
    "customer_payment__customer",
    "sales_return__source_invoice__customer",
    "purchase_invoice__supplier",
    "supplier_payment__supplier",
    "purchase_return__source_invoice__supplier",
    "cashbox_operation__source_cashbox",
    "cashbox_operation__destination_cashbox",
    "cashbox_operation__expense__category",
    "cashbox_operation__shareholder_withdrawal__shareholder",  # HG-146
)


def with_parties(queryset):
    return queryset.select_related(*PARTY_RELATED)


def _name(record):
    return getattr(record, "name", "") or str(record)


def party_of(movement, lang="ar"):
    """The other side of ``movement`` in words, or "" when it has none (an opening balance, a correction)."""

    if movement.sales_invoice_id:
        return _name(movement.sales_invoice.customer)
    if movement.customer_payment_id:
        return _name(movement.customer_payment.customer)
    if movement.sales_return_id:
        return _name(movement.sales_return.source_invoice.customer)
    if movement.purchase_invoice_id:
        return _name(movement.purchase_invoice.supplier)
    if movement.supplier_payment_id:
        return _name(movement.supplier_payment.supplier)
    if movement.purchase_return_id:
        return _name(movement.purchase_return.source_invoice.supplier)
    operation = movement.cashbox_operation if movement.cashbox_operation_id else None
    if operation is None:
        return ""
    expense = getattr(operation, "expense", None)
    if expense is not None:
        return expense.payee or expense.category.label(lang)
    withdrawal = getattr(operation, "shareholder_withdrawal", None)
    if withdrawal is not None:  # HG-146
        return withdrawal.shareholder.name
    if operation.source_cashbox_id and operation.destination_cashbox_id:  # a transfer: the other box
        other = operation.destination_cashbox if operation.source_cashbox_id == movement.cashbox_id else operation.source_cashbox
        return ("Transfer: " if lang == "en" else "تحويل: ") + str(other)
    return ""


def reference_of(movement):
    """The document number behind a movement, or its own description."""

    for field, number in (("sales_invoice", "invoice_number"), ("purchase_invoice", "invoice_number"), ("customer_payment", "payment_number"),
                          ("supplier_payment", "payment_number"), ("sales_return", "return_number"), ("purchase_return", "return_number"),
                          ("cashbox_operation", "reference_number")):
        if getattr(movement, f"{field}_id"):
            return getattr(getattr(movement, field), number)
    return movement.description
