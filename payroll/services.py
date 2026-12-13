"""T12 (MARKET-PARITY): payroll — prepare, post, pay and reverse a month's run (HG-060).

* **Prepare:** one line per active employee with a salary: basic + allowances, less the absent and unpaid-leave days
  the attendance sheet counted (a day is a thirtieth of the month), less other deductions = gross. Social insurance
  is counted on the insured wage (the basic salary unless set), held within the legal floor and ceiling. Income tax
  is the yearly tax on (gross − employee insurance) × 12 − the yearly exemption, through the brackets, divided by 12.
  Net = gross − employee insurance − income tax. A draft line can be changed by hand.
* **Post:** books the cost (gross + company insurance) and what is owed: net pay, insurance (both shares) and tax.
  No money moves.
* **Pay:** each payment is a cashbox operation of kind payroll against one debt (net / insurance / tax), never more
  than what is still owed on it, dated when paid. A payment is cancelled with a dated reversal of its operation.
* **Reverse:** a posted run with nothing paid on it is reversed on a date of its own; its accrual entry stays and the
  opposite one is added (append-only).

The rules (rates, floor and ceiling, exemption, brackets) are data on ``PayrollSettings``, since they change by decree.
"""

from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone

from audit.models import AuditEventType, AuditLog
from config.money import money_round
from permissions.services import user_has_permission

from .models import PayrollLine, PayrollPayment, PayrollRun, PayrollSettings, PayTo, RunStatus, SalaryProfile

ZERO = Decimal("0.00")
HUNDRED = Decimal("100")
VIEW = "cashboxes.view_expenses"
MANAGE = "cashboxes.record_expenses"
AMOUNTS = ("gross", "employee_insurance", "company_insurance", "income_tax", "net")

MESSAGES = {
    "ar": {
        "number": "الرقم ده مش مفهوم.", "negative": "المبالغ مينفعش تبقى بالسالب.", "month": "اختار الشهر.", "taken": "مرتبات الشهر ده اتعملت قبل كده.",
        "nobody": "مفيش موظفين ليهم مرتب. اكتب مرتب كل موظف الأول.", "not_draft": "الكشف ده اترحّل خلاص؛ مينفعش يتعدل.", "not_posted": "الكشف لازم يكون مترحّل.",
        "paid": "اتدفع من الكشف ده؛ ألغي الدفعات الأول.", "more": "المبلغ أكتر من المستحق ({left}).", "zero": "المبلغ لازم أكبر من صفر.",
        "reason": "اكتب سبب الإلغاء.", "brackets": "شرائح الضريبة مش مفهومة: كل سطر «لحد:نسبة»، وآخر سطر من غير «لحد».",
        "steps": "مبالغ الدخل الأعلى مش مفهومة: مبلغ في كل سطر، من الأصغر للأكبر.", "date": "التاريخ مش مفهوم.",
        "before": "التاريخ قبل تاريخ الترحيل.", "cancelled": "الدفعة دي اتلغت قبل كده.", "before_paid": "تاريخ الإلغاء قبل تاريخ الدفعة.",
        "entity": "المرتبات بتتدفع من خزنة أو بنك الشركة الرئيسية.", "before_cancel": "التاريخ قبل إلغاء دفعة من الكشف ده.",
        "net_negative": "صافي مرتب {name} بالسالب ({net})؛ قلّل الخصومات قبل الترحيل.",
        "before_reversal": "الكشف ده بيحل محل كشف اتلغى يوم {day}؛ رحّله من اليوم ده أو بعده.",
    },
    "en": {
        "number": "This number is not understood.", "negative": "Amounts cannot be negative.", "month": "Choose the month.", "taken": "This month's payroll was made already.",
        "nobody": "No employee has a salary. Type each employee's salary first.", "not_draft": "This run is posted; it cannot be changed.", "not_posted": "The run must be posted.",
        "paid": "Payments were made from this run; cancel them first.", "more": "The amount is more than what is owed ({left}).", "zero": "The amount must be above zero.",
        "reason": "Type the reason.", "brackets": "The tax brackets are not understood: one “up to:rate” per line, the last with nothing before the colon.",
        "steps": "The higher-income amounts are not understood: one amount per line, smallest first.",
        "date": "The date is not understood.", "before": "The date is before the posting date.", "cancelled": "This payment was cancelled already.", "before_paid": "The cancellation is dated before the payment.",
        "entity": "Payroll is paid from a cashbox or bank of the main entity.", "before_cancel": "The date is before a cancelled payment of this run.",
        "net_negative": "{name}'s net pay is negative ({net}); lower the deductions before posting.",
        "before_reversal": "This run replaces one reversed on {day}; post it on that day or later.",
    },
}


def _words(lang):
    return MESSAGES["en" if lang == "en" else "ar"]


def enabled():
    """Payroll sits with the employees module, like attendance (T11)."""

    from settings_core.setup_services import module_is_enabled

    return module_is_enabled("employees_technicians")


def _main_entity_allowed(user):
    """Payroll is the main entity's (Codex #269): someone kept to other entities by a membership never sees or changes it."""

    from entities.current import allowed_entities, is_group_wide
    from entities.services import is_multi_entity

    if not is_multi_entity() or is_group_wide(user):
        return True
    return any(entity.is_main for entity in allowed_entities(user))


def can_view(user):
    return user_has_permission(user, VIEW) and _main_entity_allowed(user)


def can_manage(user):
    return user_has_permission(user, MANAGE) and _main_entity_allowed(user)


def _require(user, lang):
    if not can_manage(user):
        raise PermissionDenied("Payroll needs cashboxes.record_expenses.")


def _amount(raw, words, default=ZERO):
    text = str(raw if raw is not None else "").replace(",", "").strip()
    if not text:
        return default
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValidationError(words["number"])
    if value < 0:
        raise ValidationError(words["negative"])
    return money_round(value)


def _whole(raw, words, default, low, high):
    text = str(raw if raw is not None else "").strip()
    if not text:
        return default
    if not text.isdigit() or not low <= int(text) <= high:
        raise ValidationError(words["number"])
    return int(text)


def _day(raw, words, default=None):
    text = str(raw or "").strip()
    if not text:
        return default
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValidationError(words["date"])


def _audit(user, action, run, after):
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="payroll", action=action, object_type="payroll.PayrollRun",
                            object_id=str(run.pk), before_data={}, after_data=after)


# ---- the rules ----

def rules():
    return PayrollSettings.get()


def brackets(text, lang="ar"):
    """``[(up_to or None, rate), ...]`` from "up to:rate" lines."""

    words = _words(lang)
    rows = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if ":" not in line:
            raise ValidationError(words["brackets"])
        top, rate = (part.strip().replace(",", "") for part in line.split(":", 1))
        try:
            rows.append((Decimal(top) if top else None, Decimal(rate)))
        except InvalidOperation:
            raise ValidationError(words["brackets"])
    if not rows or rows[-1][0] is not None or any(top is None for top, _ in rows[:-1]):
        raise ValidationError(words["brackets"])
    tops = [top for top, _ in rows[:-1]]
    if tops != sorted(tops):
        raise ValidationError(words["brackets"])
    # Codex #269: a rate is a share of the income, 0 to 100; a negative one would pay the employee the tax.
    if any(rate < 0 or rate > HUNDRED for _, rate in rows) or any(top < 0 for top in tops):
        raise ValidationError(words["brackets"])
    return rows


def steps(text, lang="ar"):
    """The higher-income amounts, ascending, from one amount per line (empty: no such rule)."""

    words = _words(lang)
    rows = []
    for raw in str(text or "").splitlines():
        line = raw.strip().replace(",", "")
        if not line:
            continue
        try:
            rows.append(Decimal(line))
        except InvalidOperation:
            raise ValidationError(words["steps"])
    if any(amount <= 0 for amount in rows) or rows != sorted(set(rows)):
        raise ValidationError(words["steps"])
    return rows


TEN = Decimal("10")


def yearly_tax(taxable, table, high_income=()):
    """Tax on a year's taxable salary (Law 91/2005, article 8, as amended by Law 7/2024).

    The taxable income is rounded down to ten pounds. Above each ``high_income`` amount one more of the lowest
    brackets is lost: its slice joins the next bracket and takes that bracket's rate."""

    taxable = (Decimal(taxable) / TEN).to_integral_value(rounding=ROUND_FLOOR) * TEN if taxable > 0 else ZERO
    lost = min(sum(1 for amount in high_income if taxable > amount), len(table) - 1)
    if lost:
        table = [(table[lost][0], table[lost][1])] + list(table[lost + 1:])
    tax, floor = ZERO, ZERO
    for top, rate in table:
        if taxable <= floor:
            break
        slice_top = taxable if top is None else min(taxable, top)
        tax += (slice_top - floor) * rate / HUNDRED
        if top is None:
            break
        floor = top
    return money_round(tax)


def compute(line, settings=None, profile=None):
    """Fill a line's gross, insurance, tax and net from its basic, allowances and deductions."""

    settings = settings or rules()
    overtime = getattr(line, "overtime_amount", ZERO) or ZERO  # HG-147
    line.gross = money_round(max(line.basic + line.allowances + overtime - line.absence_deduction - line.other_deductions, ZERO))
    insured, taxed = (profile.insured, profile.taxed) if profile else (True, True)
    base = profile.insured_wage if profile and profile.insured_wage is not None else line.basic
    if insured and base > 0:
        base = min(max(base, settings.insurance_min_wage), settings.insurance_max_wage)
        line.employee_insurance = money_round(base * settings.employee_insurance_percent / HUNDRED)
        line.company_insurance = money_round(base * settings.company_insurance_percent / HUNDRED)
    else:
        line.employee_insurance = line.company_insurance = ZERO
    if taxed:
        taxable = max((line.gross - line.employee_insurance) * 12 - settings.yearly_exemption, ZERO)
        line.income_tax = money_round(yearly_tax(taxable, brackets(settings.tax_brackets), steps(settings.high_income_steps)) / 12)
    else:
        line.income_tax = ZERO
    line.net = money_round(line.gross - line.employee_insurance - line.income_tax)
    return line


@transaction.atomic
def save_rules(data, user, lang="ar"):
    _require(user, lang)
    words = _words(lang)
    settings = rules()
    settings.employee_insurance_percent = _amount(data.get("employee_insurance_percent"), words, settings.employee_insurance_percent)
    settings.company_insurance_percent = _amount(data.get("company_insurance_percent"), words, settings.company_insurance_percent)
    settings.insurance_min_wage = _amount(data.get("insurance_min_wage"), words, settings.insurance_min_wage)
    settings.insurance_max_wage = _amount(data.get("insurance_max_wage"), words, settings.insurance_max_wage)
    settings.yearly_exemption = _amount(data.get("yearly_exemption"), words, settings.yearly_exemption)
    if data.get("tax_brackets") is not None:
        brackets(data.get("tax_brackets"), lang)
        settings.tax_brackets = str(data.get("tax_brackets")).strip()
    if data.get("high_income_steps") is not None:
        steps(data.get("high_income_steps"), lang)
        settings.high_income_steps = str(data.get("high_income_steps")).strip()
    if settings.insurance_max_wage < settings.insurance_min_wage:
        raise ValidationError(words["number"])
    # HG-147: how attendance becomes pay.
    settings.month_days = _whole(data.get("month_days"), words, settings.month_days, low=1, high=31)
    settings.min_days = _whole(data.get("min_days"), words, settings.min_days, low=0, high=31)
    if data.get("overtime_mode") in ("manual", "hourly"):
        settings.overtime_mode = data.get("overtime_mode")
    settings.overtime_multiplier = _amount(data.get("overtime_multiplier"), words, settings.overtime_multiplier)
    settings.day_hours = _amount(data.get("day_hours"), words, settings.day_hours)
    if settings.day_hours <= 0 or settings.day_hours > 24:
        raise ValidationError(words["number"])
    if data.get("leave_mode") in ("paid", "balance"):
        settings.leave_mode = data.get("leave_mode")
    if data.get("project_split") in ("calendar", "attended"):  # HG-148
        settings.project_split = data.get("project_split")
    settings.updated_by = user
    settings.save()
    return settings


@transaction.atomic
def save_salary(employee, data, user, lang="ar"):
    _require(user, lang)
    words = _words(lang)
    profile, _ = SalaryProfile.objects.get_or_create(employee=employee)
    profile.basic = _amount(data.get("basic"), words)
    profile.allowances = _amount(data.get("allowances"), words)
    profile.insured_wage = _amount(data.get("insured_wage"), words, None)
    profile.insured = data.get("insured") in (True, "1", "on")
    profile.taxed = data.get("taxed") in (True, "1", "on")
    profile.save()
    return profile


# ---- the run ----

def month_of(raw, words):
    text = str(raw or "").strip()
    try:
        year, month = (int(part) for part in text.split("-")[:2])
        return date(year, month, 1)
    except (TypeError, ValueError):
        raise ValidationError(words["month"])


def _month_end(first):
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _over_balance(employee, first, today=None):
    """HG-147, «الرصيد السنوي»: the days of this month's approved annual and casual leave beyond the year's balance.

    With ``today``, only this month's leave up to that day counts, the same cut-off as the attendance sheet, so leave
    approved for later in the month never takes an entitled day off the current pay (Codex on #523)."""

    from attendance.models import LeaveRequest, LeaveStatus
    from attendance.services import FROM_BALANCE, schedule_for, working_days

    schedule = schedule_for(employee)
    entitled = schedule.annual_leave_days
    last = _month_end(first) if today is None else min(_month_end(first), today)
    if last < first:
        return 0
    rows = LeaveRequest.objects.filter(employee=employee, kind__in=FROM_BALANCE, status=LeaveStatus.APPROVED, start_date__year=first.year,
                                       start_date__lte=last)
    before = this = 0
    for row in rows:
        if row.end_date < first:
            before += row.days
        elif row.start_date >= first and row.end_date <= last:
            this += row.days
        else:  # Codex on #521: a leave across months counts its working days in each month, so no excess goes unpaid
            if row.start_date < first:
                before += working_days(schedule, row.start_date, first - timedelta(days=1))
            this += working_days(schedule, max(row.start_date, first), min(row.end_date, last))
    return max(before + this - entitled, 0) - max(before - entitled, 0)


def _attendance(employees, first):
    """{employee pk: {attended, absent, leave, overtime_hours}} from the attendance sheet (T11), when that feature is on.

    ``absent`` is what is deducted: absent days and unpaid leave, and (HG-147, «الرصيد السنوي») annual or casual leave
    beyond the yearly balance; ``leave`` the paid leave days."""

    from attendance.services import enabled as attendance_on, month_sheet

    if not attendance_on():
        return {}
    settings = rules()
    # Codex #269: the real day, so days still to come are not absences and a finished month's last day counts.
    today = timezone.localdate()
    sheets = month_sheet(employees, first.year, first.month, today=today)
    result = {}
    for sheet in sheets:
        totals = sheet["totals"]
        extra = _over_balance(sheet["employee"], first, today) if settings.leave_mode == "balance" else 0
        extra = min(extra, totals["leave"] - totals["unpaid"])
        result[sheet["employee"].pk] = {"attended": Decimal(totals["present"]), "absent": Decimal(totals["absent"] + totals["unpaid"] + extra),
                                        "leave": Decimal(totals["leave"] - totals["unpaid"] - extra),
                                        "overtime_hours": (Decimal(totals["over"]) / 60).quantize(Decimal("0.01"))}
    return result


def day_pay(line, settings=None):
    """A day's pay: the month's salary over the company's month days (HG-147; 30 before)."""

    settings = settings or rules()
    return (line.basic + line.allowances) / Decimal(settings.month_days or 30)


def absence_deduction(line, settings=None, counted=True):
    """HG-147: the absent days at a day's pay; or, with «حد أدنى للحضور» and fewer days attended (paid leave included),
    everything but the days attended. ``counted``: the attendance sheet counted the month (else the minimum never applies)."""

    settings = settings or rules()
    day = day_pay(line, settings)
    if counted and settings.min_days and line.attended_days + line.leave_days < settings.min_days:
        return money_round(max(line.basic + line.allowances - day * (line.attended_days + line.leave_days), ZERO))
    return money_round(day * line.absent_days)


def overtime_amount(line, settings=None):
    """HG-147: hours x (a day's pay / the day's hours) x the multiplier, when the company pays overtime by the hour."""

    settings = settings or rules()
    if settings.overtime_mode != "hourly" or not settings.day_hours:
        return line.overtime_amount
    return money_round(line.overtime_hours * day_pay(line, settings) / settings.day_hours * settings.overtime_multiplier)


@transaction.atomic
def prepare(raw_month, user, lang="ar"):
    _require(user, lang)
    words = _words(lang)
    first = month_of(raw_month, words)
    if PayrollRun.objects.filter(month=first).exclude(status=RunStatus.REVERSED).exists():
        raise ValidationError(words["taken"])  # a reversed month is made again, corrected
    profiles = list(SalaryProfile.objects.filter(employee__active=True).select_related("employee").filter(basic__gt=0))
    if not profiles:
        raise ValidationError(words["nobody"])
    run = PayrollRun.objects.create(month=first, created_by=user)
    month = _attendance([profile.employee for profile in profiles], first)
    settings = rules()
    for profile in profiles:
        counted = month.get(profile.employee_id)
        days = counted or {}
        line = PayrollLine(run=run, employee=profile.employee, basic=profile.basic, allowances=profile.allowances,
                           absent_days=days.get("absent", Decimal("0")), attended_days=days.get("attended", Decimal("0")),
                           leave_days=days.get("leave", Decimal("0")), overtime_hours=days.get("overtime_hours", Decimal("0")))
        # The minimum needs the whole month: one still running has days to come, not days missed.
        line.absence_deduction = absence_deduction(line, settings, counted=counted is not None and _month_end(first) < timezone.localdate())
        line.overtime_amount = overtime_amount(line, settings)
        compute(line, settings, profile)
        line.save()
    _audit(user, "prepare_payroll", run, {"month": first.isoformat(), "lines": len(profiles)})
    return run


@transaction.atomic
def change_line(line, data, user, lang="ar"):
    _require(user, lang)
    words = _words(lang)
    run = PayrollRun.objects.select_for_update().get(pk=line.run_id)  # Codex #269: the same lock as post(), so a posted run never changes
    line = PayrollLine.objects.select_related("run", "employee").select_for_update(of=("self",)).get(pk=line.pk)
    if run.status != RunStatus.DRAFT:
        raise ValidationError(words["not_draft"])
    settings = rules()
    before = {field: getattr(line, field) for field in ("absent_days", "overtime_hours", "absence_deduction", "overtime_amount", "basic", "allowances")}
    for field in ("basic", "allowances", "absence_deduction", "other_deductions", "overtime_amount"):
        if field in data:
            setattr(line, field, _amount(data.get(field), words))
    for field in ("absent_days", "overtime_hours"):  # HG-147: the days and hours are edited on the sheet too
        if field in data:
            setattr(line, field, _amount(data.get(field), words))
    # A changed day or hour count recomputes its amount, unless that amount was typed in the same save.
    if line.absent_days != before["absent_days"] and line.absence_deduction == before["absence_deduction"]:
        line.absence_deduction = money_round(day_pay(line, settings) * line.absent_days)
    # Codex on #519: hourly overtime follows its pay basis too, so a changed salary or allowance reprices it.
    basis_changed = any(getattr(line, field) != before[field] for field in ("overtime_hours", "basic", "allowances"))
    if settings.overtime_mode == "hourly" and basis_changed and line.overtime_amount == before["overtime_amount"]:
        line.overtime_amount = overtime_amount(line, settings)
    compute(line, settings, SalaryProfile.objects.filter(employee=line.employee).first())
    line.save()
    return line


def run_totals(run):
    sums = run.lines.aggregate(**{name: Sum(name) for name in AMOUNTS})
    return {name: sums[name] or ZERO for name in AMOUNTS}


def cost_total(date_from=None, date_to=None):
    """The payroll cost (gross + the company's insurance) posted in the window, less the runs reversed in it: what the
    reports add to the expenses (Codex #269), as the ledger books it. Payroll belongs to the main entity."""

    from entities.current import current_entity
    from entities.services import main_entity

    entity = current_entity()
    if entity is not None and entity.pk != main_entity().pk:
        return ZERO
    total = ZERO
    for field, sign in (("posted_on", 1), ("reversed_on", -1)):
        runs = PayrollRun.objects.exclude(status=RunStatus.DRAFT).exclude(**{f"{field}__isnull": True})
        if date_from:
            runs = runs.filter(**{f"{field}__gte": date_from})
        if date_to:
            runs = runs.filter(**{f"{field}__lte": date_to})
        sums = PayrollLine.objects.filter(run__in=runs).aggregate(gross=Sum("gross"), company=Sum("company_insurance"))
        total += sign * ((sums["gross"] or ZERO) + (sums["company"] or ZERO))
    return money_round(total)


def owed(run):
    """What each debt of a posted run comes to, what was paid on it, and what is left."""

    totals = run_totals(run)
    due = {PayTo.NET: totals["net"], PayTo.INSURANCE: totals["employee_insurance"] + totals["company_insurance"], PayTo.TAX: totals["income_tax"]}
    paid = dict(run.payments.filter(cancelled_on__isnull=True).values("pay_to").annotate(n=Sum("amount")).values_list("pay_to", "n"))
    return {key: {"due": due[key], "paid": paid.get(key) or ZERO, "left": money_round(due[key] - (paid.get(key) or ZERO))} for key in due}


@transaction.atomic
def post(run, user, lang="ar", posted_on=None):
    _require(user, lang)
    words = _words(lang)
    run = PayrollRun.objects.select_for_update().get(pk=run.pk)
    if run.status != RunStatus.DRAFT:
        raise ValidationError(words["not_draft"])
    below = run.lines.filter(net__lt=0).select_related("employee").first()
    if below is not None:  # Codex #269: one employee's shortfall would quietly lower what the others are owed
        raise ValidationError(words["net_negative"].format(name=below.employee.name, net=f"{below.net:,.2f}"))
    from closing.services import ensure_period_is_open as ensure_period_open  # a closed month stays closed (HG-011)

    today = timezone.localdate()
    default = min(_month_end(run.month), max(today, run.month))  # the month's end, or today for a month still running
    # Codex #269: a corrected run replaces a reversed one only from that reversal on, so the two never stand together.
    replaced = PayrollRun.objects.filter(month=run.month, status=RunStatus.REVERSED).exclude(pk=run.pk).aggregate(last=Max("reversed_on"))["last"]
    if replaced and default < replaced:
        default = replaced
    day = _day(posted_on, words, default)
    if replaced and day < replaced:
        raise ValidationError(words["before_reversal"].format(day=replaced.isoformat()))
    ensure_period_open(day)
    run.status, run.posted_on = RunStatus.POSTED, day
    run.save(update_fields=["status", "posted_on"])
    from projects.payroll_share import allocate  # HG-148: the month's cost split onto the projects, written once

    allocate(run)
    _audit(user, "post_payroll", run, {"posted_on": day.isoformat(), **{key: str(value) for key, value in run_totals(run).items()}})
    return run


@transaction.atomic
def reverse(run, user, reason, lang="ar", reversed_on=None):
    _require(user, lang)
    words = _words(lang)
    run = PayrollRun.objects.select_for_update().get(pk=run.pk)
    if run.status != RunStatus.POSTED:
        raise ValidationError(words["not_posted"])
    if not str(reason or "").strip():
        raise ValidationError(words["reason"])
    if run.payments.filter(cancelled_on__isnull=True).exists():
        raise ValidationError(words["paid"])
    from closing.services import ensure_period_is_open as ensure_period_open

    day = _day(reversed_on, words, timezone.localdate())
    if day < run.posted_on:
        raise ValidationError(words["before"])
    last_cancel = run.payments.aggregate(last=Max("cancelled_on"))["last"]
    if last_cancel and day < last_cancel:  # Codex #269: the debt stays while a payment still stands against it
        raise ValidationError(words["before_cancel"])
    ensure_period_open(day)
    run.status, run.reversed_on, run.reversal_reason = RunStatus.REVERSED, day, str(reason).strip()[:255]
    run.save(update_fields=["status", "reversed_on", "reversal_reason"])
    _audit(user, "reverse_payroll", run, {"reversed_on": day.isoformat(), "reason": run.reversal_reason})
    return run


@transaction.atomic
def pay(run, pay_to, cashbox, raw_amount, user, lang="ar", paid_on=None):
    """Pay part or all of one debt of a posted run out of ``cashbox`` (also needs cashboxes.move_cash)."""

    from cashboxes.models import CashboxOperationType
    from cashboxes.services import create_cashbox_operation

    _require(user, lang)
    words = _words(lang)
    run = PayrollRun.objects.select_for_update().get(pk=run.pk)
    if run.status != RunStatus.POSTED:
        raise ValidationError(words["not_posted"])
    if pay_to not in PayTo.values:
        raise ValidationError(words["number"])
    from entities.services import main_entity

    if cashbox.entity_id and cashbox.entity_id != main_entity().pk:
        raise ValidationError(words["entity"])  # Codex #269: the debts are the main entity's, so is the money that settles them
    left = owed(run)[pay_to]["left"]
    amount = _amount(raw_amount, words, left)
    if amount <= 0:
        raise ValidationError(words["zero"])
    if amount > left:
        raise ValidationError(words["more"].format(left=f"{left:,.2f}"))
    day = _day(paid_on, words, timezone.localdate())
    if day < run.posted_on:
        raise ValidationError(words["before"])
    last_cancel = run.payments.filter(pay_to=pay_to, cancelled_on__isnull=False).aggregate(last=Max("cancelled_on"))["last"]
    if last_cancel and day < last_cancel:  # Codex #269: the debt a cancellation frees is free only from that day on
        raise ValidationError(words["before_cancel"])
    number = PayrollPayment.objects.filter(run=run).count() + 1
    label = {"net": "صافي المرتبات", "insurance": "التأمينات الاجتماعية", "tax": "ضريبة كسب العمل"}[pay_to]
    operation = create_cashbox_operation(f"PAY-{run.month:%Y%m}-{run.pk}-{number}", day, CashboxOperationType.PAYROLL, amount,
                                         f"{label} — {run.month:%Y-%m}", user, source_cashbox=cashbox)
    return PayrollPayment.objects.create(run=run, pay_to=pay_to, operation=operation, amount=amount, paid_on=day, created_by=user)


@transaction.atomic
def cancel_payment(payment, user, reason, lang="ar", cancelled_on=None):
    from cashboxes.services import cancel_cashbox_operation

    _require(user, lang)
    words = _words(lang)
    payment = PayrollPayment.objects.select_for_update().get(pk=payment.pk)
    if payment.cancelled_on is not None:
        raise ValidationError(words["cancelled"])
    if not str(reason or "").strip():
        raise ValidationError(words["reason"])
    day = _day(cancelled_on, words, timezone.localdate())
    if day < payment.paid_on:
        raise ValidationError(words["before_paid"])  # Codex #269: never back before the money left
    cancel_cashbox_operation(payment.operation_id, day, str(reason).strip(), user)
    payment.cancelled_on = day
    payment.save(update_fields=["cancelled_on"])
    return payment
