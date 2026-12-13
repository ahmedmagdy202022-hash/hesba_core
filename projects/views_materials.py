"""«تقرير خامات المشروع» (the contracting client, 11 Dec 2026): every material that reached a project, by item and movement
by movement, with a printable copy. Read-only (``projects.materials_report``). Values only for who may see the profit
report, as on the project page; quantities for every project screen."""

from django.shortcuts import get_object_or_404, render

from master_data.models import Item
from permissions.decorators import require_any_permission
from permissions.services import user_has_permission
from printing.company import company_details
from reports.navigation import display_name

from . import materials_report
from .models import Project
from .views import PROFIT, PROJECT_SCREENS, _date, _lang, _pick

WORDS = {
    "ar": {
        "title": "تقرير خامات المشروع", "all_title": "تقرير خامات المشاريع", "back": "رجوع للمشروع", "projects": "المشاريع",
        "intro": "كل خامة دخلت المشروع: المصروف من المخازن، والمرتجع للمخزن، والمشتري للمشروع على طول تحت بند «خامات».",
        "from": "من", "to": "إلى", "item": "الصنف", "all_items": "كل الأصناف", "show": "عرض", "print": "اطبع",
        "by_item": "الأصناف", "movements": "الحركات", "issued": "اتصرف من المخزن", "returned": "رجع للمخزن", "bought": "اتشرى للمشروع",
        "net": "الصافي في المشروع", "qty": "الكمية", "value": "القيمة", "date": "التاريخ", "type": "النوع", "ref": "المستند", "place": "المخزن / المورد",
        "kinds": {"issue": "صرف من المخزن", "return": "ارتجاع للمخزن", "purchase": "شراء للمشروع", "purchase_return": "مرتجع مشتريات"},
        "none": "مفيش خامات في الفترة دي.", "total": "الإجمالي", "printed": "طُبع بواسطة", "period": "الفترة", "all_time": "من البداية",
        "net_value": "قيمة الخامات الصافية", "project": "المشروع", "customer": "العميل", "open": "افتح التقرير",
        "purchase_note": "الشراء المباشر بقيمة سطور الفاتورة قبل خصم الفاتورة والضريبة.",
    },
    "en": {
        "title": "Project materials report", "all_title": "Projects materials report", "back": "Back to the project", "projects": "Projects",
        "intro": "Every material that reached the project: issued from a store, returned to a store, and bought straight for it under «Materials».",
        "from": "From", "to": "To", "item": "Item", "all_items": "All items", "show": "Show", "print": "Print",
        "by_item": "By item", "movements": "Movements", "issued": "Issued from stock", "returned": "Returned to stock", "bought": "Bought for the project",
        "net": "Net on the project", "qty": "Qty", "value": "Value", "date": "Date", "type": "Type", "ref": "Document", "place": "Store / supplier",
        "kinds": {"issue": "Issue from stock", "return": "Return to stock", "purchase": "Bought for the project", "purchase_return": "Purchase return"},
        "none": "No materials in this period.", "total": "Total", "printed": "Printed by", "period": "Period", "all_time": "From the start",
        "net_value": "Net materials value", "project": "Project", "customer": "Customer", "open": "Open the report",
        "purchase_note": "Direct purchases at their line totals, before the invoice's discount and tax.",
    },
}


def _context(request, **extra):
    lang = _lang(request)
    context = {"lang": lang, "dir": "ltr" if lang == "en" else "rtl", "mw": WORDS[lang], "page_title": WORDS[lang]["title"],
               "show_value": user_has_permission(request.user, PROFIT)}
    context.update(extra)
    return context


@require_any_permission(*PROJECT_SCREENS)
def project_materials(request, pk):
    lang = _lang(request)
    project = get_object_or_404(Project.objects.select_related("customer"), pk=pk)
    date_from, date_to = _date(request.GET.get("from")), _date(request.GET.get("to"))
    item = _pick(Item, request.GET.get("item"))
    rows = materials_report.movements(project, date_from, date_to, item)
    for row in rows:
        row["kind_label"] = WORDS[lang]["kinds"][row["kind"]]
    lines = materials_report.by_item(rows)
    every_item = {row["item"].pk: row["item"] for row in materials_report.movements(project)}
    template = "projects/materials_print.html" if request.GET.get("print") == "1" else "projects/materials_report.html"
    return render(request, template, _context(request, project=project, rows=rows, lines=lines, totals=materials_report.totals(lines),
                                              date_from=date_from, date_to=date_to, item=item,
                                              items=sorted(every_item.values(), key=lambda one: one.item_name),
                                              company=company_details(), printed_by=display_name(request.user)))


@require_any_permission(*PROJECT_SCREENS)
def all_materials(request):
    """The reports hub's way in: each project with its net materials value, each opening its own report."""

    rows = []  # projects are group-wide (SEC-007); what each one shows is read as the entity being worked in sees it
    for project in Project.objects.select_related("customer").order_by("-created_at"):
        lines = materials_report.by_item(materials_report.movements(project))
        rows.append({"project": project, "items": len(lines), "net_value": materials_report.totals(lines)["net_value"]})
    return render(request, "projects/materials_all.html", _context(request, rows=rows, page_title=WORDS[_lang(request)]["all_title"]))
