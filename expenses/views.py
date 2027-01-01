import re
from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from cashboxes.models import Cashbox
from approvals.gate import held
from permissions.decorators import require_permission
from permissions.services import user_has_permission

from .forms import ExpenseBatchForm, ExpenseCancelForm, ExpenseCategoryForm, ExpenseForm, ExpenseLineForm
from .models import Expense, ExpenseCategory
from .services import RECORD_PERMISSION, VIEW_PERMISSION, cancel_expense, record_expense
from entities import scope as entity_scope
from config.paging import page_of


STRINGS = {
    "ar": {
        "page_title": "المصروفات",
        "title": "المصروفات",
        "intro": "كل جنيه بيخرج على تشغيل شغلك: إيجار ومرتبات وكهرباء وغيرها. بيتخصم من الخزنة وبيتطرح من الربح.",
        "new": "تسجيل مصروف",
        "many": "أكتر من مصروف",
        "many_title": "تسجيل أكتر من مصروف",
        "many_intro": "اختار التاريخ والخزنة مرة واحدة، واكتب المصروف. لو عندك مصروف تاني، اضغط «+ مصروف جديد» وهيظهر لك سطر تحته. لو سطر فيه مشكلة مفيش حاجة بتتسجل.",
        "line": "السطر",
        "add_line": "+ مصروف جديد",
        "remove_line": "حذف السطر",
        "lines_total": "إجمالي السطور",
        "many_saved": "تم تسجيل {n} مصروفات وخصمها من الخزنة.",
        "many_empty": "اكتب مصروف واحد على الأقل.",
        "many_line_error": "السطر {n}: {error}",
        "project": "المشروع",
        "all_projects": "كل المشروعات",
        "by_project": "المصروفات حسب المشروع",
        "no_project": "من غير مشروع",
        "categories": "بنود المصروفات",
        "search": "بحث",
        "filter": "تطبيق",
        "all_categories": "كل البنود",
        "all_cashboxes": "كل الخزن",
        "from": "من",
        "to": "إلى",
        "total": "إجمالي المصروفات",
        "count": "عدد المصروفات",
        "top": "أكبر بند",
        "empty": "مفيش مصروفات مطابقة.",
        "number": "الرقم",
        "date": "التاريخ",
        "category": "البند",
        "cashbox": "الخزنة",
        "payee": "المستفيد",
        "description": "البيان",
        "amount": "المبلغ",
        "status": "الحالة",
        "posted": "نهائي",  # UX Wave 2: the pill's plain word (label only)
        "cancelled": "ملغي",
        "cancel": "إلغاء",
        "cancel_reason": "سبب الإلغاء",
        "saved": "تم تسجيل المصروف وخصمه من الخزنة.",
        "linked": "واتحسب من تكلفة المشروع {project}.",
        "cancelled_ok": "تم إلغاء المصروف ورجوع المبلغ للخزنة.",
        "custody_title": "العُهد",
        "custody_intro": "مستخدم العهدة بيشوف صفحة المصروفات بس، وبيصرف من خزنة عهدته بس، ومايقدرش يلغي مصروف. ولو عايز مستخدم يشتغل بشاشاته زي دور بس على خزنة أو أكتر، حدّده من شاشة الخزنة نفسها (تعديل الخزنة ← مين بيستخدمها). ادّيله دور فيه «عرض المصروفات» و«تسجيل المصروفات» و«تسجيل حركة خزنة فعلية» (المصروف بيطلع من الخزنة)؛ باقي صفحات الخزن مقفولة عليه.",
        "custody_user": "المستخدم",
        "custody_cashbox": "خزنة العهدة",
        "custody_balance": "رصيد العهدة",
        "custody_give": "ادّي عهدة",
        "custody_take_back": "شيل العهدة",
        "custody_given": "تم تسليم العهدة.",
        "custody_taken_back": "تم شيل العهدة.",
        "custody_none": "مفيش حد معاه عهدة لسه.",
        "custody_mine": "عهدتك",
        "custody_linked": "ناس محددة بخزن من شاشة الخزنة:",
        "recorded_by": "سجّله",
        "all_users": "كل المستخدمين",
        "back": "العودة للمصروفات",
        "save": "حفظ وخصم من الخزنة",
        "by_category": "المصروفات حسب البند",
        "add_category": "إضافة بند",
        "category_saved": "تم إضافة البند.",
        "active": "نشط",
        "inactive": "موقوف",
        "deactivate": "إيقاف",
        "activate": "تفعيل",
        "category_toggled": "تم تحديث البند.",
        "cash_note": "المبلغ هيتخصم من الخزنة فورًا. لو الخزنة مفيهاش رصيد كفاية المصروف مش هيتسجل.",
    },
    "en": {
        "page_title": "Expenses",
        "title": "Expenses",
        "intro": "Every pound spent running the business: rent, salaries, utilities and more. Paid out of a cashbox and taken off profit.",
        "new": "Record expense",
        "many": "Several expenses",
        "many_title": "Record several expenses",
        "many_intro": "Pick the date and the cashbox once, then type the expense. Need another? Use \"+ New expense\" and a new line appears under it. If one line has a problem, nothing is recorded.",
        "line": "Line",
        "add_line": "+ New expense",
        "remove_line": "Remove line",
        "lines_total": "Total of the lines",
        "many_saved": "{n} expenses recorded and taken from the cashbox.",
        "many_empty": "Type at least one expense.",
        "many_line_error": "Line {n}: {error}",
        "project": "Project",
        "all_projects": "All projects",
        "by_project": "Expenses by project",
        "no_project": "No project",
        "categories": "Expense categories",
        "search": "Search",
        "filter": "Apply",
        "all_categories": "All categories",
        "all_cashboxes": "All cashboxes",
        "from": "From",
        "to": "To",
        "total": "Total expenses",
        "count": "Number of expenses",
        "top": "Largest category",
        "empty": "No matching expenses.",
        "number": "Number",
        "date": "Date",
        "category": "Category",
        "cashbox": "Cashbox",
        "payee": "Paid to",
        "description": "Description",
        "amount": "Amount",
        "status": "Status",
        "posted": "Posted",
        "cancelled": "Cancelled",
        "cancel": "Cancel",
        "cancel_reason": "Cancellation reason",
        "saved": "Expense recorded and paid out of the cashbox.",
        "linked": "It now counts in the cost of project {project}.",
        "cancelled_ok": "Expense cancelled; the amount is back in the cashbox.",
        "custody_title": "Custodies",
        "custody_intro": "A custody user sees the expenses register only, pays from their custody cashbox only and cannot cancel an expense. To keep a user's screens but limit them to one or more cashboxes, set it on the cashbox itself (edit the cashbox, «who uses it»). Give them a role with «View expenses», «Record expenses» and «Record real cash movement» (an expense leaves a cashbox); every other cashbox screen stays closed to them.",
        "custody_user": "User",
        "custody_cashbox": "Custody cashbox",
        "custody_balance": "Custody balance",
        "custody_give": "Give a custody",
        "custody_take_back": "Take it back",
        "custody_given": "Custody given.",
        "custody_taken_back": "Custody taken back.",
        "custody_none": "Nobody keeps a custody yet.",
        "custody_mine": "Your custody",
        "custody_linked": "People limited to cashboxes from the cashbox screen:",
        "recorded_by": "Recorded by",
        "all_users": "All users",
        "back": "Back to expenses",
        "save": "Save and pay out",
        "by_category": "Expenses by category",
        "add_category": "Add category",
        "category_saved": "Category added.",
        "active": "Active",
        "inactive": "Inactive",
        "deactivate": "Deactivate",
        "activate": "Activate",
        "category_toggled": "Category updated.",
        "cash_note": "The amount leaves the cashbox immediately. If the cashbox does not hold enough, the expense is refused.",
    },
}


def _lang(request):
    return "en" if request.GET.get("lang") == "en" or request.POST.get("lang") == "en" else "ar"


def _context(request, **extra):
    lang = _lang(request)
    context = {
        "lang": lang,
        "dir": "ltr" if lang == "en" else "rtl",
        "words": STRINGS[lang],
        "section": "expenses",
        "page_title": STRINGS[lang]["page_title"],
    }
    context.update(extra)
    return context


def _date(raw):
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _errors(exc):
    return "; ".join(getattr(exc, "messages", None) or [str(exc)])


@require_permission(VIEW_PERMISSION)
def expense_list(request):
    lang = _lang(request)
    query = request.GET.get("q", "").strip()
    date_from_raw = request.GET.get("date_from", "").strip()
    date_to_raw = request.GET.get("date_to", "").strip()
    category_id = request.GET.get("category", "").strip()
    cashbox_id = request.GET.get("cashbox", "").strip()
    date_from, date_to = _date(date_from_raw), _date(date_to_raw)

    queryset = entity_scope.scope(Expense.objects.select_related("category", "cashbox", "cashbox_operation", "created_by"), entity_scope.EXPENSE)
    from cashboxes.services import get_cashbox_balance

    from .custody import custody_of, fence_of

    from cashboxes.access import allowed_cashbox_ids

    custody = custody_of(request.user)
    limited = allowed_cashbox_ids(request.user)  # HG-154: the custody's cashbox, or the cashboxes the user is linked to
    if limited is not None:  # a limited user sees the expenses of their cashboxes only
        queryset = queryset.filter(cashbox_id__in=limited)
    recorder_id = request.GET.get("recorder", "").strip() if limited is None else ""
    if recorder_id.isdigit():  # the owner's review: who recorded it
        queryset = queryset.filter(created_by_id=recorder_id)
    else:
        recorder_id = ""
    if query:
        queryset = queryset.filter(
            Q(expense_number__icontains=query) | Q(description__icontains=query) | Q(payee__icontains=query)
        )
    if date_from:
        queryset = queryset.filter(expense_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(expense_date__lte=date_to)
    if category_id.isdigit():
        queryset = queryset.filter(category_id=category_id)
    else:
        category_id = ""
    if cashbox_id.isdigit():
        queryset = queryset.filter(cashbox_id=cashbox_id)
    else:
        cashbox_id = ""
    projects = _projects_for_filter(request.user) if limited is None else []  # the register by project: whoever may see projects, never a limited user
    project_id = request.GET.get("project", "").strip() if projects else ""
    if project_id.isdigit() and any(str(project.pk) == project_id for project in projects):
        queryset = queryset.filter(project_link__project_id=project_id)
    else:
        project_id = ""

    posted = queryset.filter(cashbox_operation__status="posted")
    total = posted.aggregate(total=Sum("amount"))["total"] or 0
    by_category = [
        {
            "label": (row["category__name_en"] or row["category__name_ar"]) if lang == "en" else row["category__name_ar"],
            "total": row["total"],
            "count": row["count"],
        }
        for row in posted.values("category__name_ar", "category__name_en")
        .annotate(total=Sum("amount"), count=Count("id"))
        .order_by("-total")
    ]
    by_project = []
    if projects:  # a link is one expense to one project; what has none is «من غير مشروع»
        by_project = [
            {"label": (f"{row['project_link__project__code']} · {row['project_link__project__name']}" if row["project_link__project__code"] else STRINGS[lang]["no_project"]),
             "total": row["total"], "count": row["count"]}
            for row in posted.values("project_link__project__code", "project_link__project__name").annotate(total=Sum("amount"), count=Count("id")).order_by("-total")
        ]
    # SH-03: the dashboard and the profit report count bank fees and payroll cost as expenses (expense_total); this register
    # lists Expense rows only. The two amounts are read here for one note, never added to the total above.
    from payroll.services import cost_total

    from .services import bank_fee_total

    page = page_of(request, queryset)
    return render(
        request,
        "expenses/list.html",
        _context(
            request,
            page=page,
            query=query,
            date_from=date_from_raw,
            date_to=date_to_raw,
            category_id=category_id,
            cashbox_id=cashbox_id,
            filter_count=sum(1 for value in (query, date_from_raw, date_to_raw, category_id, cashbox_id, recorder_id, project_id) if value),  # UX Wave 2
            projects=projects,
            project_id=project_id,
            by_project=by_project,
            categories=ExpenseCategory.objects.all(),
            cashboxes=entity_scope.cashboxes(Cashbox.objects).filter(active=True),  # already narrowed to a limited user's cashboxes (entities.scope)
            total=total,
            # company-wide figures: never for a custody user
            outside_bank_fees=bank_fee_total(date_from, date_to) if limited is None and not project_id else 0,  # company-wide: not per project
            outside_payroll=cost_total(date_from, date_to) if limited is None and not project_id else 0,
            custody=custody,
            custody_balance=get_cashbox_balance(custody.cashbox) if custody is not None else None,
            recorder_id=recorder_id,
            recorders=_recorders() if limited is None else [],
            can_cancel=fence_of(request.user) is None and user_has_permission(request.user, RECORD_PERMISSION),  # a user limited by cashbox links keeps the cancel their role gives them
            can_manage_custody=_may_manage_custody(request.user),
            posted_count=posted.count(),
            by_category=by_category,
            top_category=by_category[0] if by_category else None,
            can_record=user_has_permission(request.user, RECORD_PERMISSION),
        ),
    )


def _projects_for_filter(user):
    """The projects to filter the register by (closed ones too: their history stays searchable). None when projects are off or not theirs to see."""

    from projects.access import can_view  # the projects' own rule: the site engineer's permission or the office's sales view
    from settings_core.module_gate import closed_module

    if closed_module("/projects/") is not None or not can_view(user):
        return []
    from projects.models import Project

    return list(Project.objects.order_by("code"))


def _recorders():
    from django.contrib.auth import get_user_model

    return get_user_model().objects.filter(created_expenses__isnull=False).distinct().order_by("username")


def _may_manage_custody(user):
    """HG-155: the owner, and whoever manages cashboxes (the manager), give and take back a custody; it was the owner alone (HG-144)."""

    from sales.short_sales import is_owner

    return is_owner(user) or user_has_permission(user, "cashboxes.manage_cashboxes")


def custody_page(request):
    """The owner or the manager gives a user a custody cashbox or takes it back (expenses.custody)."""

    from django.contrib.auth import get_user_model

    from cashboxes.services import get_cashbox_balance

    from . import custody as custody_rules
    from .models import ExpenseCustody

    from sales.short_sales import is_owner

    lang = _lang(request)
    if not _may_manage_custody(request.user):
        raise PermissionDenied
    cashboxes = entity_scope.cashboxes(Cashbox.objects).filter(active=True)
    users = get_user_model().objects.filter(is_active=True, is_superuser=False, expense_custody__isnull=True).order_by("username")
    if not is_owner(request.user):  # HG-155: a manager picks from the people under them (not themselves, not another manager)
        users = users.exclude(pk=request.user.pk).exclude(pk__in=[u.pk for u in users if user_has_permission(u, "cashboxes.manage_cashboxes")])
    if request.method == "POST":
        try:
            if request.POST.get("do") == "take_back":
                custody_rules.take_back(get_object_or_404(ExpenseCustody, pk=request.POST.get("custody", "")).pk, request.user, lang)
                messages.success(request, STRINGS[lang]["custody_taken_back"])
            else:
                user = get_object_or_404(users, pk=request.POST.get("user", "") or 0)
                cashbox = get_object_or_404(cashboxes, pk=request.POST.get("cashbox", "") or 0)  # another entity's cashbox is a 404
                custody_rules.give(user, cashbox, request.user, lang)
                messages.success(request, STRINGS[lang]["custody_given"])
        except ValidationError as exc:
            messages.error(request, _errors(exc))
        return redirect(f"/expenses/custody/?lang={lang}")
    rows = [(row, get_cashbox_balance(row.cashbox)) for row in ExpenseCustody.objects.select_related("user", "cashbox").order_by("user__username")]
    from cashboxes.models import CashboxUser

    by_user = {}
    for link in CashboxUser.objects.select_related("user", "cashbox").order_by("user__username", "cashbox__cashbox_code"):  # HG-154: limited from the cashbox screen
        by_user.setdefault(link.user, []).append(str(link.cashbox))
    linked = [(person, "، ".join(boxes)) for person, boxes in by_user.items()]
    return render(request, "expenses/custody.html", _context(request, rows=rows, users=users, cashboxes=cashboxes, linked=linked))


#: What the project page's «اربط مصروف متسجل» needs (projects.views.MANAGE): linking a cost is a projects act, whoever records the expense.
LINK_PROJECT_PERMISSION = "sales.create_sales_invoice"


def _may_link_project(user):
    from settings_core.module_gate import closed_module

    return closed_module("/projects/") is None and user_has_permission(user, LINK_PROJECT_PERMISSION)


class _LineRefused(Exception):
    """One line of «أكتر من مصروف» was refused: the whole batch is rolled back."""

    def __init__(self, number, reason):
        super().__init__(reason)
        self.number, self.reason = number, reason


def _expense_create_many(request):
    """«أكتر من مصروف»: several expenses from one screen, each recorded by the same service as a single one, all in one transaction.
    It lives on /expenses/new/ (``?many=1``) so the custody fence and every permission check are exactly the single screen's."""

    from django.forms import formset_factory

    from cashboxes.access import allowed_cashbox_ids

    lang = _lang(request)
    link_project = _may_link_project(request.user)
    header = ExpenseBatchForm(request.POST or None, lang=lang)
    limited = allowed_cashbox_ids(request.user)
    if limited is not None:  # their cashboxes only (the service refuses any other too)
        header.fields["cashbox"].queryset = Cashbox.objects.filter(pk__in=limited)
        if len(limited) == 1:
            header.fields["cashbox"].initial = next(iter(limited))
    lines = formset_factory(ExpenseLineForm, extra=1, max_num=30, validate_max=True)(
        request.POST or None, prefix="lines", form_kwargs={"lang": lang, "link_project": link_project})
    words = STRINGS[lang]
    if request.method == "POST" and header.is_valid() and lines.is_valid():
        filled = [(number, form.cleaned_data) for number, form in enumerate(lines.forms, start=1) if form.has_changed() and form.cleaned_data]  # the number is the line as the user sees it, empty ones counted
        if not filled:
            header.add_error(None, words["many_empty"])
        else:
            try:
                with transaction.atomic():  # every line or none
                    for number, line in filled:
                        line = dict(line)
                        project, heading = line.pop("project", None), line.pop("project_heading", "")
                        try:
                            expense = record_expense(user=request.user, expense_date=header.cleaned_data["expense_date"],
                                                     cashbox=header.cleaned_data["cashbox"], **line)
                            if project is not None:
                                from projects.services import link_expense

                                link_expense(project, expense, request.user, lang, heading=heading)
                        except (ValidationError, PermissionDenied) as exc:
                            raise _LineRefused(number, _errors(exc))
            except _LineRefused as refused:
                header.add_error(None, words["many_line_error"].format(n=refused.number, error=refused.reason))
            else:
                messages.success(request, words["many_saved"].format(n=len(filled)))
                return redirect(_after_record_url(request.user, lang))
    return render(request, "expenses/form_many.html", _context(request, form=header, lines=lines, title=words["many_title"], link_project=link_project))


def _after_record_url(user, lang):
    """Where a saved expense leads. The register needs «عرض المصروفات»; a user who may only record (a site keeper whose role has
    the entry and not the register) gets a fresh entry form instead of a 403 on the page they were just sent to."""

    if user_has_permission(user, VIEW_PERMISSION):
        return f"/expenses/?lang={lang}"
    return f"/expenses/new/?lang={lang}"


@require_permission(RECORD_PERMISSION)
def expense_create(request):
    if request.GET.get("many") == "1" or request.POST.get("many") == "1":
        return _expense_create_many(request)
    lang = _lang(request)
    form = ExpenseForm(request.POST or None, lang=lang, link_project=_may_link_project(request.user))
    from cashboxes.access import allowed_cashbox_ids

    limited = allowed_cashbox_ids(request.user)
    if limited is not None:  # their cashboxes only (the service refuses any other too)
        form.fields["cashbox"].queryset = Cashbox.objects.filter(pk__in=limited)
        if len(limited) == 1:
            form.fields["cashbox"].initial = next(iter(limited))
    if request.method == "POST" and form.is_valid():
        data = dict(form.cleaned_data)
        project, heading = data.pop("project", None), data.pop("project_heading", "")
        try:
            with transaction.atomic():  # the expense and its project link are both made or neither: a refused link leaves no expense behind
                expense = record_expense(user=request.user, **data)
                if project is not None:
                    from projects.services import link_expense

                    link_expense(project, expense, request.user, lang, heading=heading)
        except (ValidationError, PermissionDenied) as exc:
            form.add_error(None, _errors(exc))
        else:
            messages.success(request, STRINGS[lang]["saved"])
            if project is not None:
                messages.success(request, STRINGS[lang]["linked"].format(project=f"{project.code} · {project.name}"))
            return redirect(_after_record_url(request.user, lang))
    return render(request, "expenses/form.html", _context(request, form=form, title=STRINGS[lang]["new"]))


@require_permission(RECORD_PERMISSION)
def expense_cancel(request, pk):
    lang = _lang(request)
    if request.method != "POST":
        return redirect(f"/expenses/?lang={lang}")
    from .custody import check_may_cancel

    check_may_cancel(request.user, lang)  # before any approval request: an approved one would run in their name
    expense = entity_scope.get_or_404(Expense, entity_scope.EXPENSE, pk=pk)
    form = ExpenseCancelForm(request.POST)
    if form.is_valid() and held(request, "expenses.cancel", pk, {"reversal_date": timezone.localdate(), "reason": form.cleaned_data["reason"]},
                                expense.expense_number):  # FB-27
        return redirect(f"/expenses/?lang={lang}")
    if form.is_valid():
        try:
            cancel_expense(pk, reversal_date=timezone.localdate(), reason=form.cleaned_data["reason"], user=request.user)
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, _errors(exc))
        else:
            messages.success(request, STRINGS[lang]["cancelled_ok"])
    else:
        messages.error(request, STRINGS[lang]["cancel_reason"])
    return redirect(f"/expenses/?lang={lang}")


def _category_code(name):
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "category"
    code, counter = base[:30], 1
    while ExpenseCategory.objects.filter(code=code).exists():
        counter += 1
        code = f"{base[:26]}_{counter}"
    return code


@require_permission(VIEW_PERMISSION)
def category_list(request):
    lang = _lang(request)
    can_record = user_has_permission(request.user, RECORD_PERMISSION)
    form = ExpenseCategoryForm(request.POST or None, lang=lang)
    if request.method == "POST":
        if not can_record:
            raise PermissionDenied(f"Managing categories needs {RECORD_PERMISSION}.")
        if form.is_valid():
            name_ar = form.cleaned_data["name_ar"]
            name_en = form.cleaned_data["name_en"].strip()
            ExpenseCategory.objects.create(code=_category_code(name_en or f"custom {ExpenseCategory.objects.count() + 1}"), name_ar=name_ar, name_en=name_en)
            messages.success(request, STRINGS[lang]["category_saved"])
            return redirect(f"/expenses/categories/?lang={lang}")
    rows = ExpenseCategory.objects.all()
    return render(
        request,
        "expenses/categories.html",
        _context(request, rows=rows, form=form, can_record=can_record, title=STRINGS[lang]["categories"]),
    )


@require_permission(RECORD_PERMISSION)
def category_toggle(request, pk):
    lang = _lang(request)
    if request.method == "POST":
        category = get_object_or_404(ExpenseCategory, pk=pk)
        category.active = not category.active
        category.save(update_fields=["active"])
        messages.success(request, STRINGS[lang]["category_toggled"])
    return redirect(f"/expenses/categories/?lang={lang}")


@require_permission(RECORD_PERMISSION)
def category_quick_create(request):
    """FB-TYPES: "+ new category" from inside the expense form; an existing name is reused, not doubled."""

    from django.http import JsonResponse

    name = (request.POST.get("name") or "").strip()[:120]
    if request.method != "POST" or not name:
        return JsonResponse({"ok": False, "error": "اكتب اسم البند." if _lang(request) == "ar" else "Enter the category's name."}, status=400)
    lang = _lang(request)
    category = ExpenseCategory.objects.filter(name_ar__iexact=name).first() or ExpenseCategory.objects.filter(name_en__iexact=name).first()
    if category is None:
        category = ExpenseCategory.objects.create(code=_category_code(f"custom {ExpenseCategory.objects.count() + 1}"), name_ar=name, name_en="")
    elif not category.active:
        category.active = True
        category.save(update_fields=["active"])
    return JsonResponse({"ok": True, "id": category.pk, "label": category.label(lang)})
