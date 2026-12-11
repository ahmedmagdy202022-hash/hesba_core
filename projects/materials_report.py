"""The contracting client (11 Dec 2026): «تقرير خامات المشروع». Every material that reached a project, item by item.

Read-only. It reads what the project already holds, and moves nothing:

* issues from a store to the site and returns from the site (``returns.posted_operations``, posted only, as the entity
  being worked in sees them), valued as the ledger values them (``returns.signed_value``);
* direct purchases for the project under the «خامات» heading (``ProjectPurchase``, posted invoices only), at each line's
  own total, less the lines of their posted purchase returns.

The issued value is the same figure the project's materials cost reads (``returns.materials_cost``). A direct purchase
is shown at its line totals, before any invoice-level discount or tax; the project's cost reads the invoice net
(``costs.net_purchase``), so with an invoice discount or VAT the two differ by exactly that."""

from collections import OrderedDict
from decimal import Decimal

from config.money import money_round

from . import returns
from .models import CostHeading

ISSUE, RETURN, PURCHASE, PURCHASE_RETURN = "issue", "return", "purchase", "purchase_return"
ZERO = Decimal("0")


def _in_window(day, date_from, date_to):
    return (date_from is None or day >= date_from) and (date_to is None or day <= date_to)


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
        for line in invoice.lines.select_related("item").order_by("line_number"):
            rows.append({"kind": PURCHASE, "date": invoice.invoice_date, "reference": invoice.invoice_number, "item": line.item,
                         "place": str(invoice.supplier), "quantity": line.quantity, "value": money_round(line.line_total_amount)})
        for back in invoice.returns.filter(status="posted").prefetch_related("lines__source_line__item"):
            for line in back.lines.all():
                rows.append({"kind": PURCHASE_RETURN, "date": back.return_date, "reference": back.return_number, "item": line.source_line.item,
                             "place": str(invoice.supplier), "quantity": -line.quantity, "value": -money_round(line.amount)})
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
