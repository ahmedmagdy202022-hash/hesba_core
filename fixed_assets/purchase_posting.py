"""HG-159: what a purchase invoice does with its lines bought as fixed assets.

Rules, stated once:

* the details sit on the draft's line (``PurchaseAssetLine``) and need an approval by whoever the owner chose: the invoice's
  own writer, or a holder of the narrow permission (``from_purchase.may_approve``). The approval is a fingerprint of the line and the details (``seal``). Posting works it out
  again under the invoice's lock, so a changed cost, date, quantity, life or project needs a new approval, and no other
  caller of the posting service gets round it;
* posting makes one asset per unit, in the posting's own transaction. The invoice already pays the supplier, so no cashbox
  operation is made; the line makes no stock movement and does not enter the average cost;
* cancelling the invoice cancels its assets. Returning units to the supplier ends them on the return's date, for what the
  supplier gave back before tax, like any disposal: the depreciation already charged stays where it is;
* the company's lowest asset cost is read again at posting: a new limit binds every invoice not posted yet, and never one
  that was posted;
* nothing here ever changes a closed month.

The service errors are in English, as the purchase services' are; ``settings_core.ui_messages`` shows them in Arabic.
"""

import hashlib
import json
from collections import Counter
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from audit.models import AuditEventType, AuditLog
from config.money import allocate_proportionally, money_round

from . import from_purchase
from .models import AssetStatus, AssetUse, FixedAsset, PurchaseAssetLine
from .project_use import closed_month
from .services import charged_months, register_asset

ZERO = Decimal("0")
OFF = "Buying fixed assets on invoices is switched off for this company. Switch it on, or change the line's type."
NOT_APPROVED = "Line {number}: the asset details need approval before posting."
STALE = "Line {number}: the line or its asset details changed after they were approved. Review and approve them again."
MODE_CHANGED = "Line {number}: the owner changed who approves asset details. Approve them again."
LIMIT = "Line {number}: the unit cost is below the company's fixed-asset limit now ({limit}). Change the line's type, or ask the owner about the limit."
CLOSED = "The asset's depreciation would change a closed month ({month})."
SITE = "An invoice with a fixed asset cannot be delivered straight to a site. Make two invoices."
PROJECT = "An invoice with a fixed asset is not linked to a project as a whole: choose the project in the asset details."
TAX = "An invoice with a fixed asset cannot carry a tax typed by hand: whether it is part of the asset's cost needs the accountant's decision."
TRACKED = "Line {number}: a fixed asset has no batch or serial entry on the line. Write its number in the asset details."
PROJECT_SHUT = "Line {number}: the project chosen for the asset is no longer open. Choose another one and approve again."
OTHER_BILL = "This invoice belongs to another record (a subcontractor, equipment hire, maintenance or outside work), so its lines cannot be fixed assets."
NOT_DRAFT = "Asset details are changed on a draft invoice only."
MOVED = "The invoice changed while you were reviewing it. Check the figures again."
SOLD = "An asset bought on this invoice was sold or returned, so the invoice cannot be cancelled."
WHICH = "Line {number}: choose which units go back to the supplier, as many as the quantity."
UNIT_GONE = "Line {number}: one of the chosen units is no longer in use, so it cannot be returned."
RETURN_KEPT = "A return that took back a fixed asset cannot be reversed. Buy the asset again on a new invoice."
KEEP_FIELDS = "This draft has fixed-asset lines. Open the invoice page again and save from there."


# ---- the fingerprint ----

def _entity_id(location):
    from entities.services import main_entity

    return getattr(location, "entity_id", None) or main_entity().pk


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def line_seal(item_id, quantity, cost, invoice_date, location):
    return _hash([item_id, f"{Decimal(quantity).normalize():f}", str(money_round(cost)), str(invoice_date), getattr(location, "pk", None), _entity_id(location)])


def seal(line_part, details, basis):
    project = details["project"]
    return _hash([line_part, details["name"], details["category"], str(details["in_service_on"]), details["useful_months"], str(money_round(details["salvage_value"])),
                  list(details["tags"])] + ([project.pk, f"{Decimal(details['project_share']):.2f}", str(details["project_from"]), str(details["project_to"]), str(basis)] if project is not None else []))


def _details(row):
    return {name: getattr(row, name) for name in ("name", "category", "in_service_on", "useful_months", "salvage_value", "tags", "project", "project_share", "project_from", "project_to")}


def _state(invoice, row, costs):
    """(the line's cost, its part of the fingerprint, the whole fingerprint) as they are now."""

    line = row.line
    part = line_seal(line.item_id, line.quantity, costs[line.pk], invoice.invoice_date, invoice.receiving_location)
    return costs[line.pk], part, seal(part, _details(row), from_purchase.config()["basis"])


def _costs(invoice, lines=None):
    from purchases.services import _purchase_line_allocations

    return _purchase_line_allocations(invoice, lines if lines is not None else list(invoice.lines.order_by("line_number")))


def rows_of(invoice):
    return list(PurchaseAssetLine.objects.filter(line__invoice=invoice).select_related("line__item", "project", "approved_by").order_by("line__line_number"))


def asset_line_ids(invoice):
    """The lines that are fixed assets: stock and average cost skip them."""

    return set(PurchaseAssetLine.objects.filter(line__invoice=invoice).values_list("line_id", flat=True))


def is_approved(row, whole, mode):
    return bool(row.approved_seal) and row.approved_seal == whole and row.approved_mode == mode


# ---- the draft ----

def approvals(invoice_id):
    """Before a draft is taken out to be edited: its writer, and its approvals to carry over the ones whose line did not change at all."""

    from purchases.models import PurchaseInvoice

    rows = PurchaseAssetLine.objects.filter(line__invoice_id=invoice_id)
    return {"writer": PurchaseInvoice.objects.filter(pk=invoice_id).values_list("created_by", flat=True).first(), "lines": rows.count(), "seals": [(row.approved_seal, row.approved_by, row.approved_at, row.approved_mode) for row in rows.select_related("approved_by") if row.approved_seal]}


def keep_writer(invoice, before):
    """An edited draft is saved as a new row. While the feature is on it stays its writer's, whoever edited it (the audit log
    names the editor), so a colleague cannot become the approver by pressing save."""

    if before and before["writer"] != invoice.created_by_id and from_purchase.approver():  # none recorded stays none: the owner approves
        invoice.created_by_id = before["writer"]
        invoice.save(update_fields=["created_by"])


def check_fields(before, line_formset):
    """An edit that does not carry the asset fields must not quietly turn an asset into stock."""

    if not before["lines"]:
        return
    if not from_purchase.approver():
        raise ValidationError(OFF)
    if any(f"{form.prefix}-asset_treatment" not in form.data for form in line_formset.forms if form.cleaned_data.get("item") is not None):
        raise ValidationError(KEEP_FIELDS)


def _conflicts(invoice, rows):
    if hasattr(invoice, "project_delivery"):
        raise ValidationError(SITE)
    if hasattr(invoice, "subcontract_bill") or any(hasattr(invoice, name) for name in ("maintenance_purchase", "outside_job")):
        raise ValidationError(OTHER_BILL)
    if hasattr(invoice, "project_purchase"):
        raise ValidationError(PROJECT)
    from taxes.services import purchase_line_taxes

    if money_round(invoice.tax_amount or ZERO) != money_round(sum(purchase_line_taxes(list(invoice.lines.all())).values(), ZERO)):
        raise ValidationError(TAX)
    for row in rows:
        if hasattr(row.line, "batch") or row.line.serials.exists() or row.line.quality_checks.exists():
            raise ValidationError(TRACKED.format(number=row.line.line_number))


@transaction.atomic
def save_lines(invoice, line_data, user, *, before=None, lang="ar"):
    """Inside the draft's own transaction: keep the asset details of its lines, and the approvals that still hold."""

    chosen = [(line, data) for line, data in zip(invoice.lines.order_by("line_number"), line_data) if data.get("asset_treatment") == from_purchase.ASSET]
    if not chosen:
        return []
    mode = from_purchase.approver()
    if not mode:
        raise ValidationError(OFF)
    from projects.models import Project
    from projects.services import OPEN

    projects = list(Project.objects.filter(status__in=OPEN))
    seen = {}
    for line, data in chosen:
        typed = from_purchase.typed_plan(data.get("asset_plan"))
        if typed is None and mode == from_purchase.WRITER:
            raise ValidationError(from_purchase.WORDS[lang]["missing"])
        from_purchase._units(line.quantity, from_purchase.WORDS[lang])
        values = from_purchase.read_details(typed, line.quantity, projects=projects, lang=lang) if typed is not None else {"name": line.item.item_name[:255]}
        PurchaseAssetLine.objects.create(line=line, created_by=user, **values)
        seen[line.pk] = (typed or {}).get("seal")
    rows = rows_of(invoice)
    _conflicts(invoice, rows)
    costs, limit = _costs(invoice), from_purchase.config()["limit"]
    carried = Counter()
    for row in rows:
        cost, _, whole = _state(invoice, row, costs)
        if row.useful_months is None:
            continue
        from_purchase.check(_details(row), cost, row.line.quantity, invoice_date=invoice.invoice_date, limit=limit, lang=lang)
        old = [one for one in (before or {}).get("seals", []) if one[0] == whole and one[3] == mode]
        if carried[whole] < len(old):
            _, row.approved_by, row.approved_at, row.approved_mode = old[carried[whole]]
            carried[whole] += 1
            row.approved_seal = whole
            row.save(update_fields=["approved_seal", "approved_by", "approved_at", "approved_mode"])
        elif seen[row.line_id] == whole and from_purchase.may_approve(user, mode, invoice):  # the figures the user kept are the ones saved
            _approve(row, whole, cost, user, mode)
    return rows


def _approve(row, whole, cost, user, mode):
    row.approved_seal, row.approved_by, row.approved_at, row.approved_mode = whole, user, timezone.now(), mode
    row.save()
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="fixed_assets", action="approve_purchase_asset", object_type="PurchaseInvoice",
                            object_id=str(row.line.invoice_id), after_data={"line": row.line.line_number, "item_id": row.line.item_id, "quantity": str(row.line.quantity), "cost": str(cost), "mode": mode, "seal": whole,
                                                                            **{key: str(getattr(value, "pk", value) if value is not None else "") for key, value in _details(row).items()}})


@transaction.atomic
def approve_line(line_id, user, data, *, seen, lang="ar"):
    """Complete and approve one line's asset details on a draft. ``seen``: the line's part of the fingerprint the user looked at.
    It changes nothing else of the invoice: no quantity, price, payment or posting."""

    from entities import scope as entity_scope
    from projects.models import Project
    from projects.services import OPEN
    from purchases.models import PurchaseInvoice, PurchaseInvoiceStatus

    mode = from_purchase.approver()
    if not from_purchase.may_approve(user, mode):
        raise PermissionDenied("Approving a purchased asset's details is for whoever the owner chose.")
    invoice = (entity_scope.scope(PurchaseInvoice.objects, entity_scope.PURCHASE_INVOICE).select_for_update(of=("self",))
               .select_related("receiving_location").filter(lines__pk=line_id).first())
    if invoice is None or invoice.status != PurchaseInvoiceStatus.DRAFT:
        raise ValidationError(NOT_DRAFT)
    if not from_purchase.may_approve(user, mode, invoice):
        raise PermissionDenied("Only the writer of this invoice approves its asset details.")
    row = next((one for one in rows_of(invoice) if one.line_id == int(line_id)), None)
    if row is None:
        raise ValidationError(NOT_DRAFT)
    values = from_purchase.read_details(data, row.line.quantity, projects=list(Project.objects.filter(status__in=OPEN)), lang=lang)
    for name, value in values.items():
        setattr(row, name, value)
    cost, part, whole = _state(invoice, row, _costs(invoice))
    if seen != part:
        raise ValidationError(MOVED)
    _conflicts(invoice, [row])
    from_purchase.check(values, cost, row.line.quantity, invoice_date=invoice.invoice_date, limit=from_purchase.config()["limit"], lang=lang)
    _approve(row, whole, cost, user, mode)
    return row


# ---- posting, cancelling, returning (called by purchases.services inside its transactions) ----

def prepare(invoice, lines, costs):
    """Before anything is posted: every asset line is approved as it stands now. Returns the details by line, {} without any."""

    rows = rows_of(invoice)
    if not rows:
        return {}
    mode = from_purchase.approver()
    if not mode:
        raise ValidationError(OFF)
    _conflicts(invoice, rows)
    from projects.models import Project
    from projects.services import OPEN

    today, limit = timezone.localdate(), from_purchase.config()["limit"]
    # Locked, so a project being finished at this moment either ends the use made here or stops this posting.
    open_projects = {one.pk for one in Project.objects.select_for_update().filter(pk__in={row.project_id for row in rows if row.project_id}).order_by("pk") if one.status in OPEN}
    for row in rows:
        number = row.line.line_number
        if row.project_id and row.project_id not in open_projects:
            raise ValidationError(PROJECT_SHUT.format(number=number))
        if not row.approved_seal:
            raise ValidationError(NOT_APPROVED.format(number=number))
        if row.approved_mode != mode:
            raise ValidationError(MODE_CHANGED.format(number=number))
        cost, _, whole = _state(invoice, row, costs)
        if row.approved_seal != whole:
            raise ValidationError(STALE.format(number=number))
        units = from_purchase.check(_details(row), cost, row.line.quantity, invoice_date=invoice.invoice_date, lang="en")
        unit = units[0]
        if limit and min(units) < limit:
            raise ValidationError(LIMIT.format(number=number, limit=f"{limit:,.2f}"))
        planned = FixedAsset(in_service_on=row.in_service_on, cost=unit, salvage_value=row.salvage_value, useful_months=row.useful_months)
        _open_months({month for month, _ in charged_months(planned) if month <= today})
    return {row.line_id: row for row in rows}


def _open_months(months):
    month = closed_month(months)
    if month is not None:
        raise ValidationError(CLOSED.format(month=month.strftime("%Y-%m")))


def make_assets(invoice, rows, costs, user):
    basis = from_purchase.config()["basis"]
    for line_id, row in rows.items():
        for number, cost in enumerate(from_purchase.unit_costs(costs[line_id], row.line.quantity, "en"), start=1):
            asset = register_asset(name=row.name, category=row.category, in_service_on=row.in_service_on, cost=cost, salvage_value=row.salvage_value, useful_months=row.useful_months,
                                   user=user, lang="en", bought={"purchase_line": row.line, "purchase_unit": number, "entity_id": _entity_id(invoice.receiving_location),
                                                                 "tag": row.tags[number - 1] if number <= len(row.tags) else ""})
            if row.project is not None:
                AssetUse.objects.create(asset=asset, project=row.project, share=row.project_share, start=row.project_from, end=row.project_to, basis=basis, created_by=user)


def _audit(asset, user, action, before, reason=""):
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="fixed_assets", action=action, object_type="fixed_assets.FixedAsset", object_id=str(asset.pk),
                            before_data={"status": before}, after_data={"status": asset.status, "disposed_on": str(asset.disposed_on or ""), "proceeds": str(asset.disposal_proceeds)}, reason=reason[:255])


def cancel_assets(invoice, user, reason=""):
    """Before the invoice's own cancellation: its assets go with it. Returns its asset lines."""

    assets = list(FixedAsset.objects.select_for_update(of=("self",)).filter(purchase_line__invoice=invoice))
    if any(asset.status != AssetStatus.ACTIVE for asset in assets):
        raise ValidationError(SOLD)
    today = timezone.localdate()
    _open_months({month for asset in assets for month, _ in charged_months(asset) if month <= today})
    for asset in assets:
        asset.status = AssetStatus.CANCELLED
        asset.save(update_fields=["status"])
        _audit(asset, user, "cancel_asset", AssetStatus.ACTIVE, f"Purchase invoice {invoice.invoice_number} cancelled. {reason}".strip())
    return asset_line_ids(invoice)


def units_to_return(invoice, prepared, requested):
    """{line pk: the assets going back}. ``requested`` lines may name them (``asset_units``); a whole line needs no choice."""

    lines = asset_line_ids(invoice)
    named = {getattr(row.get("source_line"), "pk", row.get("source_line")): row.get("asset_units") for row in requested}
    chosen = {}
    for row in prepared:
        line = row["source_line"]
        if line.pk not in lines:
            continue
        active = {asset.pk: asset for asset in FixedAsset.objects.select_for_update(of=("self",)).filter(purchase_line=line, status=AssetStatus.ACTIVE).order_by("purchase_unit")}
        wanted = {from_purchase.row_id(pk) for pk in named.get(line.pk) or []} - {None} or (set(active) if row["quantity"] == len(active) else set())
        if not wanted or len(wanted) != row["quantity"]:
            raise ValidationError(WHICH.format(number=line.line_number))
        if not wanted <= set(active):
            raise ValidationError(UNIT_GONE.format(number=line.line_number))
        chosen[line.pk] = [active[pk] for pk in sorted(wanted)]
    return chosen


def return_units(return_line, assets, refund, user):
    """End the units on the return's date for ``refund`` (what the supplier gave back, before tax)."""

    day, today = return_line.purchase_return.return_date, timezone.localdate()
    for asset, part in zip(assets, allocate_proportionally(refund, [Decimal("1")] * len(assets))):
        before = {month for month, _ in charged_months(asset) if month <= today}
        asset.status, asset.disposed_on, asset.disposal_proceeds, asset.return_line = AssetStatus.DISPOSED, day, part, return_line
        _open_months(before - {month for month, _ in charged_months(asset)})
        asset.save(update_fields=["status", "disposed_on", "disposal_proceeds", "return_line"])
        _audit(asset, user, "return_asset_to_supplier", AssetStatus.ACTIVE, return_line.purchase_return.reason)


def refuse_reversal(purchase_return):
    if FixedAsset.objects.filter(return_line__purchase_return=purchase_return).exists():
        raise ValidationError(RETURN_KEPT)


# ---- what the general ledger reads ----

def ledger_figures():
    """({invoice: what it put in fixed assets}, {return: what the supplier gave back for assets}), read once per rebuild. A
    cancelled invoice is not in it: its own rows already net to nothing on its date."""

    bought, refunded = {}, {}
    for invoice, status, cost, back, proceeds in (FixedAsset.objects.filter(purchase_line__isnull=False).values_list(
            "purchase_line__invoice", "purchase_line__invoice__status", "cost", "return_line__purchase_return", "disposal_proceeds")):
        if status == "posted":
            bought[invoice] = bought.get(invoice, ZERO) + cost
        if back:
            refunded[back] = refunded.get(back, ZERO) + proceeds
    return bought, refunded
