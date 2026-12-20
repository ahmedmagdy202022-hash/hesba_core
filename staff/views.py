"""STAFF-001 screens: the team list (with a quick add) and one employee's page."""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from permissions.decorators import require_any_permission, require_permission
from permissions.services import user_has_permission

from .models import Employee
from .services import save_employee


VIEW, MANAGE = "master_data.view_master_data", "master_data.manage_parties"
# AUDIT-2: the staff list is for the owner, the manager and the accountant.
from reports.navigation import STAFF_AUDIENCE  # noqa: E402
WORDS = {
    "ar": {
        "page_title": "الموظفون", "title": "الموظفون والفنيون", "intro": "الناس اللي بيشتغلوا معاك وبيخدموا العملاء. تقدر تربط الموظف بالمواعيد وتشوف أداءه وعمولته.",
        "new": "موظف جديد", "name": "الاسم", "title_field": "الوظيفة", "title_hint": "مثلاً: فني صيانة، دكتور، مصفف", "phone": "الموبايل",
        "commission": "نسبة العمولة %", "commission_hint": "من المبيعات النهائية للشغل اللي خلّصه (للتقرير بس؛ الصرف بيتسجل كمصروف).",
        "user": "حساب الدخول (اختياري)", "none": "— من غير حساب —", "active": "نشط", "notes": "ملاحظات", "save": "حفظ", "code": "الكود",
        "status": "الحالة", "on": "نشط", "off": "موقوف", "empty": "لسه مفيش موظفين.", "saved": "اتحفظ الموظف {name}.", "back": "الموظفون", "view_only": "إضافة الموظفين وتعديلهم لصاحب الصلاحية بس.",
        "search": "دوّر بالاسم أو الوظيفة أو الموبايل", "all": "الكل", "only_active": "النشطين بس", "only_off": "الموقوفين", "filter": "عرض",
        "month": "الشهر ده", "done": "شغل خلّصه", "sales": "مبيعات", "earned": "العمولة", "edit": "تعديل البيانات", "count": "{n} موظف نشط",
        "work_title": "شغله الشهر ده", "nothing": "مفيش شغل متسجل باسمه الشهر ده.", "appointments": "المواعيد والزيارات", "rep": "كمندوب مبيعات",
        "invoices": "فاتورة", "customers": "عميل تبعه", "collected": "اتحصّل", "groups": "المجموعات اللي بيدرّسها", "floor": "الصالة",
        "served": "طلب خدمه", "delivered": "توصيلة", "upcoming": "مواعيده الجاية", "agenda": "الأجندة", "rep_report": "تقرير المناديب",
        "performance": "تقرير الأداء",
        "work_orders": "أوامر الشغل", "wo_delivered": "اتسلّمت", "wo_report": "تقرير الفنيين",
        # HG-157: the sign-in address for the employee.
        "login_title": "رابط دخول الموظف", "login_hint": "ابعت الرابط ده للموظف. بيفتحله صفحة الدخول وبعدها يسجّل حضوره وانصرافه.",
        "login_name": "اسم الدخول", "login_copy": "نسخ الرابط", "login_whatsapp": "إرسال واتساب",
        "login_pass": "كلمة السر مش بتتبعت مع الرابط؛ إنت اللي بتديهاله.", "login_none": "الموظف ده لسه من غير حساب دخول.",
        "login_create": "إنشاء حساب «حضور وانصراف فقط»", "login_pick": "أو اربطه بحساب موجود من «تعديل البيانات» تحت.",
    },
    "en": {
        "page_title": "Employees", "title": "Employees & technicians", "intro": "The people who work with you and serve your customers. Link them to appointments and see their work and commission.",
        "new": "New employee", "name": "Name", "title_field": "Job title", "title_hint": "e.g. technician, doctor, stylist", "phone": "Mobile",
        "commission": "Commission %", "commission_hint": "Of the posted sales of work they completed (report only; paying it is recorded as an expense).",
        "user": "Login account (optional)", "none": "— no login —", "active": "Active", "notes": "Notes", "save": "Save", "code": "Code",
        "status": "Status", "on": "Active", "off": "Disabled", "empty": "No employees yet.", "saved": "Employee {name} saved.", "back": "Employees", "view_only": "Only users with the permission can add or change employees.",
        "search": "Search by name, job or mobile", "all": "All", "only_active": "Active only", "only_off": "Disabled", "filter": "Show",
        "month": "This month", "done": "Jobs done", "sales": "Sales", "earned": "Commission", "edit": "Edit details", "count": "{n} active",
        "work_title": "Their work this month", "nothing": "No work recorded under their name this month.", "appointments": "Appointments & visits", "rep": "As a sales rep",
        "invoices": "invoices", "customers": "customers", "collected": "Collected", "groups": "Groups they teach", "floor": "The floor",
        "served": "orders served", "delivered": "deliveries", "upcoming": "Their next appointments", "agenda": "Agenda", "rep_report": "Reps report",
        "performance": "Performance report",
        "work_orders": "Work orders", "wo_delivered": "Delivered", "wo_report": "Technicians report",
        "login_title": "Employee sign-in address", "login_hint": "Send this address to the employee. It opens the sign-in page, then they clock in and out.",
        "login_name": "Sign-in name", "login_copy": "Copy address", "login_whatsapp": "Send on WhatsApp",
        "login_pass": "The password is never sent with the address; you give it to them yourself.", "login_none": "This employee has no sign-in yet.",
        "login_create": "Create an «Attendance only» sign-in", "login_pick": "Or link an existing account from «Edit details» below.",
    },
}


def _lang(request):
    return "en" if request.GET.get("lang") == "en" or request.POST.get("lang") == "en" else "ar"


def _context(request, **extra):
    lang = _lang(request)
    context = {"lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": WORDS[lang], "page_title": WORDS[lang]["page_title"],
               "can_manage": user_has_permission(request.user, MANAGE),
               "users": _accounts()}
    context.update(extra)
    return context


def _accounts():
    """The login picker: the person's name first, the login name after it (isolated so it keeps its own direction inside Arabic text)."""
    from reports.navigation import display_name

    accounts = list(get_user_model().objects.filter(is_active=True, is_superuser=False).select_related("hesba_profile").order_by("username"))
    for account in accounts:
        login = account.get_username()
        name = display_name(account)
        account.pick_label = f"{name} (\u2066{login}\u2069)" if name != login else f"\u2066{login}\u2069"
    return accounts


def _post_data(request):
    return {key: request.POST.get(key, "") for key in ("name", "title", "phone", "commission_percent", "user", "notes")} | {"active": request.POST.get("active") == "1"}


@require_any_permission(*STAFF_AUDIENCE)
def employee_list(request):
    lang = _lang(request)
    form, error = {"active": True}, ""
    if request.method == "POST":
        if not user_has_permission(request.user, MANAGE):
            raise PermissionDenied("Adding employees needs master_data.manage_parties.")
        form = _post_data(request)
        try:
            employee = save_employee(form, request.user, lang=lang)
        except ValidationError as exc:
            error = " ".join(exc.messages)
        else:
            messages.success(request, WORDS[lang]["saved"].format(name=employee.name))
            return redirect(f"{reverse('staff:list')}?lang={lang}")
    from django.db.models import Q

    from .work import team_month

    query, status = (request.GET.get("q") or "").strip(), request.GET.get("status", "active")
    employees = Employee.objects.select_related("user").order_by("-active", "name")
    if query:
        employees = employees.filter(Q(name__icontains=query) | Q(title__icontains=query) | Q(phone__icontains=query) | Q(code__icontains=query))
    if status == "active":
        employees = employees.filter(active=True)
    elif status == "off":
        employees = employees.filter(active=False)
    employees = list(employees)
    month = team_month(employees, user=request.user)
    rows = [{"employee": employee, "month": month.get(employee.pk)} for employee in employees]
    active_count = Employee.objects.filter(active=True).count()
    return render(request, "staff/list.html", _context(
        request, rows=rows, form=form, error=error, query=query, status=status,
        count_label=WORDS[lang]["count"].format(n=active_count), open_form=bool(error) or not Employee.objects.exists()))


@require_any_permission(*STAFF_AUDIENCE)
def employee_detail(request, pk):
    lang = _lang(request)
    employee = get_object_or_404(Employee, pk=pk)
    error = ""
    if request.method == "POST":
        if not user_has_permission(request.user, MANAGE):
            raise PermissionDenied("Changing employees needs master_data.manage_parties.")
        try:
            save_employee(_post_data(request), request.user, employee=employee, lang=lang)
        except ValidationError as exc:
            error = " ".join(exc.messages)
        else:
            messages.success(request, WORDS[lang]["saved"].format(name=employee.name))
            return redirect(f"{reverse('staff:detail', args=[employee.pk])}?lang={lang}")
    form = {"name": employee.name, "title": employee.title, "phone": employee.phone, "commission_percent": employee.commission_percent,
            "user": str(employee.user_id or ""), "active": employee.active, "notes": employee.notes}
    from .login_link import login_box
    from .work import employee_month

    can_manage = user_has_permission(request.user, MANAGE)
    return render(request, "staff/detail.html", _context(request, employee=employee, form=form, error=error, work=employee_month(employee, user=request.user),
                                                         login_box=login_box(request, employee, lang) if can_manage else None))
