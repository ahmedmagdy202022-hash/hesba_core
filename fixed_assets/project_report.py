"""«تقرير الأصول الثابتة»: every asset with its cost, depreciation and book value, and a filter by project (HG-159).

It reads and never writes, and works nothing out of its own: an asset's figures are the register's (``services``), and what a
project carries is ``project_use.parts``, the same split the project's page and the general ledger read. So the filtered total is
the depreciation in the project's own cost, never the asset's price.

The assets are those of the entity being worked in, by the money's own rule: one registered by hand is the main entity's, as in
the general ledger and in ``project_use.project_uses``.
"""

from django.db.models import Prefetch
from django.shortcuts import render
from django.utils import timezone

from config.money import money_round
from entities import scope as entity_scope
from permissions.decorators import require_permission

from . import from_purchase, project_use
from .models import AssetStatus, AssetUse, FixedAsset
from .services import ZERO, accumulated, book_value
from .views import _status_label, category_label

#: The value of the filter for the assets no project uses.
NONE = "none"

WORDS = {
    "ar": {
        "title": "تقرير الأصول الثابتة", "back": "التقارير", "intro": "كل أصل وتكلفته وإهلاكه وقيمته الدفترية لحد النهارده.", "intro_projects": "اختار مشروع تشوف أصوله والإهلاك اللي شايله.",
        "project": "المشروع", "all_projects": "كل المشروعات", "no_project": "من غير مشروع", "apply": "تطبيق الفلاتر", "count": "عدد الأصول",
        "code": "الكود", "name": "الأصل", "category": "النوع", "invoice": "فاتورة الشراء", "in_service": "بدأ استخدامه", "status": "الحالة", "cost": "التكلفة",
        "accumulated": "مجمع الإهلاك", "book": "القيمة الدفترية", "carried": "الإهلاك المحمّل على المشاريع", "carried_one": "الإهلاك المحمّل على المشروع", "carried_short": "إهلاك المشروع",
        "from": "من", "to": "إلى", "empty": "مفيش أصول بالفلتر ده.",
        "note": "التكلفة ومجمع الإهلاك والقيمة الدفترية فوق للأصول المستخدمة بس. الأصل اللي اتباع أو اتشال محسوب في عدد الأصول بس.",
        "note_projects": "التكلفة ومجمع الإهلاك والقيمة الدفترية فوق للأصول المستخدمة بس. الأصل اللي اتباع أو اتشال محسوب في عدد الأصول وفي الإهلاك المحمّل على المشاريع.",
        "project_note": "وتكلفة الأصل هنا تكلفته كلها، والمشروع بيتحمّل جزء من الإهلاك بس، مش تمن الأصل. المشروع هو المسجّل في صفحة الأصل، وساعات تشغيل المعدات مش محسوبة هنا.",
        "branch_note": "الأصول اللي اتسجلت باليد تبع الشركة الرئيسية، ومش ظاهرة في تقرير الفرع.",
    },
    "en": {
        "title": "Fixed assets report", "back": "Reports", "intro": "Every asset with its cost, depreciation and book value up to today.", "intro_projects": "Choose a project to see its assets and the depreciation it carries.",
        "project": "Project", "all_projects": "All projects", "no_project": "No project", "apply": "Apply filters", "count": "Assets",
        "code": "Code", "name": "Asset", "category": "Type", "invoice": "Purchase invoice", "in_service": "In service since", "status": "Status", "cost": "Cost",
        "accumulated": "Accumulated depreciation", "book": "Book value", "carried": "Depreciation carried by projects", "carried_one": "Depreciation carried by the project", "carried_short": "Project depreciation",
        "from": "From", "to": "To", "empty": "No assets match this filter.",
        "note": "Cost, accumulated depreciation and book value above cover the assets in use only. A disposed asset counts in the number of assets only.",
        "note_projects": "Cost, accumulated depreciation and book value above cover the assets in use only. A disposed asset still counts in the number of assets and in the depreciation carried by projects.",
        "project_note": "The cost is that of the whole asset. A project carries part of the depreciation only, never the asset's price. The project is the one recorded on the asset's page; equipment hours are not counted here.",
        "branch_note": "Assets registered by hand belong to the main company and do not show in a branch's report.",
    },
}


def asset_rows(project=None, as_of=None):
    """One row per asset. ``project``: a project (the assets with a live use on it, ended ones included), ``NONE`` or None for all.

    ``uses`` are the live uses the row shows, each with what its project carried up to ``as_of``; ``carried`` is their sum. The
    split always starts from every live use of the asset, because its rounding is shared between them."""

    as_of = as_of or timezone.localdate()
    live = AssetUse.objects.filter(cancelled=False).select_related("project")
    assets = (FixedAsset.objects.exclude(status=AssetStatus.CANCELLED).filter(entity_scope.q("entity")).select_related("purchase_line__invoice")
              .prefetch_related(Prefetch("uses", queryset=live, to_attr="live_uses")))
    rows = []
    for asset in assets:
        uses = asset.live_uses
        if project == NONE:
            if uses:
                continue
        elif project is not None:
            uses = [use for use in uses if use.project_id == project.pk]
            if not uses:
                continue
        totals = {}
        for month, shares in project_use.parts(asset, asset.live_uses).items():
            if month <= as_of:
                for use, part in shares:
                    totals[use.pk] = totals.get(use.pk, ZERO) + part
        shown = [{"use": use, "carried": totals.get(use.pk, ZERO)} for use in uses]
        rows.append({"asset": asset, "uses": shown, "carried": sum((one["carried"] for one in shown), ZERO), "accumulated": accumulated(asset, as_of),
                     "book": book_value(asset, as_of) if asset.status == AssetStatus.ACTIVE else ZERO, "invoice": asset.purchase_line.invoice if asset.purchase_line_id else None})
    return rows


def totals(rows):
    """The register's totals (assets in use only), and what the projects carried of every asset shown, disposed ones too."""

    active = [row for row in rows if row["asset"].status == AssetStatus.ACTIVE]
    return {"cost": money_round(sum((row["asset"].cost for row in active), ZERO)), "accumulated": money_round(sum((row["accumulated"] for row in active), ZERO)),
            "book": money_round(sum((row["book"] for row in active), ZERO)), "carried": money_round(sum((row["carried"] for row in rows), ZERO))}


@require_permission("cashboxes.view_expenses")  # the register's own
def report(request):
    from entities.current import current_entity
    from reports.functional_views import _context, _lang
    from reports.purchase_lines_views import _chosen, _projects

    lang = _lang(request)
    words = WORDS[lang]
    show_projects, projects = _projects(request.user)
    project, project_id = _chosen(request.GET.get("project"), projects) if show_projects else (None, "")
    rows = asset_rows(project)
    for row in rows:
        row["category"], row["status"] = category_label(row["asset"].category, lang), _status_label(row["asset"], lang)
    entity = current_entity()
    return render(request, "fixed_assets/project_report.html", _context(
        request, title=words["title"], page_title=words["title"], rw=words, rows=rows, totals=totals(rows), show_projects=show_projects, projects=projects, project_id=project_id,
        carried_label=words["carried_one"] if project_id not in ("", NONE) else words["carried"],
        projects_off=project_use.WORDS[lang]["off"] if show_projects and not from_purchase.approver() else "",
        by_hand_hidden=entity is not None and not entity.is_main and FixedAsset.objects.exclude(status=AssetStatus.CANCELLED).filter(entity__isnull=True).exists(),
    ))
