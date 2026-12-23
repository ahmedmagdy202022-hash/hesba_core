"""HG-159: a purchase invoice line bought as a fixed asset: the company's setting and the arithmetic. Nothing here writes a
document (``purchase_posting`` does); the invoice form, the approval page and posting all read these same functions.

* **Setting:** off until the account owner chooses who approves an asset's details: whoever writes the invoice, or the accountant.
* **Cost:** the line's share of the invoice after every discount, without the VAT the shop recovers. It is the basis
  posting uses for a line (``purchases.services._purchase_line_allocations``); ``tests_from_purchase`` compares the two.
* **Depreciation:** ``fixed_assets.services`` as it is: straight line, a full month from the month it is put in service,
  the last month taking the rounding. No other method exists here.
* **Project:** the depreciation of the days the asset is used there, by the share of its time given to the project
  (``split``). Never the purchase price as well.
"""

import calendar
import json
import re
from decimal import Decimal
from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError

from config.money import allocate_proportionally, money_round

from .models import FixedAsset, ShareBasis
from .services import MAX_MONTHS, MESSAGES, assets_enabled, charged_months, month_start

ZERO = Decimal("0")
CONSUMABLE, ASSET = "consumable", "asset"
MAX_UNITS = 100
WRITER, ACCOUNTANT = "writer", "accountant"
SETTING_KEY = "fixed_assets.purchases"
APPROVE = "fixed_assets.approve_purchase_details"
WORDS = {
    "ar": {
        "treatment": "اتشرى كـ", "consumable": "مستهلك / مخزون عادي", "asset": "أصل ثابت يُهلك",
        "missing": "افتح بيانات الإهلاك وكمّلها للسطر ده.", "limit": "تكلفة الوحدة أقل من حد الأصل الثابت في إعدادات الشركة ({limit}).",
        "before": "تاريخ بدء الاستخدام لازم يكون في يوم الفاتورة أو بعده.", "project_before": "الاستخدام في المشروع لازم يبدأ مع بدء استخدام الأصل أو بعده.",
        "bad_limit": "حد القيمة لازم يكون رقم صفر أو أكبر.",
        "whole": "كمية الأصل لازم تكون عدد صحيح.", "units": "أقصى عدد وحدات في السطر {max}.", "lines": "كمّل سطور الفاتورة الأول: الصنف والكمية والسعر.",
        "discount": "خصم الفاتورة أكبر من قيمتها.", "bad": "في رقم أو تاريخ مش صحيح.", "date": "اختار تاريخ بدء الاستخدام.",
        "share": "نسبة استخدام المشروع لازم من 1 لـ 100.", "project": "المشروع ده مش موجود أو مقفول.", "from": "اختار بداية الاستخدام في المشروع.",
        "order": "نهاية الاستخدام في المشروع قبل بدايته.", "outside": "فترة المشروع بره عمر الأصل، فمفيش إهلاك هيتحمّل عليه.",
        "stock": "الصنف ده مخزني، بس كأصل مش هيدخل المخزن ولا متوسط التكلفة.",
    },
    "en": {
        "treatment": "Bought as", "consumable": "Consumable / ordinary stock", "asset": "Fixed asset, depreciated",
        "missing": "Open the depreciation details and complete them for this line.", "limit": "The unit cost is below the company's fixed-asset limit ({limit}).",
        "before": "The in-service date must be the invoice date or later.", "project_before": "Its use on the project cannot start before the asset is in service.",
        "bad_limit": "The limit must be a number, zero or more.",
        "whole": "The quantity of an asset must be a whole number.", "units": "At most {max} units on a line.", "lines": "Complete the invoice lines first: item, quantity and price.",
        "discount": "The invoice discount is more than its value.", "bad": "A number or a date is not valid.", "date": "Choose the in-service date.",
        "share": "The project's share of use must be 1 to 100.", "project": "This project does not exist or is closed.", "from": "Choose when its use on the project starts.",
        "order": "Its use on the project ends before it starts.", "outside": "The project's period is outside the asset's life, so it carries no depreciation.",
        "stock": "This is a stock item, but as an asset it does not enter stock or the average cost.",
    },
}


def config():
    """{"approver": "" | writer | accountant, "limit": Decimal, "basis": days | months}. No approver chosen: the feature is off."""

    from settings_core.models import SystemSetting

    raw = SystemSetting.objects.filter(key=SETTING_KEY, active=True).values_list("value", flat=True).first()
    try:
        saved = json.loads(raw or "{}")
        limit = max(_number(saved.get("limit") or "0", WORDS["en"]), ZERO)
    except (ValueError, ValidationError, AttributeError):
        saved, limit = {}, ZERO
    approver, basis = saved.get("approver"), saved.get("basis")
    return {"approver": approver if approver in (WRITER, ACCOUNTANT) else "", "limit": limit, "basis": basis if basis in ShareBasis.values else ShareBasis.DAYS.value}


def save_config(user, *, approver, limit="", basis=ShareBasis.DAYS, lang="ar"):
    """Only the account owner chooses, for the whole company. No role or permission is changed here."""

    from audit.models import AuditEventType, AuditLog
    from sales.short_sales import is_owner
    from settings_core.models import SystemSetting

    if not is_owner(user):
        raise PermissionDenied("Only the account owner chooses who approves the assets bought on invoices.")
    words = WORDS[lang]
    amount = _number(limit, words, ZERO)
    if amount < 0:
        raise ValidationError(words["bad_limit"])
    before = config()
    value = {"approver": approver if approver in (WRITER, ACCOUNTANT) else "", "limit": str(money_round(amount)), "basis": basis if basis in ShareBasis.values else ShareBasis.DAYS.value}
    SystemSetting.objects.update_or_create(key=SETTING_KEY, defaults={"value": json.dumps(value), "data_type": SystemSetting.DataType.JSON, "active": True,
                                                                      "description": "HG-159: fixed assets bought on purchase invoices."})
    AuditLog.objects.create(event_type=AuditEventType.PERMISSION_CHANGE, actor=user, module="fixed_assets", action="set_asset_purchases", object_type="SystemSetting",
                            object_id=SETTING_KEY, before_data=dict(before, limit=str(before["limit"])), after_data=value)
    return config()


def approver():
    """Who approves the details now ("writer" or "accountant"), or "" while the feature is off."""

    return config()["approver"] if assets_enabled() else ""


def may_approve(user, mode=None, invoice=None):
    """Accountant mode: only the narrow permission. Writer mode: the invoice's own writer (``created_by``, which an edit by
    somebody else does not change), while they may still write purchase invoices; a colleague of the same role may not. The
    account owner stands in for a writer who left. Without ``invoice``: may this user approve anything at all."""

    from sales.short_sales import is_owner

    from permissions.services import user_has_permission

    mode = approver() if mode is None else mode
    if not mode or not user_has_permission(user, "purchases.create_purchase_invoice" if mode == WRITER else APPROVE):
        return False
    return mode != WRITER or invoice is None or invoice.created_by_id == user.pk or is_owner(user)


def treatments(lang):
    return [(CONSUMABLE, WORDS[lang]["consumable"]), (ASSET, WORDS[lang]["asset"])]


def line_costs(lines, *, discount=ZERO, tax_amount=ZERO, lang="ar"):
    """What each line costs the shop, in order: its share of the invoice total less the VAT recovered on it."""

    from taxes.services import compute_lines, vat_enabled

    if not lines:
        raise ValidationError(WORDS[lang]["lines"])
    totals = [money_round(line["quantity"] * line["unit_purchase_price"] - (line.get("line_discount_amount") or ZERO)) for line in lines]
    taxes = [tax for *_, tax in compute_lines(lines, price_key="unit_purchase_price")] if vat_enabled() else [ZERO] * len(lines)
    tax_amount = money_round(sum(taxes, ZERO)) if vat_enabled() else (tax_amount or ZERO)
    total = money_round(sum(totals, ZERO) - (discount or ZERO) + tax_amount)
    if total < 0 or any(one < 0 for one in totals):
        raise ValidationError(WORDS[lang]["discount"])
    weights = [amount + tax for amount, tax in zip(totals, taxes)]
    if sum(weights, ZERO) <= 0:
        weights = [Decimal("1")] * len(lines)
    return [share - tax for share, tax in zip(allocate_proportionally(total, weights), taxes)]


#: What a money column holds: twelve digits before the point. No exponent, so rounding a typed figure can never overflow.
_PLAIN = re.compile(r"[+-]?(\d{1,12}(\.\d{0,10})?|\.\d{1,10})")


def _number(raw, words, default=None):
    raw = str(raw if raw is not None else "").strip().replace(",", "")
    if not raw and default is not None:
        return default
    if not _PLAIN.fullmatch(raw):
        raise ValidationError(words["bad"])
    return Decimal(raw)


def _text(raw, limit):
    """Typed text without what a database or the fingerprint cannot hold (control characters, broken surrogates)."""

    return "".join(char for char in str(raw or "") if char.isprintable()).strip()[:limit]


def row_id(raw):
    """A row's number as a form sent it, or None."""

    raw = str(raw if raw is not None else "")
    return int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 18 else None


def typed_plan(raw):
    """The JSON a page sent for a line: a dict, {} when it is not one, None when nothing was sent."""

    if not str(raw or "").strip():
        return None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _day(raw, words, missing):
    if not str(raw or "").strip():
        raise ValidationError(words[missing])
    try:
        day = date.fromisoformat(str(raw).strip())
    except ValueError:
        raise ValidationError(words["bad"])
    if not 1900 <= day.year <= 2100:  # the last month of the longest life must still be a date
        raise ValidationError(words["bad"])
    return day


def read_details(data, quantity, *, projects=(), lang="ar"):
    """What was typed for one line, checked and in its real types. ``projects`` are those the user may pick."""

    words, shared = WORDS[lang], MESSAGES[lang]
    units = _units(quantity, words)
    name = _text(data.get("name"), 255)
    if not name:
        raise ValidationError(shared["name"])
    in_service = _day(data.get("in_service_on"), words, "date")
    life = _number(data.get("life"), words, ZERO)
    months = life * 12 if data.get("life_unit") == "years" else life
    if months != months.to_integral_value() or not 1 <= months <= MAX_MONTHS:
        raise ValidationError(shared["months"].format(max=MAX_MONTHS))
    tags = data.get("tags") if isinstance(data.get("tags"), list) else []
    project, share, start, end = _use(data, words, projects)
    return {"name": name, "category": _text(data.get("category"), 60) or "equipment", "in_service_on": in_service, "useful_months": int(months),
            "salvage_value": money_round(_number(data.get("salvage_value"), words, ZERO)), "tags": [_text(tag, 60) for tag in tags[:units]],
            "project": project, "project_share": share if project is not None else Decimal("100"), "project_from": start, "project_to": end}


def _units(quantity, words):
    quantity = Decimal(quantity)
    if quantity != quantity.to_integral_value() or quantity < 1:
        raise ValidationError(words["whole"])
    if quantity > MAX_UNITS:
        raise ValidationError(words["units"].format(max=MAX_UNITS))
    return int(quantity)


def unit_costs(line_cost, quantity, lang="ar"):
    """One asset per unit; the units add back to the line to the piastre."""

    line_cost, units = money_round(line_cost), _units(quantity, WORDS[lang])
    if line_cost <= 0:
        raise ValidationError(MESSAGES[lang]["cost"])
    return allocate_proportionally(line_cost, [Decimal("1")] * units)


def check(details, line_cost, quantity, *, invoice_date=None, limit=ZERO, lang="ar"):
    """The rules that need the line's cost as well. Returns the unit costs."""

    words, shared = WORDS[lang], MESSAGES[lang]
    costs = unit_costs(line_cost, quantity, lang)
    if details["in_service_on"] is None or not details["useful_months"]:
        raise ValidationError(words["missing"])
    if details["salvage_value"] < 0 or details["salvage_value"] >= min(costs):
        raise ValidationError(shared["salvage"])
    if limit and min(costs) < limit:
        raise ValidationError(words["limit"].format(limit=f"{limit:,.2f}"))
    if invoice_date is not None and details["in_service_on"] < invoice_date:
        raise ValidationError(words["before"])
    if details["project"] is not None and details["project_from"] < details["in_service_on"]:
        raise ValidationError(words["project_before"])
    return costs


def days_in(month):
    return calendar.monthrange(month.year, month.month)[1]


def weight(month, start, end, basis):
    """How many of the month's days a use covers; every day of it when the company charges full months."""

    days = days_in(month)
    first, last = max(start, month), month.replace(day=days) if end is None else min(end, month.replace(day=days))
    used = max((last - first).days + 1, 0)
    return days if used and basis == ShareBasis.MONTHS else used


def split(amount, month, uses):
    """{key: its part of this month's depreciation}. ``uses``: (key, share %, start, end or None, basis). What no use covers
    stays with the company; the parts and that rest are shared out together, so they never come to more than the month."""

    parts = [(key, Decimal(share) * weight(month, start, end, basis)) for key, share, start, end, basis in uses]
    parts = [part for part in parts if part[1] > 0]
    rest = Decimal(100) * days_in(month) - sum((part for _, part in parts), ZERO)
    if rest < 0:
        raise ValueError("The uses of an asset come to more than the whole month.")
    if not parts:
        return {}
    amounts = allocate_proportionally(amount, [part for _, part in parts] + ([rest] if rest else []))
    return {key: share for (key, _), share in zip(parts, amounts)}


def plan(line_cost, quantity, data, *, projects=(), invoice_date=None, stock_item=False, limit=ZERO, basis=ShareBasis.DAYS, lang="ar"):
    """The figures the dialog shows for one line. ``data`` is what was typed."""

    return figures(read_details(data, quantity, projects=projects, lang=lang), line_cost, quantity, invoice_date=invoice_date, stock_item=stock_item, limit=limit, basis=basis, lang=lang)


def figures(details, line_cost, quantity, *, invoice_date=None, stock_item=False, limit=ZERO, basis=ShareBasis.DAYS, lang="ar"):
    words = WORDS[lang]
    line_cost = money_round(line_cost)
    costs = check(details, line_cost, quantity, invoice_date=invoice_date, limit=limit, lang=lang)
    project, tags = details["project"], details["tags"]
    uses = [("project", details["project_share"], details["project_from"], details["project_to"], basis)] if project is not None else []
    units, by_month, carried = [], {}, {}
    for number, cost in enumerate(costs):
        asset = FixedAsset(name=details["name"], in_service_on=details["in_service_on"], cost=cost, salvage_value=details["salvage_value"], useful_months=details["useful_months"])  # never saved
        rows = charged_months(asset)
        for month, amount in rows:
            by_month[month] = by_month.get(month, ZERO) + amount
            part = split(amount, month, uses).get("project")
            if part:
                carried[month] = carried.get(month, ZERO) + part
        units.append({"number": number + 1, "tag": tags[number] if number < len(tags) else "", "cost": cost, "monthly": rows[0][1]})
    running, schedule = ZERO, []
    for month in sorted(by_month):
        running += by_month[month]
        schedule.append({"month": month, "amount": by_month[month], "book_value": line_cost - running, "project": carried.get(month, ZERO)})
    warnings = [words["stock"]] if stock_item else []
    if project is not None and not carried:
        warnings.append(words["outside"])
    project_total = sum(carried.values(), ZERO)
    return {
        "cost": line_cost, "units": units, "months": details["useful_months"], "monthly": by_month[min(by_month)], "total": running,
        "salvage": details["salvage_value"] * len(costs), "schedule": schedule, "warnings": warnings,
        "project": {"name": f"{project.code} · {project.name}", "months": len(carried), "total": project_total, "rest": running - project_total} if project is not None else None,
    }


def _use(data, words, projects):
    """(project, share, first day, last day or None) of the asset's use on a project; all empty without one."""

    raw = str(data.get("project") or "").strip()
    if not raw:
        return None, ZERO, None, None
    project = next((one for one in projects if str(one.pk) == raw), None)
    if project is None:
        raise ValidationError(words["project"])
    share = _number(data.get("project_share"), words, Decimal("100")).quantize(Decimal("0.01"))
    if not 1 <= share <= 100:
        raise ValidationError(words["share"])
    start = _day(data.get("project_from"), words, "from")
    end = _day(data.get("project_to"), words, "bad") if str(data.get("project_to") or "").strip() else None
    if end is not None and end < start:
        raise ValidationError(words["order"])
    return project, share, start, end
