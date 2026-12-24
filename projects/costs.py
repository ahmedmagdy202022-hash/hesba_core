"""CONTRACT-002 (HG-038): the cost side of a project.

* **Subcontract:** work given to a supplier, with its value and the retention
  we hold from each of their bills.
* **Subcontractor bill (مستخلص مقاول باطن):** an ordinary draft purchase
  invoice (``create_purchase_draft_with_tax``) of one service line for the
  gross work value, posted, paid, returned and cancelled from the purchases
  screens. Net payable = its total − retention. Retention is held once the bill
  is posted, until it is released back to the subcontractor.
* **Other service purchases** (equipment hire, a site service) are linked to
  the project with a cost heading. A purchase invoice with stock lines cannot
  be linked: those goods reach the site through "issue from stock", so they
  are never counted twice.
* **Budget:** a planned amount per cost heading, read against what the
  project actually cost: materials issued, linked expenses and linked service
  purchases (posted, before tax, after posted returns).
"""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError, Sum
from django.utils import timezone

from audit.models import AuditEventType, AuditLog
from config.money import money_round

from . import services
from .models import BudgetLine, CostHeading, Project, ProjectPurchase, Subcontract, SubcontractBill, SubcontractRelease

ZERO = Decimal("0")
HUNDRED = Decimal("100")
SUBCONTRACT_ITEM_CODE = "PRJ-SUB"

MESSAGES = {
    "ar": {
        "supplier": "اختار مقاول الباطن (من الموردين).", "scope": "اكتب الأعمال المسندة.", "value": "اكتب القيمة رقم صفر أو أكبر.", "rate": "النسبة لازم تكون من 0 لـ 100.",
        "amount": "المبلغ لازم أكبر من صفر.", "description": "اكتب وصف المستخلص.", "setup": "لازم يكون فيه مخزن استلام نشط.",
        "asset_lines": "الفاتورة دي فيها أصل ثابت: المشروع بيتحمّل إهلاكه بس. اختار المشروع من بيانات الأصل.",
        "stock_lines": "الفاتورة دي فيها أصناف مخزنية: اصرفها للمشروع من المخزن بدل ما تربطها.", "linked": "الفاتورة دي مربوطة بمشروع بالفعل.",
        "linked_elsewhere": "الفاتورة دي مربوطة بأمر صيانة أو بأمر إنتاج، وتكلفتها محسوبة هناك؛ مينفعش تتحسب على مشروع كمان.",
        "cancelled": "الفاتورة دي ملغية.", "not_draft": "المستخلص ده اترحّل؛ لو فيه غلط اعمل مرتجع أو إلغاء من شاشة المشتريات.",
        "withdraw_blocked": "الفاتورة دي مربوطة بحاجة تانية ومينفعش تتسحب.", "release_more": "المبلغ أكبر من ضمان الأعمال المحتجز ({held}).",
        "bill_link": "دي فاتورة مستخلص مقاول باطن؛ اسحبها من شاشة مقاولي الباطن.",
        "reversed": "الإفراج ده اتلغى بالفعل.", "date": "التاريخ مش صحيح.",
        "entity": "مستخلصات مقاول الباطن ده بتتعمل من كيان تاني؛ اشتغل من الكيان ده.",
        "rates_total": "مجموع نسبة ضمان الأعمال ونسبة استرداد الدفعة المقدمة لازم ميزيدش عن 100%.",
        "below_lines": "قيمة العقد لازم متقلش عن مجموع بنود مقاول الباطن ({total}).",
        "supplier_locked": "مقاول الباطن ده عليه مستخلصات؛ مينفعش يتغيّر لمورد تاني.",
        "lines_needed": "مقاول الباطن ده ليه بنود: اعمل المستخلص بالكميات من صفحته.",
        "equipment_link": "دي فاتورة إيجار معدات؛ اسحبها من تاب المعدات عشان ساعاتها ترجع.",
    },
    "en": {
        "supplier": "Choose the subcontractor (a supplier).", "scope": "Describe the work given.", "value": "Type the value as a number, 0 or more.", "rate": "The rate must be between 0 and 100.",
        "amount": "The amount must be above zero.", "description": "Describe the bill.", "setup": "An active receiving location is needed.",
        "asset_lines": "This invoice has a fixed asset: a project carries its depreciation only. Choose the project in the asset details.",
        "stock_lines": "This invoice has stock items: issue them to the project from stock instead of linking it.", "linked": "This invoice is already linked to a project.",
        "linked_elsewhere": "This invoice is the bill of a maintenance job or a production order and is counted there; it cannot count on a project as well.",
        "cancelled": "This invoice is cancelled.", "not_draft": "This bill is posted; correct it with a return or a cancellation on the purchases screen.",
        "withdraw_blocked": "This invoice is linked to something else and cannot be withdrawn.", "release_more": "The amount is more than the retention held ({held}).",
        "bill_link": "This is a subcontractor bill; withdraw it from the subcontractors screen.",
        "reversed": "This release is already reversed.", "date": "Invalid date.",
        "entity": "This subcontractor's bills are made from another entity; work in that entity.",
        "rates_total": "Retention and advance recovery together cannot exceed 100%.",
        "below_lines": "The value cannot be below the total of the subcontract's lines ({total}).",
        "supplier_locked": "This subcontract has bills; its subcontractor cannot change.",
        "lines_needed": "This subcontract has lines: bill it by quantities from its page.",
        "equipment_link": "This is an equipment hire bill; withdraw it from the equipment tab so its hours come back.",
    },
}


def _audit(project, user, action, after, event=AuditEventType.UPDATE):
    AuditLog.objects.create(event_type=event, actor=user, module="projects", action=action, object_type="projects.Project",
                            object_id=str(project.pk), after_data=after)


def _decimal(value):
    try:
        number = Decimal(str(value if value not in (None, "") else "0").strip().replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None
    return number if number.is_finite() else None


def _money(value, words, key="amount", allow_zero=False):
    number = _decimal(value)
    if number is None or number < 0 or (number == 0 and not allow_zero):
        raise ValidationError(words[key])
    return money_round(number)


def _rate(value, words):
    number = _decimal(value)
    if number is None or number < 0 or number > HUNDRED:
        raise ValidationError(words["rate"])
    return number.quantize(Decimal("0.01"))


def subcontract_item():
    """The service line a subcontractor bill uses."""

    return services.service_item(SUBCONTRACT_ITEM_CODE, "أعمال مقاول باطن")


# ---- subcontracts ----

@transaction.atomic
def save_subcontract(project, user, data, subcontract=None, lang="ar"):
    words = MESSAGES[lang]
    project = services._open(project, services.MESSAGES[lang])
    if data.get("supplier") is None:
        raise ValidationError(words["supplier"])
    scope = (data.get("scope") or "").strip()[:255]
    if not scope:
        raise ValidationError(words["scope"])
    values = {"supplier": data["supplier"], "scope": scope, "value": _money(data.get("value"), words, "value", allow_zero=True),
              "retention_rate": _rate(data.get("retention_rate"), words)}
    if subcontract is not None:
        subcontract = Subcontract.objects.select_for_update().get(pk=subcontract.pk, project=project)
        _reach(subcontract, words)  # Codex #435: another entity's subcontract keeps its value and rates
        if subcontract.supplier_id != values["supplier"].pk and subcontract.bills.exists():
            raise ValidationError(words["supplier_locked"])  # its bills and payments are on that supplier's account
    # C11 (HG-128): the advance recovery rate is optional on the form; left out, it stays as it was (0 for a new subcontract).
    if data.get("advance_recovery_rate") not in (None, ""):
        values["advance_recovery_rate"] = _rate(data.get("advance_recovery_rate"), words)
    recovery = values.get("advance_recovery_rate", subcontract.advance_recovery_rate if subcontract else ZERO)
    if values["retention_rate"] + Decimal(recovery) > HUNDRED:
        raise ValidationError(words["rates_total"])  # the deductions can never be more than the bill
    if subcontract is not None:
        from .subcontracting import lines_total

        total = lines_total(subcontract)
        if subcontract.lines.exists() and values["value"] < total:
            raise ValidationError(words["below_lines"].format(total=total))
    created = subcontract is None
    subcontract = subcontract or Subcontract(project=project, created_by=user)
    for key, value in values.items():
        setattr(subcontract, key, value)
    subcontract.save()
    _audit(project, user, "create_subcontract" if created else "change_subcontract",
           {"subcontract": subcontract.pk, "supplier": values["supplier"].supplier_code, "scope": scope, "value": str(values["value"]),
            "retention_rate": str(values["retention_rate"]), "advance_recovery_rate": str(subcontract.advance_recovery_rate)},
           AuditEventType.CREATE if created else AuditEventType.UPDATE)
    return subcontract


def live_bills(subcontract):
    return subcontract.bills.exclude(invoice__status="cancelled")


@transaction.atomic
def bill_subcontract(subcontract, user, *, amount, description, bill_date=None, lang="ar"):
    """A draft purchase invoice for the subcontractor's work, linked to the project as a cost.

    C11 (HG-128): a subcontract with lines is billed by quantities (``subcontracting.bill_by_quantities``); the
    lump sum stays for one without lines. Both cap the billed gross at the subcontract's value (when one is typed)
    and recover the advance at the subcontract's rate (0 unless set, so an old lump-sum bill is unchanged)."""

    from .subcontracting import check_value

    words = MESSAGES[lang]
    subcontract = Subcontract.objects.select_related("project", "supplier").get(pk=subcontract.pk)
    project = services._open(subcontract.project, services.MESSAGES[lang])
    gross = _money(amount, words)
    label = (description or "").strip()[:255]
    if not label:
        raise ValidationError(words["description"])
    subcontract = Subcontract.objects.select_for_update().select_related("project", "supplier").get(pk=subcontract.pk)
    if subcontract.lines.exists():
        raise ValidationError(words["lines_needed"])
    check_value(subcontract, gross, lang)
    day = bill_date or timezone.localdate()
    bill = new_bill(subcontract, user, project, words, gross=gross, label=label, day=day,
                    lines=[{"item": subcontract_item(), "quantity": Decimal("1"), "unit_purchase_price": gross, "line_discount_amount": ZERO,
                            "description": label}])
    _audit(project, user, "bill_subcontract", {"subcontract": subcontract.pk, "bill": bill.number, "invoice": bill.invoice.invoice_number,
                                               "gross": str(gross), "retention": str(bill.retention_amount), "recovery": str(bill.recovery_amount)},
           AuditEventType.CREATE)
    return bill


def new_bill(subcontract, user, project, words, *, gross, label, day, lines):
    """The draft purchase invoice (through the unchanged ``create_purchase_draft_with_tax``), its bill row with the
    retention and the advance recovered, and its project-cost link. ``subcontract`` is already locked."""

    from master_data.models import Location
    from purchases.models import PurchaseInvoice
    from taxes.services import create_purchase_draft_with_tax
    from entities import scope as entity_scope

    from .contract import entity_locations
    from .subcontracting import recovery_for

    locations = entity_scope.locations(Location.objects).filter(active=True, is_receiving_location=True)
    established = subcontract_entity(subcontract)
    if established is not None:
        # One entity per subcontract: the retention held from it and its advance stay in one place.
        locations = entity_locations(locations, established)
    location = locations.order_by("-is_default", "pk").first()
    if location is None:
        raise ValidationError(words["entity"] if established is not None else words["setup"])
    number = (subcontract.bills.order_by("-number").values_list("number", flat=True).first() or 0) + 1
    sequence = SubcontractBill.objects.filter(subcontract__project=project).count() + 1
    invoice_number = f"SC-{project.code}-{sequence:02d}"
    while PurchaseInvoice.objects.filter(invoice_number=invoice_number).exists():
        sequence += 1
        invoice_number = f"SC-{project.code}-{sequence:02d}"
    title = f"مستخلص مقاول باطن رقم {number}" + (f" — {label}" if label else "")
    invoice = create_purchase_draft_with_tax(
        {"invoice_number": invoice_number, "invoice_date": day, "supplier": subcontract.supplier,
         "receiving_location": location, "cashbox": None, "discount_amount": ZERO, "tax_amount": ZERO, "paid_now": ZERO,
         "notes": f"مشروع {project.code}: {title}"[:255]},
        lines, user,
    )
    retention = money_round(gross * Decimal(subcontract.retention_rate) / HUNDRED)
    recovery = recovery_for(subcontract, gross, retention, invoice.invoice_date)
    bill = SubcontractBill.objects.create(subcontract=subcontract, number=number, bill_date=invoice.invoice_date, invoice=invoice, gross=gross,
                                          retention_rate=subcontract.retention_rate, retention_amount=retention, recovery_amount=recovery,
                                          description=label, created_by=user)
    ProjectPurchase.objects.create(project=project, invoice=invoice, heading=CostHeading.SUBCONTRACT, created_by=user)
    return bill


@transaction.atomic
def withdraw_bill(bill, user, lang="ar"):
    words = MESSAGES[lang]
    bill = SubcontractBill.objects.select_related("invoice", "subcontract__project").select_for_update(of=("self",)).get(pk=bill.pk)
    invoice = bill.invoice
    _visible(invoice, words)
    if invoice.status != "draft":
        raise ValidationError(words["not_draft"])
    project = bill.subcontract.project
    details = {"subcontract": bill.subcontract_id, "bill": bill.number, "invoice": invoice.invoice_number, "gross": str(bill.gross)}
    ProjectPurchase.objects.filter(invoice=invoice).delete()
    bill.delete()
    try:
        with transaction.atomic():
            invoice.delete()
    except ProtectedError:
        raise ValidationError(words["withdraw_blocked"])
    _audit(project, user, "withdraw_subcontract_bill", details, AuditEventType.DELETE)


def return_share(amount, invoice, purchase_return):
    """The part of a bill's retention (or gross) a purchase return takes back,
    allocated cumulatively like a certificate's (contract.return_shares); the
    general ledger uses the same figure."""

    from .contract import return_shares

    return return_shares(amount, invoice).get(purchase_return.pk, ZERO)


def effective_bill(bill):
    """(gross, retention) of a subcontractor bill after its posted purchase returns."""

    from .contract import return_shares

    posted = set(bill.invoice.returns.filter(status="posted").values_list("pk", flat=True))

    def left(amount):
        taken = sum((share for pk, share in return_shares(amount, bill.invoice).items() if pk in posted), ZERO)
        return money_round(max(Decimal(amount) - taken, ZERO))

    return left(bill.gross), left(bill.retention_amount)


def bill_net_payable(bill):
    """The bill's invoice total less the retention held and the advance it recovers (C11): VAT is on the full gross."""

    return money_round(Decimal(bill.invoice.total_amount) - bill.retention_amount - bill.recovery_amount)


def bill_net_outstanding(bill):
    """A posted bill's net payable after its posted purchase returns: the invoice total less the returns, less the
    retention and the advance recovery each return leaves standing (the same shares the general ledger books).
    Read-only; used to suggest a payment, never to post one."""

    from django.db.models import Sum

    from .subcontracting import effective_recovery

    returned = bill.invoice.returns.filter(status="posted").aggregate(total=Sum("total_amount"))["total"] or ZERO
    _, retention = effective_bill(bill)
    return money_round(max(Decimal(bill.invoice.total_amount) - Decimal(returned) - retention - effective_recovery(bill), ZERO))


def subcontract_entity(subcontract):
    """The one entity a subcontract's bills (and the retention held from them) live in."""

    from .contract import entity_of

    first = subcontract.bills.select_related("invoice__receiving_location").order_by("number").first()  # cancelled ones too: for good
    if first is not None:
        return entity_of(first.invoice.receiving_location)
    # C11 (HG-128): before any bill, the first payment made for the subcontract (an advance) fixes it, so the advance
    # and the bills that recover it are booked in one entity.
    payment = subcontract.payments.select_related("payment__cashbox").order_by("pk").first()
    if payment is not None:
        from entities.services import main_entity

        return payment.payment.cashbox.entity_id or main_entity().pk
    return None


def in_reach(subcontract):
    from entities.current import current_entity

    chosen = current_entity()
    if chosen is None:
        return True
    established = subcontract_entity(subcontract)
    return established is None or established == chosen.pk


def _reach(subcontract, words):
    if not in_reach(subcontract):
        raise ValidationError(words["entity"])


def retention_events(subcontract):
    from .contract import held_events

    bills = subcontract.bills.select_related("invoice")
    return held_events([(b.invoice, b.retention_amount) for b in bills], subcontract.releases.all())


def subcontract_retention_held(subcontract):
    held = sum((effective_bill(b)[1] for b in live_bills(subcontract).filter(invoice__status="posted").select_related("invoice")), ZERO)
    released = subcontract.releases.filter(reversed_on__isnull=True).aggregate(total=Sum("amount"))["total"] or ZERO
    return money_round(held - released)


def suggested_bill_payment(subcontract, bill):
    """What the payment form is opened with from a bill's «سدّد» (read-only; never posts): the least of three amounts,
    so it never suggests paying twice or releasing retention that is still held.

    (a) the bill's net payable after its posted returns; (b) what is still unpaid on the subcontract (its posted bills'
    nets after returns, less the payments recorded against bills, which are not allocated to a bill); (c) the supplier's
    balance (which takes off posted returns and anything paid from the plain supplier screen) less the retention every
    subcontract of that supplier in reach of the current entity still holds, since that part of the balance is withheld, not payable. Zero or less:
    nothing is suggested."""

    from parties.services import balance

    from .subcontracting import figures

    net = bill_net_outstanding(bill) if bill.invoice.status == "posted" else bill_net_payable(bill)
    posted = _here(subcontract.bills.select_related("invoice")).filter(invoice__status="posted")
    unpaid = sum((bill_net_outstanding(each) for each in posted), ZERO) - figures(subcontract)["paid"]
    # The balance is the current entity's ledger (or the group's when working group-wide), so only the retention held by
    # subcontracts in reach of it comes off; another entity's withholding is not in this balance.
    held = sum((max(subcontract_retention_held(each), ZERO) for each in Subcontract.objects.filter(supplier=subcontract.supplier) if in_reach(each)), ZERO)
    payable = Decimal(balance("supplier", subcontract.supplier)) - held
    return money_round(max(min(net, unpaid, payable), ZERO))


CONSISTENCY = {
    "en": "This would leave more subcontractor retention released than is held; reverse the release first.",
    "ar": "كده الإفراج عن ضمان أعمال مقاول الباطن هيبقى أكبر من المحتجز؛ ألغِ الإفراج الأول.",
}


HISTORY = {
    "en": "Retention from this bill was released at some point (even if that release was reversed later). A cancellation is dated back to the bill and would rewrite that history, so it is not allowed: make a purchase return instead.",
    "ar": "ضمان الأعمال في المستخلص ده اتفرج عنه قبل كده (حتى لو الإفراج اتلغى بعدها). الإلغاء بيرجع لتاريخ الفاتورة وهيغيّر اللي حصل، فمش مسموح: اعمل مرتجع مشتريات بدله.",
}


def ensure_consistent(subcontract, lang="en"):
    """HG-038: refuse a cancellation, return or reversal that would leave
    released retention above what is held (called inside that change)."""

    from .contract import lowest_held

    subcontract = Subcontract.objects.select_for_update().get(pk=subcontract.pk)  # the lock releases take
    if subcontract_retention_held(subcontract) < 0:
        raise ValidationError(CONSISTENCY[lang])
    if lowest_held(retention_events(subcontract)) < 0:
        raise ValidationError(HISTORY[lang])  # released once on a date a back-dated cancellation would erase: return instead
    from .subcontracting import check

    check(subcontract, lang)  # C11 (HG-128): the advance recovered and the quantities billed stay possible too


@transaction.atomic
def release_subcontract_retention(subcontract, user, *, amount, release_date=None, notes="", lang="ar"):
    from closing.services import ensure_period_is_open

    words = MESSAGES[lang]
    from .contract import lowest_held

    subcontract = Subcontract.objects.select_for_update().select_related("project").get(pk=subcontract.pk)
    _reach(subcontract, words)
    amount = _money(amount, words)
    day = release_date or timezone.localdate()
    ensure_period_is_open(day)  # a dated ledger entry: closed months stay closed
    held = max(lowest_held(retention_events(subcontract), day), ZERO)  # held on that date and every date after
    if amount > held:
        raise ValidationError(words["release_more"].format(held=held))
    release = SubcontractRelease.objects.create(subcontract=subcontract, release_date=day, amount=amount,
                                                notes=(notes or "").strip()[:255], created_by=user)
    _audit(subcontract.project, user, "release_subcontract_retention", {"subcontract": subcontract.pk, "amount": str(amount)})
    return release


@transaction.atomic
def reverse_subcontract_release(release, user, *, reversal_date=None, lang="ar"):
    from closing.services import ensure_period_is_open

    words = MESSAGES[lang]
    release = SubcontractRelease.objects.select_for_update().select_related("subcontract__project").get(pk=release.pk)
    Subcontract.objects.select_for_update().get(pk=release.subcontract_id)
    _reach(release.subcontract, words)
    if release.reversed_on:
        raise ValidationError(words["reversed"])
    day = reversal_date or timezone.localdate()
    if day < release.release_date:
        raise ValidationError(words["date"])
    ensure_period_is_open(day)
    release.reversed_on, release.reversed_by = day, user
    release.save(update_fields=["reversed_on", "reversed_by"])
    _audit(release.subcontract.project, user, "reverse_subcontract_release", {"release": release.pk, "amount": str(release.amount), "date": str(day)})
    return release


def _here(queryset, prefix="invoice__"):
    """Only what the entity being worked in may see (everything for the whole group)."""

    from entities import scope as entity_scope

    return entity_scope.scope(queryset, prefix + entity_scope.PURCHASE_INVOICE)


def _visible(invoice, words):
    from purchases.models import PurchaseInvoice

    if not _here(PurchaseInvoice.objects.filter(pk=invoice.pk), "").exists():
        raise ValidationError(words["entity"])


def subcontract_figures(subcontract):
    """A subcontract's figures as the entity being worked in sees them."""

    bills = _here(live_bills(subcontract))
    posted = bills.filter(invoice__status="posted").select_related("invoice")
    billed = money_round(sum((effective_bill(b)[0] for b in posted), ZERO))
    value = Decimal(subcontract.value)
    return {"value": value, "billed": billed, "remaining": money_round(max(value - billed, ZERO)), "over": money_round(max(billed - value, ZERO)),
            "retention_held": subcontract_retention_held(subcontract) if in_reach(subcontract) else ZERO,
            "drafts": money_round(bills.filter(invoice__status="draft").aggregate(total=Sum("gross"))["total"] or ZERO)}


# ---- other service purchases ----

#: Manufacturing F10 (HG-141): a purchase invoice that is already the bill of a factory document, by its reverse name: a
#: maintenance job's bill (``manufacturing.MaintenancePurchase``) or an outside processing bill (F4, ``OutsideJob``). Each
#: counts in that document's cost, so it is neither offered to a project nor linked to one (one bill, one place).
FACTORY_BILLS = ("maintenance_purchase", "outside_job")


@transaction.atomic
def link_purchase(project, invoice, user, *, heading=CostHeading.OTHER, lang="ar"):
    words = MESSAGES[lang]
    project = Project.objects.select_for_update().get(pk=project.pk)
    if invoice.status == "cancelled":
        raise ValidationError(words["cancelled"])
    if ProjectPurchase.objects.filter(invoice=invoice).exists():
        raise ValidationError(words["linked"])
    if any(hasattr(invoice, name) for name in FACTORY_BILLS):
        raise ValidationError(words["linked_elsewhere"])
    if invoice.lines.filter(item__is_stock_tracked=True).exists():
        raise ValidationError(words["stock_lines"])
    if invoice.lines.filter(asset_details__isnull=False).exists():  # HG-159: a project carries an asset's depreciation, never its price
        raise ValidationError(words["asset_lines"])
    _visible(invoice, words)
    _period(invoice)
    heading = heading if heading in CostHeading.values else CostHeading.OTHER
    link = ProjectPurchase.objects.create(project=project, invoice=invoice, heading=heading, created_by=user)
    _audit(project, user, "link_project_purchase", {"invoice": invoice.invoice_number, "heading": heading})
    return link


@transaction.atomic
def unlink_purchase(project, link, user, lang="ar"):
    words = MESSAGES[lang]
    project = Project.objects.select_for_update().get(pk=project.pk)
    link = ProjectPurchase.objects.select_related("invoice").get(pk=link.pk, project=project)
    if hasattr(link.invoice, "subcontract_bill"):
        raise ValidationError(words["bill_link"])
    if link.invoice.lines.filter(equipment_logs__isnull=False).exists():
        raise ValidationError(words["equipment_link"])  # Contracting C6 (HG-129): its hours stay billed to a bill that no longer counts
    _visible(link.invoice, words)
    _period(link.invoice)
    _audit(project, user, "unlink_project_purchase", {"invoice": link.invoice.invoice_number})
    link.delete()


def _period(invoice):
    """Linking a service purchase moves its posted expense into project cost
    on the invoice's own date (and its returns' dates): closed months stay closed."""

    from closing.services import ensure_period_is_open

    if invoice.status == "draft":
        return  # nothing is in the books yet
    ensure_period_is_open(invoice.invoice_date)
    for day in invoice.returns.values_list("return_date", flat=True):
        ensure_period_is_open(day)
    for day in invoice.returns.exclude(reversal_date__isnull=True).values_list("reversal_date", flat=True):
        ensure_period_is_open(day)


def net_purchase(invoice):
    """What a posted purchase cost: before tax, after its posted returns, each
    return taken at its own total less the tax it actually recorded (as the
    general ledger books it), so lines at different rates stay exact."""

    from taxes.models import PurchaseReturnLineTax

    total = Decimal(invoice.total_amount)
    if total <= 0 or invoice.status != "posted":
        return ZERO
    before_tax = total - Decimal(invoice.tax_amount or 0)
    posted = invoice.returns.filter(status="posted")
    returned = posted.aggregate(total=Sum("total_amount"))["total"] or ZERO
    returned_tax = PurchaseReturnLineTax.objects.filter(return_line__purchase_return__in=posted).aggregate(total=Sum("tax_amount"))["total"] or ZERO
    return money_round(max(before_tax - (Decimal(returned) - Decimal(returned_tax)), ZERO))


# ---- cost by heading and budget ----

def actual_by_heading(project):
    from cashboxes.models import CashboxOperationStatus

    from entities import scope as entity_scope

    from .returns import posted_operations, signed_value

    actual = defaultdict(lambda: ZERO)
    for operation in posted_operations(project):  # Contracting C12 (HG-127): a return from the site takes off, it never adds
        actual[CostHeading.MATERIALS] += signed_value(operation)
    expenses = entity_scope.scope(project.expenses.select_related("expense").filter(expense__cashbox_operation__status=CashboxOperationStatus.POSTED),
                                  "expense__" + entity_scope.EXPENSE)
    for link in expenses:
        actual[link.heading] += Decimal(link.expense.amount)
    for link in _here(project.purchases.select_related("invoice")):
        actual[link.heading] += net_purchase(link.invoice)
    from .payroll_share import project_payroll

    payroll = project_payroll(project)  # HG-148: the employees' share of posted payroll
    if payroll:
        actual[CostHeading.LABOUR] += payroll
    from fixed_assets.project_use import project_cost

    depreciation = project_cost(project)  # HG-159: the depreciation of the assets it uses
    if depreciation:
        actual[CostHeading.EQUIPMENT] += depreciation
    return {heading: money_round(value) for heading, value in actual.items()}


def purchases_cost(project):
    return money_round(sum((net_purchase(link.invoice) for link in _here(project.purchases.select_related("invoice"))), ZERO))


@transaction.atomic
def save_budget(project, user, amounts, lang="ar"):
    words = MESSAGES[lang]
    project = Project.objects.select_for_update().get(pk=project.pk)
    saved = {}
    for heading in CostHeading.values:
        if heading not in amounts:
            continue
        value = _money(amounts.get(heading), words, "value", allow_zero=True)
        BudgetLine.objects.update_or_create(project=project, heading=heading, defaults={"amount": value})
        saved[heading] = str(value)
    _audit(project, user, "change_project_budget", saved)


def budget_rows(project, lang="ar"):
    from settings_core.display_labels import choice_label

    planned = {line.heading: Decimal(line.amount) for line in project.budget.all()}
    actual = actual_by_heading(project)
    rows = []
    for heading in CostHeading.values:
        budget, spent = planned.get(heading, ZERO), actual.get(heading, ZERO)
        if not budget and not spent and heading not in planned:
            continue
        rows.append({"heading": heading, "label": choice_label(BudgetLine(heading=heading), "heading", lang), "budget": money_round(budget),
                     "actual": spent, "variance": money_round(budget - spent), "used": int(spent / budget * 100) if budget > 0 else None})
    total_budget = money_round(sum((row["budget"] for row in rows), ZERO))
    total_actual = money_round(sum((row["actual"] for row in rows), ZERO))
    return {"rows": rows, "budget": total_budget, "actual": total_actual, "variance": money_round(total_budget - total_actual),
            "used": int(total_actual / total_budget * 100) if total_budget > 0 else None}
