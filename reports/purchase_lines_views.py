"""«تقرير بنود المشتريات»: the screen of ``reports.purchase_lines``. Its gate is the purchase report's own permission."""

from django.core.paginator import Paginator
from django.shortcuts import render

from config.paging import page_of
from master_data.models import Category, Supplier
from permissions.decorators import require_permission

from . import purchase_lines
from .functional_views import _context, _date_filter, _lang

#: The most lines given on one page to the print and Excel buttons (``?all=1``). Beyond it they say so instead of leaving lines out.
ALL_ROWS_LIMIT = 20000

WORDS = {
    "ar": {
        "title": "تقرير بنود المشتريات", "back": "التقارير",
        "intro": "كل سطر في فواتير الشراء النهائية: الصنف وتصنيفه وكميته وسعره وقيمته، والمشروع والمخزن.",
        "from": "من", "to": "إلى", "supplier": "المورد", "all_suppliers": "كل الموردين", "category": "التصنيف", "all_categories": "كل التصنيفات",
        "no_category": "بدون تصنيف", "item": "الصنف", "all_items": "كل الأصناف", "project": "المشروع", "all_projects": "كل المشروعات",
        "no_project": "من غير مشروع", "kind": "النوع", "all_kinds": "كل الأنواع", "kinds": {"stock": "مخزني", "service": "خدمة", "asset": "أصل ثابت"},
        "group": "اجمع حسب", "groups": {"category": "التصنيف", "item": "الصنف", "project": "المشروع"}, "apply": "تطبيق الفلاتر",
        "summary": "الملخص", "details": "البنود", "lines": "عدد البنود", "date": "التاريخ", "invoice": "الفاتورة", "quantity": "الكمية",
        "net_quantity": "الكمية الصافية", "rate": "الفئة (سعر الوحدة)", "value": "القيمة قبل الضريبة", "returned": "المرتجع", "net": "الصافي",
        "store": "المخزن", "total": "الإجمالي", "empty": "مفيش بنود مشتريات بالفلاتر دي.",
        "note": "القيمة بعد خصم السطر وخصم الفاتورة وقبل الضريبة. المرتجع بيتخصم من سطره حتى لو اتعمل بعد الفترة.",
        "project_note": "المشروع هنا هو المشروع المربوطة بيه الفاتورة، والرقم ده مشتريات مش تكلفة المشروع. الخامات اللي دخلت المخزن واتصرفت للموقع بعدين بتظهر «من غير مشروع»، وتكلفتها في صفحة المشروع.",
    },
    "en": {
        "title": "Purchase lines report", "back": "Reports",
        "intro": "Every line of the posted purchase invoices: the item, its category, quantity, price and value, and the project and store.",
        "from": "From", "to": "To", "supplier": "Supplier", "all_suppliers": "All suppliers", "category": "Category", "all_categories": "All categories",
        "no_category": "No category", "item": "Item", "all_items": "All items", "project": "Project", "all_projects": "All projects",
        "no_project": "No project", "kind": "Type", "all_kinds": "All types", "kinds": {"stock": "Stock", "service": "Service", "asset": "Fixed asset"},
        "group": "Group by", "groups": {"category": "Category", "item": "Item", "project": "Project"}, "apply": "Apply filters",
        "summary": "Summary", "details": "Lines", "lines": "Lines", "date": "Date", "invoice": "Invoice", "quantity": "Quantity",
        "net_quantity": "Net quantity", "rate": "Unit price", "value": "Value before tax", "returned": "Returned", "net": "Net",
        "store": "Store", "total": "Total", "empty": "No purchase lines match these filters.",
        "note": "Values are after the line and invoice discounts and before tax. A return comes off its own line even when it was made after the period.",
        "project_note": "The project here is the one the invoice is linked to, and the figure is purchases, not the project's cost. Materials received into a store and issued to the site later show under «No project»; their cost is on the project page.",
    },
}


def _projects(user):
    """(whether to show projects at all, the projects to pick from): the projects' own rule, as on the expenses register."""

    from projects.access import can_view, module_open

    if not module_open() or not can_view(user):
        return False, []
    from projects.models import Project

    return True, list(Project.objects.order_by("code"))


def _chosen(raw, options):
    """(the picked object, ``NONE`` or None, the value to keep selected). Anything unknown is no filter."""

    raw = (raw or "").strip()
    if raw == purchase_lines.NONE:
        return raw, raw
    for option in options:
        if str(option.pk) == raw:
            return option, raw
    return None, ""


def _name(category, lang):
    return (category.name_en or category.name_ar) if lang == "en" else category.name_ar


def _label(group, by, words, lang):
    target = group["target"]
    if by == "project":
        return " + ".join(f"{project.code} · {project.name}" for project in target) or words["no_project"]
    if by == "item":
        return target.display_name
    return _name(target, lang) if target is not None else words["no_category"]


@require_permission("reports.view_purchase_report")
def purchase_lines_report(request):
    lang = _lang(request)
    words = WORDS[lang]
    date_from, date_from_raw = _date_filter(request, "date_from")
    date_to, date_to_raw = _date_filter(request, "date_to")
    # Parties and categories are shared across the group (HG-034) and projects are not narrowed to an entity (projects.access), so those lists
    # say nothing about where a purchase was made. The items are only the bought ones, so they follow the entity.
    # Inactive ones stay on offer: what was bought under them is still history.
    suppliers, categories = list(Supplier.objects.order_by("name")), list(Category.objects.order_by("name_ar"))
    items = list(purchase_lines.bought_items())
    show_projects, projects = _projects(request.user)
    supplier, supplier_id = _chosen(request.GET.get("supplier"), suppliers)
    supplier, supplier_id = (None, "") if supplier == purchase_lines.NONE else (supplier, supplier_id)
    item, item_id = _chosen(request.GET.get("item"), items)
    item, item_id = (None, "") if item == purchase_lines.NONE else (item, item_id)
    category, category_id = _chosen(request.GET.get("category"), categories)
    project, project_id = _chosen(request.GET.get("project"), projects) if show_projects else (None, "")
    kind = request.GET.get("kind", "")
    kind = kind if kind in purchase_lines.KINDS else ""
    groups = [name for name in purchase_lines.GROUPS if name != "project" or show_projects]
    group = request.GET.get("group", "")
    group = group if group in groups else groups[0]

    rows = purchase_lines.purchase_line_rows(date_from, date_to, supplier=supplier, category=category, item=item, project=project, kind=kind)
    summary = purchase_lines.grouped(rows, group)
    for one in summary:
        one["label"] = _label(one, group, words, lang)
    whole = request.GET.get("all") == "1" and 0 < len(rows) <= ALL_ROWS_LIMIT  # for print and Excel: one reading of the report, not one per page
    page = Paginator(rows, len(rows)).get_page(1) if whole else page_of(request, rows)
    for row in page.object_list:
        row["category_label"] = _name(row["category"], lang) if row["category"] is not None else words["no_category"]
        row["kind_label"] = words["kinds"][row["kind"]]
    return render(request, "reports/purchase_lines.html", _context(
        request, title=words["title"], page_title=words["title"], pw=words, page=page, summary=summary, totals=purchase_lines.totals(rows), count=len(rows),
        date_from=date_from_raw, date_to=date_to_raw, suppliers=suppliers, supplier_id=supplier_id, items=items, item_id=item_id,
        categories=[(str(one.pk), _name(one, lang)) for one in categories], category_id=category_id, show_projects=show_projects, projects=projects,
        project_id=project_id, kinds=words["kinds"].items(), kind=kind, groups=[(name, words["groups"][name]) for name in groups], group=group,
        group_label=words["groups"][group],
    ))
