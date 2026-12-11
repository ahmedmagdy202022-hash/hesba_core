"""HG-148: the screen that puts employees on projects (a history; a transfer is a new row)."""

from django.contrib import messages as flash
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from projects import payroll_share
from projects.models import EmployeeAssignment
from staff.models import Employee

from .views import _context, _error, _guard, _lang

PW = {
    "ar": {"title": "الموظفين على المشاريع", "intro": "كل موظف على أي مشروع ومن إمتى. النقل صف جديد من يوم النقل، و«المكتب الرئيسي» بيرجّعه من غير مشروع. لما كشف الشهر يترحّل، تكلفة كل موظف (الإجمالي + تأمين الشركة) بتتوزع على المشاريع حسب القاعدة في قواعد المرتبات.",
           "employee": "الموظف", "now": "دلوقتي على", "office": "المكتب الرئيسي", "project": "المشروع", "from": "من يوم", "save": "سجّل",
           "history": "السجل", "remove": "شيل", "saved": "اتسجل.", "removed": "اتشال.", "none": "مفيش موظفين نشطين."},
    "en": {"title": "Employees on projects", "intro": "Which project each employee is on and since when. A transfer is a new row from its day; «Head office» brings them back with no project. When a month's payroll is posted, each employee's cost (gross + the company's insurance) is split onto the projects by the rule in the payroll rules.",
           "employee": "Employee", "now": "Now on", "office": "Head office", "project": "Project", "from": "From", "save": "Save",
           "history": "History", "remove": "Remove", "saved": "Saved.", "removed": "Removed.", "none": "No active employees."},
}


def assignments(request):
    _guard(request)
    lang = _lang(request)
    pw = PW[lang]
    if request.method == "POST":
        try:
            if request.POST.get("action") == "remove":
                row = get_object_or_404(EmployeeAssignment, pk=request.POST.get("assignment") or 0)
                payroll_share.remove(row, request.user, lang)
                message = pw["removed"]
            else:
                employee = Employee.objects.filter(active=True, pk=request.POST.get("employee") or 0).first()
                project = None
                if request.POST.get("project"):
                    project = payroll_share.projects_to_choose().filter(pk=request.POST.get("project")).first()
                    if project is None:
                        raise ValidationError(payroll_share.MESSAGES[lang]["project"])
                payroll_share.assign(employee, project, request.POST.get("from_date"), request.user, lang)
                message = pw["saved"]
        except ValidationError as exc:
            flash.error(request, _error(exc))
        else:
            flash.success(request, message)
        return redirect(f"{reverse('payroll:assignments')}?lang={lang}")
    return render(request, "payroll/assignments.html", _context(request, lang, pw=pw, rows=payroll_share.board(),
                                                                projects=payroll_share.projects_to_choose(), today=timezone.localdate()))
