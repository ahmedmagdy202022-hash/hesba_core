"""The contracting client (11 Dec 2026): «تقرير خامات المشروع». Every material that reached a project, item by item.

Read-only. It reads what the project already holds, and moves nothing:

* issues from a store to the site and returns from the site (``returns.posted_operations``, posted only, as the entity
  being worked in sees them), valued as the ledger values them (``returns.signed_value``);
* direct purchases for the project under the «خامات» heading (``ProjectPurchase``, posted invoices only), less the
  lines of their posted purchase returns.

The issued value is the same figure the project's materials cost reads (``returns.materials_cost``). A direct purchase
is valued on the cost card's basis (``costs.net_purchase``): the invoice before tax, after its own discount, shared over
its lines by their totals; a returned line at its amount less the tax it took back (Codex on #518: one basis for both,
so a fully returned discounted purchase nets to zero)."""

from collections import OrderedDict
from decimal import Decimal

from config.money import money_round

from . import returns
from .models import CostHeading

ISSUE, RETURN, PURCHASE, PURCHASE_RETURN = "issue", "return", "purchase", "purchase_return"
ZERO = Decimal("0")


def _in_window(day, date_from, date_to):
    return (date_from is None or day >= date_from) and (date_to is None or day <= date_to)


def _before_tax_shares(invoice, lines):
    """Each line's share of the invoice before tax, on the same allocation its returns use (Codex on #521): the invoice
    total shared by what each line charged including tax (``purchases.services._purchase_source_allocations``), less
    the line's recoverable tax. They add up to the invoice before tax, as ``costs.net_purchase`` reads it."""

    from purchases.services import _purchase_source_allocations
    from taxes.services import purchase_line_taxes

    if not lines:
        return []
    taxes = purchase_line_taxes(lines)
    allocations = _purchase_source_allocations(invoice, lines, taxes)
    return [money_round(allocations[line.pk] - taxes[line.pk]) for line in lines]


def _returned_before_tax(line):
    from taxes.models import PurchaseReturnLineTax

    tax = PurchaseReturnLineTax.objects.filter(return_line=line).values_list("tax_amount", flat=True).first() or ZERO
    return money_round(Decimal(line.amount) - Decimal(tax))


def movements(project, date_from=None, date_to=None, item=None):
    """Each movement of material into or out of the project, oldest first. Quantities and values are signed: what
    entered the project is positive, what left it (a return to stock, a purchase return) negative."""

    from .costs import _here

    rows = []
    for operation in returns.posted_operations(project):
        back = returns.is_return(operation)
        rows.append({"kind": RETURN if back else ISSUE, "date": operation.operation_date, "reference": operation.reference_number,
                     "item": operation.item, "place": str(operation.destination_location if back else operation.source_location),
                     "quantity": returns.signed_quantity(operation), "value": returns.signed_value(operation)})
    links = _here(project.purchases.filter(heading=CostHeading.MATERIALS, invoice__status="posted").select_related("invoice", "invoice__supplier"))
    for link in links:
        invoice = link.invoice
        lines = list(invoice.lines.select_related("item").order_by("line_number"))
        for line, value in zip(lines, _before_tax_shares(invoice, lines)):
            rows.append({"kind": PURCHASE, "date": invoice.invoice_date, "reference": invoice.invoice_number, "item": line.item,
                         "place": str(invoice.supplier), "quantity": line.quantity, "value": value})
        for back in invoice.returns.filter(status="posted").prefetch_related("lines__source_line__item"):
            for line in back.lines.all():
                rows.append({"kind": PURCHASE_RETURN, "date": back.return_date, "reference": back.return_number, "item": line.source_line.item,
                             "place": str(invoice.supplier), "quantity": -line.quantity, "value": -_returned_before_tax(line)})
    rows = [row for row in rows if _in_window(row["date"], date_from, date_to) and (item is None or row["item"].pk == item.pk)]
    rows.sort(key=lambda row: (row["date"], row["reference"]))
    return rows


def by_item(rows):
    """One line per item: issued, returned, bought directly (net of purchase returns), and the net that stayed."""

    items = OrderedDict()
    for row in sorted(rows, key=lambda row: row["item"].item_name):
        line = items.setdefault(row["item"].pk, {"item": row["item"], "issued_qty": ZERO, "issued_value": ZERO, "returned_qty": ZERO,
                                                 "returned_value": ZERO, "bought_qty": ZERO, "bought_value": ZERO})
        if row["kind"] == ISSUE:
            line["issued_qty"] += row["quantity"]
            line["issued_value"] += row["value"]
        elif row["kind"] == RETURN:
            line["returned_qty"] -= row["quantity"]
            line["returned_value"] -= row["value"]
        else:
            line["bought_qty"] += row["quantity"]
            line["bought_value"] += row["value"]
    result = []
    for line in items.values():
        line["net_qty"] = line["issued_qty"] - line["returned_qty"] + line["bought_qty"]
        line["net_value"] = money_round(line["issued_value"] - line["returned_value"] + line["bought_value"])
        result.append(line)
    return result


def totals(lines):
    keys = ("issued_value", "returned_value", "bought_value", "net_value")
    return {key: money_round(sum((line[key] for line in lines), ZERO)) for key in keys}
