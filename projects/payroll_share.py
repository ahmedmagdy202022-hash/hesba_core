"""HG-148: payroll on projects — who works where, and each posted month's salary cost split onto the projects.

* An employee's project is a history (``EmployeeAssignment``): a transfer is a new row from its day; a row with no project
  brings them back to the head office. Days with no project stay company overhead.
* When a payroll run is posted, each line's cost — gross + the company's insurance, the figure the ledger books — is split
  over the month by the company's rule (``PayrollSettings.project_split``): calendar days, or the days attended (a month
  with none attended falls back to calendar days). The split is written then (``PayrollProjectShare``), so a later
  assignment, rule or attendance change never rewrites a posted month. A reversed run's shares stop counting.
* Payroll belongs to the main entity: another entity never sees the share (as ``payroll.services.cost_total``).
* An assignment cannot be added or removed in or before a month whose payroll is posted.
"""

from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum

from config.money import allocate_proportionally, money_round

from .models import EmployeeAssignment, PayrollProjectShare, Project, ProjectStatus

ZERO = Decimal("0")

MESSAGES = {
    "ar": {"date": "اكتب تاريخ صحيح.", "employee": "اختار الموظف.", "project": "المشروع ده مش متاح.",
           "locked": "مرتبات شهر {month} اترحلت؛ مينفعش تغيير مشروع الموظف في الشهر ده أو قبله. اعكس كشف الشهر الأول لو لازم."},
    "en": {"date": "Enter a valid date.", "employee": "Choose the employee.", "project": "That project is not available.",
           "locked": "Payroll for {month} is posted; an employee's project cannot change in or before that month. Reverse that month's run first if you must."},
}


def _words(lang):
    return MESSAGES["en" if lang == "en" else "ar"]


def _require(user):
    from payroll.services import can_manage

    if not can_manage(user):
        raise PermissionDenied("Assigning employees to projects needs payroll (cashboxes.record_expenses).")


def _locked_through(day):
    """The latest posted payroll month on or after ``day``'s month, if any."""

    from payroll.models import PayrollRun, RunStatus

    return PayrollRun.objects.filter(status=RunStatus.POSTED, month__gte=day.replace(day=1)).order_by("-month").values_list("month", flat=True).first()


def _check_open(day, words):
    month = _locked_through(day)
    if month is not None:
        raise ValidationError(words["locked"].format(month=month.strftime("%Y-%m")))


@transaction.atomic
def assign(employee, project, from_date, user, lang="ar"):
    _require(user)
    words = _words(lang)
    if employee is None:
        raise ValidationError(words["employee"])
    if not isinstance(from_date, date):
        try:
            from_date = date.fromisoformat(str(from_date or "").strip())
        except ValueError:
            raise ValidationError(words["date"])
    if project is not None and project.status in (ProjectStatus.DONE, ProjectStatus.CANCELLED):
        raise ValidationError(words["project"])
    _check_open(from_date, words)
    row, _ = EmployeeAssignment.objects.update_or_create(employee=employee, from_date=from_date, defaults={"project": project, "created_by": user})
    return row


@transaction.atomic
def remove(assignment, user, lang="ar"):
    _require(user)
    _check_open(assignment.from_date, _words(lang))
    assignment.delete()


def current_project(employee, day):
    row = EmployeeAssignment.objects.filter(employee=employee, from_date__lte=day).order_by("-from_date", "-pk").first()
    return row.project if row else None


def segments(employee, first, last):
    """[(project or None, start, end)] covering ``first``..``last`` day by day, in order."""

    rows = list(EmployeeAssignment.objects.filter(employee=employee, from_date__lte=last).select_related("project").order_by("from_date", "pk"))
    before = [row for row in rows if row.from_date <= first]
    inside = [row for row in rows if row.from_date > first]
    current = before[-1].project if before else None
    result, start = [], first
    for row in inside:
        result.append((current, start, row.from_date - timedelta(days=1)))
        current, start = row.project, row.from_date
    result.append((current, start, last))
    return [(project, start, end) for project, start, end in result if start <= end]


def _attended(employee, first):
    """{day: True} for the days attended in the month (present or late), from the attendance sheet."""

    from attendance.services import enabled as attendance_on, month_sheet

    if not attendance_on():
        return set()
    sheets = month_sheet([employee], first.year, first.month)
    return {row["date"] for sheet in sheets for row in sheet["days"] if row["state"] in ("present", "late")}


def split(line, mode):
    """{project: (days, amount)} for one payroll line; the amounts add up to the line's cost over its projects' days."""

    first = line.run.month
    last = first.replace(day=monthrange(first.year, first.month)[1])
    parts = segments(line.employee, first, last)
    if not any(project for project, _, _ in parts):
        return {}
    cost = money_round(Decimal(line.gross) + Decimal(line.company_insurance))
    weights = [(project, Decimal((end - start).days + 1)) for project, start, end in parts]
    if mode == "attended":
        days = _attended(line.employee, first)
        attended = [(project, Decimal(sum(1 for day in days if start <= day <= end))) for project, start, end in parts]
        if sum(weight for _, weight in attended) > 0:
            weights = attended
    weights = [(project, weight) for project, weight in weights if weight > 0]  # the remainder never lands on a day-less part
    if cost <= 0 or not weights:
        return {}
    # Codex on #520: each part is capped at what is left, so a small cost never leaves a negative last share.
    amounts = allocate_proportionally(cost, [weight for _, weight in weights])
    shares = defaultdict(lambda: [ZERO, ZERO])
    for (project, weight), amount in zip(weights, amounts):
        if project is not None:
            shares[project][0] += weight
            shares[project][1] += amount
    return {project: (days, money_round(amount)) for project, (days, amount) in shares.items()}


def allocate(run):
    """Write the posted run's project shares (called by ``payroll.services.post``, inside its transaction)."""

    from payroll.services import rules

    mode = getattr(rules(), "project_split", "calendar")
    PayrollProjectShare.objects.filter(line__run=run).delete()
    for line in run.lines.select_related("employee", "run"):
        for project, (days, amount) in split(line, mode).items():
            PayrollProjectShare.objects.create(line=line, project=project, days=days, amount=amount)


def _main_entity_here():
    from entities.current import current_entity
    from entities.services import main_entity

    entity = current_entity()
    return entity is None or entity.pk == main_entity().pk


def project_payroll(project):
    """The project's share of posted payroll (reversed runs left out); none outside the main entity."""

    from payroll.models import RunStatus

    if not _main_entity_here():
        return money_round(ZERO)
    total = PayrollProjectShare.objects.filter(project=project, line__run__status=RunStatus.POSTED).aggregate(total=Sum("amount"))["total"]
    return money_round(total or ZERO)


def project_shares(project):
    """The posted months' shares by employee, newest month first (for the project page)."""

    from payroll.models import RunStatus

    if not _main_entity_here():
        return []
    return list(PayrollProjectShare.objects.filter(project=project, line__run__status=RunStatus.POSTED)
                .select_related("line__employee", "line__run").order_by("-line__run__month", "line__employee__name"))


def board():
    """Every active employee with the project they are on today and their history."""

    from django.utils import timezone

    from staff.models import Employee

    today = timezone.localdate()
    rows = []
    history = defaultdict(list)
    for row in EmployeeAssignment.objects.select_related("project", "created_by").order_by("-from_date", "-pk"):
        history[row.employee_id].append(row)
    for employee in Employee.objects.filter(active=True).order_by("name"):
        now = next((row for row in history[employee.pk] if row.from_date <= today), None)
        rows.append({"employee": employee, "project": now.project if now else None, "history": history[employee.pk]})
    return rows


def projects_to_choose():
    return Project.objects.exclude(status__in=(ProjectStatus.DONE, ProjectStatus.CANCELLED)).order_by("name")
