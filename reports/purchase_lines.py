"""«تقرير بنود المشتريات»: posted purchases line by line, by item, category and project.

Read-only: it writes nothing, and no other report, project cost or journal entry reads it.

* **Rows:** one per line of a posted purchase invoice the entity being worked in may see. Drafts and cancelled invoices
  are not purchases yet, or any more.
* **Value:** before tax and after the invoice's own discount. The discount and tax are shared over ALL the invoice's lines,
  on the allocation its returns use (``purchases.services._purchase_source_allocations``), and only then is the list
  filtered, so a line reads the same amount whichever filter shows it. ``projects.materials_report`` values a project's
  direct purchases on the same basis.
* **Returns:** posted returns come off the line they returned, whatever their own date: a period is the period of the
  purchase, and its net is what was kept of it.
* **Project:** the project the *invoice* is linked to (``projects.names``). This is what was bought for it, NOT its cost:
  materials sent straight to a site are charged at average cost, and materials bought into a store and issued later are not
  tied to a purchase invoice at all. The project's cost stays in ``projects.services.summary``.
"""

from decimal import Decimal

from django.db.models import Prefetch, Q

from config.money import allocate_proportionally, money_round
from projects.names import PURCHASE_RELATED, projects_of
from purchases.models import PurchaseInvoice, PurchaseInvoiceStatus, PurchaseLine, PurchaseReturn, PurchaseReturnStatus
from purchases.services import _purchase_source_allocations

from .selectors import purchase_report

ZERO = Decimal("0")
STOCK, SERVICE, ASSET = "stock", "service", "asset"  # ASSET (HG-159): bought as a fixed asset, whatever its item is
KINDS = (STOCK, SERVICE, ASSET)
GROUPS = ("category", "item", "project")
NONE = "none"  # the filters' «بدون تصنيف» and «من غير مشروع»


def with_children(category):
    """The ids of a category and everything under it: choosing a parent shows its children's items too."""

    from master_data.models import Category

    children = {}
    for pk, parent in Category.objects.values_list("pk", "parent_id"):
        children.setdefault(parent, []).append(pk)
    found, waiting = set(), [category.pk]
    while waiting:
        pk = waiting.pop()
        if pk not in found:
            found.add(pk)
            waiting.extend(children.get(pk, []))
    return found


def _tax(row):
    tax = getattr(row, "tax", None)  # a line without a tax row has none
    return Decimal(tax.tax_amount) if tax is not None else ZERO


def _line_values(invoice, lines):
    """{line pk: (value, returned quantity, returned value)}, before tax. ``lines`` must be every line of the invoice."""

    taxes = {line.pk: _tax(line) for line in lines}
    charged = _purchase_source_allocations(invoice, lines, taxes)
    # A tax typed on the invoice with no tax row per line (VAT off) is shared over the lines and taken off too.
    untracked = money_round(Decimal(invoice.tax_amount or 0) - sum(taxes.values(), ZERO))
    weights = [charged[line.pk] for line in lines]
    shared = allocate_proportionally(untracked, weights) if untracked > 0 and sum(weights, ZERO) > 0 else [ZERO] * len(lines)
    back = {}
    for document in invoice.posted_returns:
        for row in document.lines.all():
            quantity, amount = back.get(row.source_line_id, (ZERO, ZERO))
            back[row.source_line_id] = (quantity + row.quantity, amount + Decimal(row.amount) - _tax(row))
    values = {}
    for line, share in zip(lines, shared):
        quantity, amount = back.get(line.pk, (ZERO, ZERO))
        if share and quantity:  # rounded on the total returned, so a line returned in parts still ends at zero
            amount -= money_round(share * quantity / line.quantity)
        values[line.pk] = (money_round(charged[line.pk] - taxes[line.pk] - share), quantity, money_round(amount))
    return values


def _project_q(project):
    if project == NONE:
        return Q(project_purchase__isnull=True, project_delivery__isnull=True, subcontract_bill__isnull=True)
    return Q(project_purchase__project=project) | Q(project_delivery__project=project) | Q(subcontract_bill__subcontract__project=project)


def purchase_line_rows(date_from=None, date_to=None, *, supplier=None, category=None, item=None, project=None, kind=""):
    """The lines, newest invoice first. ``category`` and ``project`` are an object, None (all) or ``NONE`` (without one)."""

    invoices = purchase_report(date_from, date_to, PurchaseInvoiceStatus.POSTED)
    if supplier is not None:
        invoices = invoices.filter(supplier=supplier)
    if project is not None:
        invoices = invoices.filter(_project_q(project))
    if item is not None:  # only which invoices are read; the lines themselves are narrowed below, after the sharing
        invoices = invoices.filter(pk__in=PurchaseInvoice.objects.filter(lines__item=item).values("pk"))
    categories = with_children(category) if category not in (None, NONE) else None
    invoices = invoices.select_related(*PURCHASE_RELATED).prefetch_related(
        "lines__item__category", "lines__tax", "lines__asset_details",
        Prefetch("returns", queryset=PurchaseReturn.objects.filter(status=PurchaseReturnStatus.POSTED).prefetch_related("lines__tax"), to_attr="posted_returns"),
    )
    rows = []
    for invoice in invoices:
        lines = sorted(invoice.lines.all(), key=lambda line: line.line_number)
        if not lines:
            continue
        values = _line_values(invoice, lines)
        projects = projects_of(invoice)
        for line in lines:
            thing = line.item
            line_kind = ASSET if hasattr(line, "asset_details") else STOCK if thing.is_stock_tracked else SERVICE
            if item is not None and thing.pk != item.pk:
                continue
            if category == NONE and thing.category_id is not None:
                continue
            if categories is not None and thing.category_id not in categories:
                continue
            if kind and line_kind != kind:
                continue
            value, returned_quantity, returned_value = values[line.pk]
            rows.append({"invoice": invoice, "line": line, "item": thing, "category": thing.category, "kind": line_kind, "projects": projects,
                         "quantity": line.quantity, "value": value, "returned_quantity": returned_quantity, "returned_value": returned_value,
                         "net_quantity": line.quantity - returned_quantity, "net_value": money_round(value - returned_value)})
    return rows


def bought_items():
    """The items to pick from: those on a posted purchase of the entity being worked in. The items themselves are shared across the
    group (HG-034), but that one was *bought* is a fact of an invoice, so another entity's purchases never add a name here."""

    from master_data.models import Item

    invoices = purchase_report(status=PurchaseInvoiceStatus.POSTED).order_by().values("pk")
    return Item.objects.filter(pk__in=PurchaseLine.objects.filter(invoice__in=invoices).values("item")).order_by("item_name", "item_code")


def totals(rows):
    return {key: money_round(sum((row[key] for row in rows), ZERO)) for key in ("value", "returned_value", "net_value")}


def grouped(rows, by):
    """The same rows added up by category, item or project, the largest net first. Quantities only by item: different items
    are not one quantity. An invoice linked to two projects is one group of both, so nothing is counted twice."""

    groups = {}
    for row in rows:
        if by == "item":
            key, target = row["item"].pk, row["item"]
        elif by == "project":
            key, target = tuple(sorted(project.pk for project in row["projects"])), row["projects"]
        else:
            key, target = row["item"].category_id, row["category"]
        group = groups.setdefault(key, {"target": target, "lines": 0, "net_quantity": ZERO, "value": ZERO, "returned_value": ZERO, "net_value": ZERO})
        group["lines"] += 1
        for name in ("net_quantity", "value", "returned_value", "net_value"):
            group[name] += row[name]
    return sorted(groups.values(), key=lambda group: -group["net_value"])
