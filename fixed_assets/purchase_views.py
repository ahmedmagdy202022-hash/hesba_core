"""HG-159 screens: the owner's choice of who approves, the asset lines waiting for approval, and what an invoice shows of them."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from entities import scope as entity_scope
from permissions.decorators import require_permission
from permissions.services import user_has_permission

from . import from_purchase, project_use, purchase_posting
from .models import AssetStatus, FixedAsset, PurchaseAssetLine, ShareBasis
from .views import MANAGE, _context, _lang, category_choices

TEXT = {
    "ar": {
        "setting_title": "الأصول اللي بتتشرى بفواتير", "setting_intro": "اختار مين يعتمد بيانات الأصل قبل ترحيل فاتورة الشراء. الاختيار ده مش بيغيّر صلاحيات أي حد.",
        "who": "مين يعتمد بيانات الأصل؟", "off": "الميزة متوقفة", "writer": "كاتب الفاتورة", "accountant": "المحاسب",
        "writer_note": "اللي كتب فاتورة الشراء بنفسه بيعتمد أصولها. زميله اللي بنفس الصلاحية مش بيعتمد بداله، والمالك يقدر.", "accountant_note": "بيعتمد بس اللي معاه صلاحية «اعتماد بيانات أصل مشترى». الصلاحية دي مش بتفتح تعديل الفاتورة ولا الدفع ولا الترحيل.",
        "limit": "أقل تكلفة للوحدة عشان تتسجل أصل (اختياري)", "limit_note": "سيبها صفر لو مفيش حد. المحاسب هو اللي يحدد الرقم. الحد الجديد بيسري على أي فاتورة لسه ماترحلتش، ومش بيغيّر اللي اترحّل.",
        "basis": "نصيب المشروع من إهلاك الشهر", "days": "بعدد أيام الاستخدام (مقترح)", "months": "الشهر كامل", "basis_note": "التغيير بيسري على الاستخدامات الجديدة بس.",
        "save": "حفظ", "saved": "اتحفظ الاختيار.", "nobody": "مفيش حد غير المالك معاه صلاحية «اعتماد بيانات أصل مشترى». اديها لدور المحاسب من شاشة الأدوار لو عايزه يعتمد.",
        "pending_title": "أصول مستنية اعتماد", "pending_intro": "سطور في مسودات فواتير شراء، بياناتها محتاجة اعتماد قبل الترحيل.", "empty": "مفيش أصول مستنية اعتماد.",
        "invoice": "الفاتورة", "date": "التاريخ", "supplier": "المورد", "asset": "الأصل", "quantity": "الكمية", "cost": "تكلفة السطر", "open": "راجع",
        "review": "مراجعة بيانات الأصل", "show": "احسب", "approve": "اعتمد البيانات", "approved": "اتعتمدت بيانات الأصل.", "back": "الأصول المستنية", "assets": "الأصول",
        "waiting": "مستنية اعتماد", "stale": "اتغيرت بعد الاعتماد، ومحتاجة اعتماد تاني", "ok": "معتمدة",
    },
    "en": {
        "setting_title": "Assets bought on invoices", "setting_intro": "Choose who approves an asset's details before the purchase invoice is posted. This changes nobody's permissions.",
        "who": "Who approves the asset details?", "off": "Switched off", "writer": "Whoever writes the invoice", "accountant": "The accountant",
        "writer_note": "The person who wrote the invoice approves its assets. A colleague with the same role does not; the owner can.", "accountant_note": "Only a holder of “Approve a purchased asset's details”. It does not open editing the invoice, paying or posting.",
        "limit": "Lowest unit cost to record as an asset (optional)", "limit_note": "Leave zero for no limit. The accountant decides the figure. A new limit applies to every invoice not posted yet and changes nothing posted.",
        "basis": "A project's part of a month's depreciation", "days": "By days of use (recommended)", "months": "The full month", "basis_note": "A change applies to new uses only.",
        "save": "Save", "saved": "Saved.", "nobody": "Nobody but the owner holds “Approve a purchased asset's details”. Add it to the accountant's role on the roles screen if they are to approve.",
        "pending_title": "Assets waiting for approval", "pending_intro": "Lines on draft purchase invoices whose details need approval before posting.", "empty": "No assets are waiting for approval.",
        "invoice": "Invoice", "date": "Date", "supplier": "Supplier", "asset": "Asset", "quantity": "Quantity", "cost": "Line cost", "open": "Review",
        "review": "Review the asset details", "show": "Work out", "approve": "Approve the details", "approved": "The asset details are approved.", "back": "Waiting assets", "assets": "Assets",
        "waiting": "Waiting for approval", "stale": "Changed after approval; approve again", "ok": "Approved",
    },
}


def _others_may_approve():
    from django.contrib.auth import get_user_model

    from sales.short_sales import is_owner

    return any(user_has_permission(user, from_purchase.APPROVE) and not is_owner(user) for user in get_user_model().objects.filter(is_active=True)[:500])


@require_permission("cashboxes.view_expenses")
def setting(request):
    from sales.short_sales import is_owner

    if not is_owner(request.user):
        raise PermissionDenied("Only the account owner chooses who approves the assets bought on invoices.")
    lang = _lang(request)
    text = TEXT[lang]
    if request.method == "POST":
        try:
            from_purchase.save_config(request.user, approver=request.POST.get("approver", ""), limit=request.POST.get("limit", ""), basis=request.POST.get("basis", ""), lang=lang)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, text["saved"])
        return redirect(f"{reverse('fixed_assets:purchase_setting')}?lang={lang}")
    config = from_purchase.config()
    return render(request, "fixed_assets/purchase_setting.html", _context(
        request, text=text, config=config, limit=f"{config['limit']:f}", choices=[("", text["off"], ""), ("writer", text["writer"], text["writer_note"]), ("accountant", text["accountant"], text["accountant_note"])],
        bases=[(ShareBasis.DAYS.value, text["days"]), (ShareBasis.MONTHS.value, text["months"])], nobody=config["approver"] == from_purchase.ACCOUNTANT and not _others_may_approve()))


def _drafts(user):
    """The asset lines this user may approve: of draft invoices in the entity being worked in, and in writer mode their own."""

    from sales.short_sales import is_owner

    own = {"line__invoice__created_by": user} if from_purchase.approver() == from_purchase.WRITER and not is_owner(user) else {}
    return (PurchaseAssetLine.objects.filter(entity_scope.q(entity_scope.PURCHASE_INVOICE, "line__invoice__"), line__invoice__status="draft", **own)
            .select_related("line__item", "line__invoice__supplier", "line__invoice__receiving_location", "project").order_by("line__invoice__invoice_date", "line_id"))


def state(row, whole, mode):
    if purchase_posting.is_approved(row, whole, mode):
        return "ok"
    return "stale" if row.approved_seal else "waiting"


def waiting(user):
    """[{row, cost, state}] of the lines not approved as they stand now."""

    mode, costs, found = from_purchase.approver(), {}, []
    for row in _drafts(user):
        invoice = row.line.invoice
        if invoice.pk not in costs:
            costs[invoice.pk] = purchase_posting._costs(invoice)
        cost, _, whole = purchase_posting._state(invoice, row, costs[invoice.pk])
        now = state(row, whole, mode)
        if now != "ok":
            found.append({"row": row, "cost": cost, "state": now})
    return found


def _may(request):
    if not from_purchase.approver():
        raise Http404
    if not from_purchase.may_approve(request.user):
        raise PermissionDenied("Approving a purchased asset's details is for whoever the owner chose.")


def pending(request):
    _may(request)
    lang = _lang(request)
    text = TEXT[lang]
    rows = waiting(request.user)
    for one in rows:
        one["label"] = text[one["state"]]
    return render(request, "fixed_assets/purchase_pending.html", _context(request, text=text, rows=rows))


FIELDS = ("name", "category", "in_service_on", "life", "life_unit", "salvage_value", "project", "project_from", "project_to", "project_share")


def as_typed(row, *, sealed=False):
    """The saved details as the form and the dialog hold them. ``sealed``: with the approval they carry (never on a copy)."""

    data = {"name": row.name, "category": row.category, "in_service_on": str(row.in_service_on or ""), "life": str(row.useful_months or ""), "life_unit": "months",
            "salvage_value": f"{row.salvage_value:f}", "tags": list(row.tags), "project": str(row.project_id or ""), "project_from": str(row.project_from or ""),
            "project_to": str(row.project_to or ""), "project_share": f"{row.project_share.normalize():f}"}
    if sealed and row.approved_seal:
        data["seal"] = row.approved_seal
    return data


def review(request, line_id):
    _may(request)
    from projects.models import Project
    from projects.services import OPEN
    from settings_core.module_gate import closed_module

    lang = _lang(request)
    text = TEXT[lang]
    row = _drafts(request.user).filter(line_id=line_id).first()
    if row is None:
        raise Http404
    invoice = row.line.invoice
    cost, part, whole = purchase_posting._state(invoice, row, purchase_posting._costs(invoice))
    projects = [] if closed_module("/projects/") is not None else list(Project.objects.filter(status__in=OPEN).order_by("code"))
    config = from_purchase.config()
    data = as_typed(row)
    if row.useful_months is None:
        data.update(in_service_on=str(invoice.invoice_date), life="60")
    result = None
    if request.method == "POST":
        data = {name: request.POST.get(name, "") for name in FIELDS}
        data["tags"] = request.POST.getlist("tags")
        try:
            if request.POST.get("action") == "approve":
                purchase_posting.approve_line(line_id, request.user, data, seen=request.POST.get("seen", ""), lang=lang)
                messages.success(request, text["approved"])
                return redirect(f"{reverse('fixed_assets:purchase_pending')}?lang={lang}")
            result = from_purchase.plan(cost, row.line.quantity, data, projects=projects, invoice_date=invoice.invoice_date, stock_item=row.line.item.is_stock_tracked,
                                        limit=config["limit"], basis=config["basis"], lang=lang)
        except ValidationError as exc:
            from settings_core.ui_messages import translate

            messages.error(request, " ".join(translate(message, lang) for message in exc.messages))
    elif row.useful_months is not None:
        try:
            result = from_purchase.plan(cost, row.line.quantity, data, projects=projects, invoice_date=invoice.invoice_date, stock_item=row.line.item.is_stock_tracked,
                                        limit=config["limit"], basis=config["basis"], lang=lang)
        except ValidationError:
            result = None
    units = int(row.line.quantity) if row.line.quantity <= from_purchase.MAX_UNITS else 0
    tags = (list(data["tags"]) + [""] * units)[:units]
    return render(request, "fixed_assets/purchase_review.html", _context(
        request, text=text, row=row, invoice=invoice, cost=cost, seen=part, data=data, tags=tags, result=result, projects=projects, categories=category_choices(lang),
        status=text[state(row, whole, config["approver"])]))


def on_invoice(invoice, user, lang):
    """What an invoice's page shows of its asset lines: the details, whether they are approved, and the assets once posted."""

    rows = purchase_posting.rows_of(invoice)
    if not rows:
        return None
    text, mode = TEXT[lang], from_purchase.approver()
    assets = {}
    for asset in FixedAsset.objects.filter(purchase_line__invoice=invoice).order_by("purchase_unit"):
        assets.setdefault(asset.purchase_line_id, []).append(asset)
    costs = purchase_posting._costs(invoice) if invoice.status == "draft" else {}
    shown = []
    for row in rows:
        one = {"row": row, "assets": assets.get(row.line_id, [])}
        if invoice.status == "draft":
            one["state"] = state(row, purchase_posting._state(invoice, row, costs)[2], mode)
            one["label"] = text[one["state"]]
        shown.append(one)
    return {"rows": shown, "text": text, "can_approve": invoice.status == "draft" and from_purchase.may_approve(user, mode, invoice), "can_open": user_has_permission(user, "cashboxes.view_expenses")}


def returnable(invoice):
    """[(line, its units still in use)] for the return form."""

    units = {}
    for asset in FixedAsset.objects.filter(purchase_line__invoice=invoice, status=AssetStatus.ACTIVE).select_related("purchase_line__item").order_by("purchase_line__line_number", "purchase_unit"):
        units.setdefault(asset.purchase_line, []).append(asset)
    return list(units.items())


# ---- an asset's projects, on its own page ----

USE_TEXT = {
    "ar": {"title": "المشاريع اللي بتستخدم الأصل", "intro": "المشروع بيتحمّل نصيبه من الإهلاك بس، مش سعر الشراء. الربح الكلي للشركة مش بيتغير.", "project": "المشروع", "from": "من", "to": "إلى", "share": "النسبة %",
           "carried": "اتحمّل لحد النهارده", "open": "مستمر", "add": "ضيف استخدام", "end": "إنهاء في", "end_btn": "إنهاء", "withdraw": "إلغاء", "empty": "مفيش مشروع بيستخدم الأصل ده.", "saved": "اتحفظ."},
    "en": {"title": "Projects using the asset", "intro": "A project carries its part of the depreciation only, not the purchase price. The company's total profit does not change.", "project": "Project", "from": "From", "to": "To", "share": "Share %",
           "carried": "Carried up to today", "open": "ongoing", "add": "Add a use", "end": "End on", "end_btn": "End", "withdraw": "Withdraw", "empty": "No project uses this asset.", "saved": "Saved."},
}


def use_context(asset, lang):
    from projects.models import Project
    from projects.services import OPEN
    from settings_core.module_gate import closed_module

    uses = list(asset.uses.filter(cancelled=False).select_related("project"))
    if not uses and (not from_purchase.approver() or closed_module("/projects/") is not None):
        return None
    today, totals = timezone.localdate(), {}
    for month, shares in project_use.parts(asset, uses).items():
        if month <= today:
            for use, part in shares:
                totals[use.pk] = totals.get(use.pk, 0) + part
    return {"text": USE_TEXT[lang], "rows": [{"use": use, "carried": totals.get(use.pk, 0)} for use in uses], "projects": Project.objects.filter(status__in=OPEN).order_by("code"),
            "can_add": bool(from_purchase.approver()) and asset.status == AssetStatus.ACTIVE}


def change_use(request, asset, lang):
    """The three buttons of that part of the page. The asset was already found within the user's reach."""

    from projects.models import Project

    if not user_has_permission(request.user, MANAGE):
        raise PermissionDenied(f"Changing assets needs {MANAGE}.")
    typed, action = from_purchase.WORDS[lang], request.POST.get("action")
    if action == "use_add":
        project = Project.objects.filter(pk=from_purchase.row_id(request.POST.get("project"))).first()
        end = request.POST.get("end") or ""
        project_use.add_use(asset, project, request.user, share=from_purchase._number(request.POST.get("share"), typed, 100), start=from_purchase._day(request.POST.get("start"), typed, "date"),
                            end=from_purchase._day(end, typed, "date") if end else None, lang=lang)
        return
    use = asset.uses.filter(pk=from_purchase.row_id(request.POST.get("use"))).first()
    if use is None:
        raise Http404
    project_use.change_use(use, request.user, cancel=action == "use_withdraw", end=None if action == "use_withdraw" else from_purchase._day(request.POST.get("end"), typed, "date"), lang=lang)
