import json

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from barcode.services import item_catalog, scan_words
from master_data.quick import offer_quick_add
from projects.names import PURCHASE_RELATED
from settings_core.capabilities import capability_enabled
from taxes.services import create_purchase_draft_with_tax, rates_by_item, vat_enabled
from batches.services import attach_purchase_batches
from serials.services import attach_purchase_serials, prepare_purchase_serials
from units.services import convert_lines, units_catalog
from approvals.gate import held
from config.cancelled import shows_cancelled, without_cancelled_documents
from permissions.decorators import require_permission
from entities import scope as entity_scope
from permissions.services import user_has_permission
from config.return_table import chosen_lines, return_table

from .forms import (
    PurchaseDraftForm,
    PurchaseLineFormSet,
    PurchaseReturnForm,
    PurchaseReturnTableFormSet,
    PurchaseReturnReversalForm,
    SupplierPaymentForm,
)
from .models import PurchaseInvoice, PurchaseReturn, SupplierPayment
from .services import (
    cancel_posted_purchase_invoice,
    cancel_purchase_return,
    cancel_supplier_payment,
    create_purchase_return,
    record_supplier_payment,
)
from config.form_errors import add_form_error
from config.paging import page_of
from batches.words import expiry_only
from settings_core.saved_toast import payment_actions, say_saved


STRINGS = {
    "ar": {
        "page_title": "المشتريات",
        "invoices": "فواتير الشراء",
        "new": "فاتورة شراء جديدة",
        "search": "بحث",
        "empty": "مفيش فواتير شراء بالفلاتر دي.",
        "save_draft": "حفظ المسودة",
        "lines": "بنود الفاتورة",
        "post": "ترحيل الفاتورة",
        "cancel": "إلغاء وعكس الفاتورة",
        "back": "العودة للمشتريات",
        "saved": "تم حفظ مسودة فاتورة الشراء.",
        "project_stock": "الخامات بتدخل المشروع من صرف خامات للموقع. شيل المشروع من الفاتورة دي، أو سيبها لخدمات بس.",
        "overpaid": "المدفوع أكبر من إجمالي الفاتورة",
        "posted": "تم ترحيل فاتورة الشراء.",
        "cancelled": "تم إلغاء فاتورة الشراء وعكس آثارها.",
        "edit_draft": "تعديل المسودة",
        "delete_draft": "حذف المسودة",
        "draft_edited": "تم حفظ التعديل على المسودة.",
        "draft_deleted": "تم حذف المسودة.",
        "edit_posted": "تعديل الفاتورة",
        "edit_posted_note": "لما تحفظ، الفاتورة دي هتتلغي وتتعمل بدلها فاتورة جديدة مترحّلة برقم جديد. المخزن والخزنة وحساب المورد هيتظبطوا لوحدهم.",
        "posted_edited": "تم تعديل الفاتورة: {old} اتلغت واتعملت بدلها {new}.",
        "language": "English",
        "dashboard": "لوحة القيادة",
        "all": "كل الحالات",
        "payments": "مدفوعات الموردين",
        "new_payment": "سداد جديد لمورد",
        "payment_saved": "تم تسجيل سداد المورد.",
        "payment_cancelled": "تم إلغاء سداد المورد وعكس آثاره.",
        "new_return": "مرتجع شراء جديد",
        "return_saved": "تم ترحيل مرتجع الشراء.",
        "return_reversed": "تم عكس مرتجع الشراء.",
    },
    "en": {
        "page_title": "Purchases",
        "invoices": "Purchase invoices",
        "new": "New purchase invoice",
        "search": "Search",
        "empty": "No matching purchase invoices.",
        "save_draft": "Save draft",
        "lines": "Invoice lines",
        "post": "Post invoice",
        "cancel": "Cancel and reverse invoice",
        "back": "Back to purchases",
        "saved": "Purchase draft saved.",
        "project_stock": "Materials reach a project through «issue materials to the site». Remove the project from this invoice, or keep it for services only.",
        "overpaid": "Paid now is more than the invoice total",
        "posted": "Purchase invoice posted.",
        "cancelled": "Purchase invoice cancelled and reversed.",
        "edit_draft": "Edit draft",
        "delete_draft": "Delete draft",
        "draft_edited": "Draft changes saved.",
        "draft_deleted": "Draft deleted.",
        "edit_posted": "Edit invoice",
        "edit_posted_note": "Saving cancels this invoice and posts a corrected one with a new number. Stock, the cashbox and the supplier's account follow on their own.",
        "posted_edited": "Invoice corrected: {old} was cancelled and replaced by {new}.",
        "language": "العربية",
        "dashboard": "Dashboard",
        "all": "All statuses",
        "payments": "Supplier payments",
        "new_payment": "New supplier payment",
        "payment_saved": "Supplier payment recorded.",
        "payment_cancelled": "Supplier payment cancelled and reversed.",
        "new_return": "New purchase return",
        "return_saved": "Purchase return posted.",
        "return_reversed": "Purchase return reversed.",
    },
}


def _lang(request):
    return "en" if request.GET.get("lang") == "en" or request.POST.get("lang") == "en" else "ar"


def _party_initial(request, field):
    """PARTY-001: "New invoice" / "Collect" from a party card pre-selects that party."""

    value = request.GET.get(field) or ""
    return {field: value} if value.isdigit() else None


def _reorder_initial(request):
    """REORDER-001: lines suggested by the "buy soon" screen, for the owner to review."""

    from decimal import Decimal, InvalidOperation

    from master_data.models import Item

    items = request.GET.getlist("reorder_item")[:15]
    quantities, prices = request.GET.getlist("reorder_qty"), request.GET.getlist("reorder_price")
    found = {str(item.pk): item for item in Item.objects.filter(pk__in=[pk for pk in items if pk.isdigit()], active=True)}
    lines = []
    for index, pk in enumerate(items):
        item = found.get(pk)
        try:
            quantity = Decimal(quantities[index])
            price = Decimal(prices[index])
        except (IndexError, InvalidOperation):
            continue
        if item is not None and quantity > 0 and price >= 0:
            lines.append({"item": item.pk, "quantity": quantity, "unit_purchase_price": price, "line_discount_amount": Decimal("0")})
    return lines or None


def _context(request, **extra):
    lang = _lang(request)
    context = {
        "lang": lang,
        "dir": "ltr" if lang == "en" else "rtl",
        "words": STRINGS[lang],
        "section": "purchases",
        "page_title": STRINGS[lang]["page_title"],
    }
    context.update(extra)
    return context


@require_permission("purchases.view_purchase_invoices")
def invoice_list(request):
    from settings_core.module_gate import closed_module

    projects_on = closed_module("/projects/") is None  # «المشروع» column: only while the projects module is on
    related = ["supplier", "receiving_location", "cashbox"] + (list(PURCHASE_RELATED) if projects_on else [])
    queryset = entity_scope.scope(PurchaseInvoice.objects.select_related(*related).prefetch_related("lines__item"), entity_scope.PURCHASE_INVOICE)  # «البيان»
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if query:
        queryset = queryset.filter(
            Q(invoice_number__icontains=query) | Q(supplier__name__icontains=query)
        )
    if status in {"draft", "posted", "cancelled"}:
        queryset = queryset.filter(status=status)
    else:
        status = ""
        if not shows_cancelled(request):  # HG-145: a cancelled document is hidden unless asked for («اعرض الملغي»)
            queryset = without_cancelled_documents(queryset)
    page = page_of(request, queryset)
    return render(
        request,
        "purchases/list.html",
        _context(request, page=page, query=query, status_filter=status,
                 can_create=user_has_permission(request.user, "purchases.create_purchase_invoice"),
                 photo_link=_photo_link(request.user), projects_on=projects_on,
                 project_link=projects_on and (user_has_permission(request.user, "sales.view_sales_invoices")
                                               or user_has_permission(request.user, "projects.view_projects"))),
    )


def _photo_link(user):
    """A3 (HG-081): «فاتورة من صورة», only while its capability is on and only for someone who may use it. Expired waiting
    photos are pruned here too (one indexed delete), so they go even while the feature is switched off."""

    from ai import invoice_photo

    invoice_photo.prune()
    return invoice_photo.is_on() and invoice_photo.can_use(user)


def _projects_on():
    """The project field on the purchase form: only while the projects module is on (whoever writes the invoice may link it, as on the
    subcontractors tab)."""

    from settings_core.module_gate import closed_module

    return closed_module("/projects/") is None


@require_permission("purchases.create_purchase_invoice")
def invoice_create(request):
    from orders.purchasing import link_receipt, order_for_receipt, receipt_initial

    lang = _lang(request)
    from_order = order_for_receipt(request.user, request.POST.get("order") if request.method == "POST" else request.GET.get("order"))  # T2
    if request.method == "POST":
        form = PurchaseDraftForm(request.POST, lang=lang, link_project=_projects_on())
        if vat_enabled():
            del form.fields["tax_amount"]  # TAX-002: input VAT per line from item rates
        line_formset = PurchaseLineFormSet(request.POST, prefix="lines", form_kwargs={"lang": lang})
        if form.is_valid() and line_formset.is_valid():
            invoice = _save_purchase_draft(request, form, line_formset, lang, from_order=from_order)
            if invoice is not None:
                return _after_save(request, invoice, lang)
    else:
        initial = _party_initial(request, "supplier") or {}
        line_initial = _reorder_initial(request)
        copy = _copy_of(request) if from_order is None else None
        if copy is not None:  # FB-27 (undo): a cancelled purchase back as a new draft
            copy_header, line_initial = _copy_initial(copy, lang)
            initial.update(copy_header)
            # Codex #284: the cancelled purchase gave its order's quantities back; the new one receives them again
            from_order = order_for_receipt(request.user, _copy_order(copy))
        elif from_order is not None:  # T2: what is still to come on the order, at the order's prices
            order_header, line_initial = receipt_initial(from_order, lang)
            initial.update({key: getattr(value, "pk", value) for key, value in order_header.items()})
        form = PurchaseDraftForm(lang=lang, initial=initial, link_project=_projects_on())
        if vat_enabled():
            del form.fields["tax_amount"]
        line_formset = PurchaseLineFormSet(prefix="lines", form_kwargs={"lang": lang}, initial=line_initial)
    return _form_page(request, form, line_formset, lang, from_order=from_order)


def _form_page(request, form, line_formset, lang, from_order=None, editing=None):
    offer_quick_add(form, request.user, lang)  # FB2-QUICKPARTY: + new supplier / customer / warehouse
    from fixed_assets.purchase_preview import dialog

    return render(
        request,
        "purchases/form.html",
        _context(request, form=form, line_formset=line_formset, can_post=True, item_catalog=item_catalog(sale_prices=False, purchase_prices=True), scan_words=scan_words(lang), tax_rates=rates_by_item(), units=units_catalog(purchase=True), from_order=from_order,
                 from_order_url=f"/purchases/orders/{from_order.pk}/" if from_order else "", editing=editing,
                 asset_dialog=dialog(lang, form, request.user, editing)),  # HG-159: None while the feature is off
    )


def _save_purchase_draft(request, form, line_formset, lang, from_order=None, replacing=None):
    """The one way a purchase draft is saved from the invoice form (new, an edited draft, or a posted invoice's correction).
    Returns the draft, or None with the error on the form. ``replacing``: {"id": ..., "posted": bool}: the invoice being
    edited, taken out (a draft) or cancelled (posted) first, under its lock, in the caller's transaction."""

    from orders.purchasing import link_receipt

    from . import drafts

    line_data = [row.cleaned_data for row in line_formset.forms if row.cleaned_data.get("item") is not None]
    from fixed_assets import purchase_posting
    from fixed_assets.purchase_preview import refuse as refuse_with_assets

    approvals, assets = None, [row.get("asset_treatment") == "asset" for row in line_data]
    try:
        if replacing is not None:  # HG-159: the asset details go with the old lines; the approvals of unchanged ones are carried over
            approvals = purchase_posting.approvals(replacing["id"])
            purchase_posting.check_fields(approvals, line_formset)
        if any(assets):
            refuse_with_assets(form.cleaned_data)
            for number, (row, asset) in enumerate(zip(line_data, assets), start=1):
                if asset and any(row.get(name) for name in ("serials", "batch_no", "expiry_date")):
                    raise ValidationError(purchase_posting.TRACKED.format(number=number))
        if replacing is not None:
            take = drafts.cancel_for_edit if replacing.get("posted") else drafts.take_out_for_edit
            replacing["before"] = take(replacing["id"], request.user, PurchaseLineFormSet.max_num, lang) if replacing.get("posted") \
                else take(replacing["id"], PurchaseLineFormSet.max_num, lang)
        line_data = convert_lines(line_data, "unit_purchase_price", lang)  # UNITS-001
        stock = iter(prepare_purchase_serials([row for row, asset in zip(line_data, assets) if not asset], lang))  # SERIAL-001; an asset is not in stock (HG-159)
        line_data = [row if asset else next(stock) for row, asset in zip(line_data, assets)]
        project, heading = form.cleaned_data.get("project"), form.cleaned_data.get("project_heading", "")
        direct = bool(form.cleaned_data.get("direct_to_site"))
        if direct:  # HG-152: the materials go straight to the project's site when the invoice posts
            from projects import delivery

            delivery.check_request(project, line_data, request.user, lang)
        elif project is not None and any(row["item"].is_stock_tracked for row in line_data):
            # The rule link_purchase enforces, said before anything is made, and the form stays as typed.
            raise ValidationError(STRINGS[lang]["project_stock"])

        def create():
            header = {key: value for key, value in form.cleaned_data.items() if key not in ("project", "project_heading", "direct_to_site")}
            invoice = create_purchase_draft_with_tax(header, line_data, request.user)
            attach_purchase_batches(invoice, line_data, request.user)  # BATCH-001
            attach_purchase_serials(invoice, line_data, request.user)
            if from_order is not None:  # T2: this invoice receives goods ordered on the purchase order
                link_receipt(from_order, invoice, request.user, lang)
            if direct:
                delivery.link(project, invoice, request.user)
            elif project is not None:  # a service invoice that is a cost of the project: the project page's own link, in this same transaction
                from projects.costs import link_purchase

                link_purchase(project, invoice, request.user, heading=heading, lang=lang)
            if not (replacing or {}).get("posted"):
                purchase_posting.keep_writer(invoice, approvals)
            purchase_posting.save_lines(invoice, line_data, request.user, before=approvals, lang=lang)  # HG-159: nothing without an asset line
            return invoice

        return form.create_with_fresh_number(create)  # UI-TRACK F12: atomic, retried on a taken PI- number
    except ValidationError as exc:
        add_form_error(form, exc, overrides={"remaining_due": STRINGS[lang]["overpaid"]})
        return None


def _after_save(request, invoice, lang, saved_word="saved"):
    # R2-6: "save and post" in one press; UI-TRACK F23: one message, "posted", unless posting failed.
    if request.POST.get("then") == "post":
        _post_now(request, invoice.pk, lang, saved_first=True)
    else:
        say_saved(request, STRINGS[lang][saved_word])
    return redirect(f"/purchases/{invoice.pk}/?lang={lang}")


def _edit_initial(invoice, lang):
    header, line_initial = _copy_initial(invoice, lang, editing=True)
    header.update(invoice_date=invoice.invoice_date, notes=invoice.notes)
    link = getattr(invoice, "project_purchase", None)
    if link is not None:
        header.update(project=link.project_id, project_heading=link.heading)
    delivery = getattr(invoice, "project_delivery", None)
    if delivery is not None:  # HG-152
        header.update(project=delivery.project_id, direct_to_site=True)
    return header, line_initial


def _edit_forms(request, lang, initial=None, own_number=""):
    if request.method == "POST":
        form = PurchaseDraftForm(request.POST, lang=lang, link_project=_projects_on(), own_number=own_number)
        line_formset = PurchaseLineFormSet(request.POST, prefix="lines", form_kwargs={"lang": lang})
    else:
        form = PurchaseDraftForm(lang=lang, initial=initial, link_project=_projects_on(), own_number=own_number)
        line_formset = PurchaseLineFormSet(prefix="lines", form_kwargs={"lang": lang}, initial=(initial or {}).get("_lines") or None)
    if vat_enabled():
        del form.fields["tax_amount"]
    return form, line_formset


@require_permission("purchases.create_purchase_invoice")
def invoice_edit(request, pk):
    """Edit a draft (the contracting client, 11 Dec 2026): the same form, filled from it; saving takes it out and saves the
    corrected one with its number, in one transaction (``purchases.drafts``)."""

    from django.db import transaction

    from . import drafts

    lang = _lang(request)
    draft = get_object_or_404(entity_scope.scope(PurchaseInvoice.objects.prefetch_related("lines__item"), entity_scope.PURCHASE_INVOICE), pk=pk)
    problems = drafts.edit_problems(draft, PurchaseLineFormSet.max_num, lang)
    if problems:
        messages.error(request, "; ".join(problems))
        return redirect(f"/purchases/{pk}/?lang={lang}")
    initial = None
    if request.method != "POST":
        header, line_initial = _edit_initial(draft, lang)
        initial = dict(header, invoice_number=draft.invoice_number, _lines=line_initial)
    form, line_formset = _edit_forms(request, lang, initial, own_number=draft.invoice_number)
    if request.method == "POST" and form.is_valid() and line_formset.is_valid():
        replacing = {"id": draft.pk}
        with transaction.atomic():
            invoice = _save_purchase_draft(request, form, line_formset, lang, replacing=replacing)
            if invoice is None:
                transaction.set_rollback(True)  # the draft stays exactly as it was
            else:
                drafts.record_edit(draft.pk, replacing["before"], invoice, request.user)
        if invoice is not None:
            return _after_save(request, invoice, lang, saved_word="draft_edited")
    return _form_page(request, form, line_formset, lang, editing=draft)


@require_permission("purchases.create_purchase_invoice")
def invoice_edit_posted(request, pk):
    """The owner corrects a posted purchase invoice in one step: saving cancels it (stock, cash and supplier-ledger rows
    reversed on its own date) and saves and posts the corrected one with a new number, in one transaction."""

    from django.core.exceptions import PermissionDenied
    from django.db import transaction

    from sales.short_sales import is_owner

    from . import drafts

    lang = _lang(request)
    if not is_owner(request.user):
        raise PermissionDenied(drafts.MESSAGES["en" if lang == "en" else "ar"]["owner_only"])
    invoice = get_object_or_404(entity_scope.scope(PurchaseInvoice.objects.prefetch_related("lines__item"), entity_scope.PURCHASE_INVOICE), pk=pk)
    problems = drafts.posted_edit_problems(invoice, PurchaseLineFormSet.max_num, lang, user=request.user)
    if problems:
        messages.error(request, "; ".join(problems))
        return redirect(f"/purchases/{pk}/?lang={lang}")
    initial = None
    if request.method != "POST":
        header, line_initial = _edit_initial(invoice, lang)
        note = (f"Corrects invoice {invoice.invoice_number}" if lang == "en" else f"بدل الفاتورة {invoice.invoice_number}")
        if invoice.notes:
            note = f"{note} — {invoice.notes}"
        initial = dict(header, notes=note, _lines=line_initial)  # a new number: left blank, the next one
    form, line_formset = _edit_forms(request, lang, initial)
    if request.method == "POST" and form.is_valid() and line_formset.is_valid():
        corrected = None
        with transaction.atomic():
            replacing = {"id": invoice.pk, "posted": True}
            corrected = _save_purchase_draft(request, form, line_formset, lang, replacing=replacing)
            if corrected is not None:
                try:
                    corrected = _post_invoice(corrected.pk, request.user, lang)
                except ValidationError as exc:
                    add_form_error(form, exc)
                    corrected = None
            if corrected is None:
                transaction.set_rollback(True)  # the old invoice stays posted, exactly as it was
            else:
                drafts.record_edit(invoice.pk, replacing["before"], corrected, request.user, posted=True)
        if corrected is not None:
            say_saved(request, STRINGS[lang]["posted_edited"].format(old=invoice.invoice_number, new=corrected.invoice_number))
            return redirect(f"/purchases/{corrected.pk}/?lang={lang}")
    return _form_page(request, form, line_formset, lang, editing=invoice)


@require_permission("purchases.create_purchase_invoice")
def invoice_delete(request, pk):
    from . import drafts

    lang = _lang(request)
    if request.method != "POST":
        return redirect(f"/purchases/{pk}/?lang={lang}")
    entity_scope.get_or_404(PurchaseInvoice, entity_scope.PURCHASE_INVOICE, pk=pk)  # another entity's draft stays a 404
    try:
        drafts.delete_purchase_draft(pk, request.user, lang)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        if not PurchaseInvoice.objects.filter(pk=pk).exists():
            return redirect(f"/purchases/?lang={lang}")
        return redirect(f"/purchases/{pk}/?lang={lang}")
    messages.success(request, STRINGS[lang]["draft_deleted"])
    return redirect(f"/purchases/?lang={lang}")

def _edit_flags(request, invoice):
    """The contracting client (11 Dec 2026): edit or delete a draft; the owner edits a posted invoice (purchases.drafts)."""

    from sales.short_sales import is_owner

    from . import drafts

    lang = _lang(request)
    may = user_has_permission(request.user, "purchases.create_purchase_invoice")
    return {
        "can_edit_draft": invoice.status == "draft" and may and not drafts.edit_problems(invoice, PurchaseLineFormSet.max_num, lang),
        "can_delete_draft": invoice.status == "draft" and may and not drafts.delete_problems(invoice, lang),
        "can_edit_posted": invoice.status == "posted" and may and is_owner(request.user) and not drafts.posted_edit_problems(invoice, PurchaseLineFormSet.max_num, lang, user=request.user),
        "edit_posted_owner_only": invoice.status == "posted" and may and not is_owner(request.user),  # said on the page, not a bare «not allowed»
    }


def _fits_form(invoice):
    """Codex #284: the invoice form takes a limited number of lines; a longer cancelled invoice (a big till sale) is not
    offered to be made again here, as saving it would fail."""

    return invoice.lines.count() <= PurchaseLineFormSet.max_num


def _copy_of(request):
    raw = request.GET.get("copy", "")
    if not raw.isdigit() or not user_has_permission(request.user, "purchases.view_purchase_invoices"):  # Codex #284: copying shows the invoice
        return None
    invoice = entity_scope.scope(PurchaseInvoice.objects.prefetch_related("lines__item"), entity_scope.PURCHASE_INVOICE).filter(pk=raw, status="cancelled").first()
    return invoice if invoice is not None and _fits_form(invoice) else None


def _copy_order(invoice):
    """The purchase order the cancelled purchase received, if any."""

    from orders.models import OrderReceiptLine

    return OrderReceiptLine.objects.filter(purchase_line__invoice=invoice).values_list("order_line__order_id", flat=True).first()


def _copy_initial(invoice, lang, editing=False):
    """FB-27 (Ahmed's note #27, undo): a cancelled purchase made again in one step, as a new draft to check and save.

    Codex #284: a tax typed by hand is kept, and each line keeps its batch number, expiry date and serials (the
    cancelled purchase's no longer count, so the new one registers them again, checked when it is saved)."""

    from batches.models import Batch

    header = {"supplier": invoice.supplier_id, "receiving_location": invoice.receiving_location_id, "cashbox": invoice.cashbox_id,
              "discount_amount": invoice.discount_amount, "tax_amount": invoice.tax_amount, "paid_now": invoice.paid_now,
              "notes": (f"Made again from cancelled invoice {invoice.invoice_number}" if lang == "en" else f"معمولة تاني من الفاتورة الملغية {invoice.invoice_number}")}
    batches = {batch.purchase_line_id: batch for batch in Batch.objects.filter(purchase_line__invoice=invoice)}
    # HG-159: the asset details come with the lines; their approval only on an edit, and only if nothing about them changes.
    from fixed_assets.purchase_posting import rows_of
    from fixed_assets.purchase_views import as_typed

    assets = {row.line_id: {"asset_treatment": "asset", "asset_plan": json.dumps(as_typed(row, sealed=editing), ensure_ascii=False) if row.useful_months else ""} for row in rows_of(invoice)}
    lines = []
    for line in invoice.lines.order_by("line_number"):
        batch = batches.get(line.pk)
        lines.append({"item": line.item, "description": line.description, "quantity": line.quantity, "unit_purchase_price": line.unit_purchase_price,
                      "line_discount_amount": line.line_discount_amount, "batch_no": batch.batch_no if batch else "",
                      "expiry_date": batch.expiry_date if batch else None,
                      "serials": ", ".join(line.serials.order_by("pk").values_list("serial", flat=True)), **assets.get(line.pk, {})})
    return header, lines


@require_permission("purchases.view_purchase_invoices")
def invoice_detail(request, pk):
    invoice = get_object_or_404(
        entity_scope.scope(PurchaseInvoice.objects.select_related("supplier", "receiving_location", "cashbox").prefetch_related("lines__item__category", "lines__asset_details__project", "returns"), entity_scope.PURCHASE_INVOICE),
        pk=pk,
    )
    from fixed_assets.purchase_views import on_invoice

    return render(
        request,
        "purchases/detail.html",
        _context(
            request,
            expiry_only=expiry_only(),  # AN8: a supermarket reads the expiry date, not a lot number
            invoice=invoice,
            line_table=_line_table(invoice, _lang(request)),
            can_post=user_has_permission(request.user, "purchases.create_purchase_invoice"),
            pay_url=_pay_url(request.user, invoice, _lang(request)),
            can_copy=invoice.status == "cancelled" and _fits_form(invoice),
            **_edit_flags(request, invoice),
            can_return=user_has_permission(request.user, "purchases.return_purchase"),
            # FB2-LABELS: goods just received usually need their price labels.
            can_labels=capability_enabled("barcode") and user_has_permission(request.user, "barcode.print_labels"),
            invoice_assets=on_invoice(invoice, request.user, _lang(request)),  # HG-159
            photos=_photos(invoice, request.user),  # A3 (HG-081): the supplier's invoice photo it was made from
        ),
    )


def _line_table(invoice, lang):
    """The invoice's lines with the category, project and store of each.

    Display only: no figure is worked out here. A column shows only when some line has a value for it (the project's only while the projects
    module is on; the page's heading already names it to everyone who may open the invoice). A line bought as a fixed asset shows the project
    that uses it (``asset``: that project carries its depreciation, not its price), which «تقرير بنود المشتريات» does not show; a service or
    an asset is received into no store."""

    from projects.names import projects_of
    from settings_core.templatetags.hesba_format import name_and_code

    show_projects = _projects_on()
    invoice_projects = projects_of(invoice) if show_projects else []
    rows = []
    for line in invoice.lines.all():
        details = getattr(line, "asset_details", None)
        projects = invoice_projects if details is None else [details.project] if show_projects and details.project is not None else []
        rows.append({"line": line, "category": name_and_code(line.item.category, lang)[0], "projects": projects, "asset": details is not None,
                     "store": invoice.receiving_location if details is None and line.item.is_stock_tracked else None})
    return {"rows": rows, "categories": any(row["category"] for row in rows), "projects": any(row["projects"] for row in rows),
            "stores": any(row["store"] for row in rows)}


def _pay_url(user, invoice, lang):
    """«سدّد» on a posted invoice: a shortcut to the payment screen that already exists, never a payment of its own.

    A subcontractor bill (SC-...) goes to its subcontract's payment form with the net payable (after retention and advance) prefilled, so the
    subcontract page counts the payment. Any other invoice opens the supplier payment form with the supplier chosen and the amount empty:
    ``remaining_due`` is fixed at posting and does not fall after later payments, so it is not a safe suggestion. None when the user may not pay."""

    from django.core.exceptions import ObjectDoesNotExist
    from django.urls import reverse

    if invoice.status != "posted" or not user_has_permission(user, "purchases.pay_supplier"):
        return None
    try:
        bill = invoice.subcontract_bill
    except ObjectDoesNotExist:
        bill = None
    if bill is None:
        return f"{reverse('purchases:payment_create')}?supplier={invoice.supplier_id}&lang={lang}"
    from projects.services import OPEN
    from settings_core.module_gate import closed_module

    project = bill.subcontract.project
    if closed_module("/projects/") is not None or project.status not in OPEN:  # the subcontract page offers its payment form only on an open project
        return None
    return f"{reverse('projects:subcontract', args=[project.pk, bill.subcontract_id])}?lang={lang}&pay={bill.pk}#sp-amount"


def _photos(invoice, user):
    """A3 (HG-081): the photos kept on this invoice (S1 attachments, without their bytes), as far as ``user`` may see them."""

    from django.core.exceptions import PermissionDenied

    from attachments.services import OwnerNotFound, attachments_for

    try:
        return list(attachments_for(invoice, user))
    except (PermissionDenied, OwnerNotFound):
        return []


@require_permission("purchases.create_purchase_invoice")
def invoice_post(request, pk):
    if request.method != "POST":
        return redirect("purchases:detail", pk=pk)
    lang = _lang(request)
    entity_scope.get_or_404(PurchaseInvoice, entity_scope.PURCHASE_INVOICE, pk=pk)
    _post_now(request, pk, lang)
    return redirect(f"/purchases/{pk}/?lang={lang}")


def _post_invoice(pk, user, lang):
    """The one way the invoice screens post a purchase: ``projects.delivery.post_with_delivery`` (HG-152), a service."""

    from projects.delivery import post_with_delivery

    return post_with_delivery(pk, user, lang)


def _post_now(request, pk, lang, saved_first=False):
    """Post the invoice; say so, or say why not. True when it posted."""

    try:
        _post_invoice(pk, request.user, lang)
    except ValidationError as exc:
        # Codex #233: one message either way; after "save and post" it also says the draft was kept.
        reason = "; ".join(exc.messages)
        messages.error(request, f"{STRINGS[lang]['saved']}; {reason}" if saved_first else reason)  # "; " so each part is still translated (ui_messages)
        return False
    say_saved(request, STRINGS[lang]["posted"])
    return True


@require_permission("purchases.return_purchase")
def invoice_cancel(request, pk):
    if request.method != "POST":
        return redirect("purchases:detail", pk=pk)
    lang = _lang(request)
    invoice = entity_scope.get_or_404(PurchaseInvoice, entity_scope.PURCHASE_INVOICE, pk=pk)
    if held(request, "purchases.cancel_invoice", pk, {"reason": request.POST.get("reason", "")}, invoice.invoice_number):  # FB-27
        return redirect(f"/purchases/{pk}/?lang={lang}")
    try:
        from projects.delivery import cancel_with_delivery  # HG-152: a delivered invoice gives its site issue back first

        cancel_with_delivery(pk, request.user, request.POST.get("reason", ""), lang)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, STRINGS[lang]["cancelled"])
    return redirect(f"/purchases/{pk}/?lang={lang}")


@require_permission("purchases.return_purchase")
def return_create(request, pk):
    invoice = get_object_or_404(
        entity_scope.scope(PurchaseInvoice.objects.select_related("supplier", "receiving_location", "cashbox").prefetch_related("lines__item"), entity_scope.PURCHASE_INVOICE),
        pk=pk,
    )
    lang = _lang(request)
    form = PurchaseReturnForm(request.POST or None, lang=lang)
    # UI-TRACK F15: one row per line of the invoice, not five empty pickers.
    line_formset = return_table(PurchaseReturnTableFormSet, invoice, request.POST or None, lang, "purchase_return")
    if request.method == "POST" and form.is_valid() and line_formset.is_valid():
        line_data = [dict(row, asset_units=request.POST.getlist(f"asset_units-{row['source_line'].pk}")) for row in chosen_lines(line_formset)]  # HG-159
        try:
            purchase_return = form.create_with_fresh_number(lambda: create_purchase_return(  # UI-TRACK F09
                source_invoice_id=invoice.pk,
                lines=line_data,
                user=request.user,
                **form.cleaned_data,
            ))
        except ValidationError as exc:
            add_form_error(form, exc)
        else:
            messages.success(request, STRINGS[lang]["return_saved"])
            return redirect(f"/purchases/returns/{purchase_return.pk}/?lang={lang}")
    from fixed_assets.purchase_views import returnable

    asset_units = returnable(invoice)  # HG-159: the units still in use, to choose which go back
    for line, units in asset_units:
        for asset in units:
            asset.chosen = str(asset.pk) in request.POST.getlist(f"asset_units-{line.pk}")
    return render(
        request,
        "purchases/return_form.html",
        _context(request, invoice=invoice, form=form, line_formset=line_formset, asset_units=asset_units),
    )


@require_permission("purchases.view_purchase_invoices")
def return_detail(request, pk):
    purchase_return = get_object_or_404(
        PurchaseReturn.objects.select_related(
            "source_invoice__supplier", "source_invoice__receiving_location", "source_invoice__cashbox"
        ).prefetch_related("lines__source_line__item").filter(entity_scope.q(entity_scope.PURCHASE_RETURN)),
        pk=pk,
    )
    return render(
        request,
        "purchases/return_detail.html",
        _context(
            request,
            purchase_return=purchase_return,
            can_reverse=user_has_permission(request.user, "purchases.return_purchase"),
            reversal_form=PurchaseReturnReversalForm(lang=_lang(request)),
        ),
    )


@require_permission("purchases.return_purchase")
def return_cancel(request, pk):
    if request.method != "POST":
        return redirect("purchases:return_detail", pk=pk)
    lang = _lang(request)
    purchase_return = entity_scope.get_or_404(PurchaseReturn, entity_scope.PURCHASE_RETURN, pk=pk)
    form = PurchaseReturnReversalForm(request.POST, lang=lang)
    if form.is_valid() and held(request, "purchases.reverse_return", pk, form.cleaned_data, purchase_return.return_number):  # FB-27
        return redirect(f"/purchases/returns/{pk}/?lang={lang}")
    if form.is_valid():
        try:
            cancel_purchase_return(pk, user=request.user, **form.cleaned_data)
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        else:
            messages.success(request, STRINGS[lang]["return_reversed"])
    else:
        messages.error(request, "; ".join(error for errors in form.errors.values() for error in errors))
    return redirect(f"/purchases/returns/{pk}/?lang={lang}")


@require_permission("purchases.pay_supplier")
def payment_list(request):
    queryset = entity_scope.scope(SupplierPayment.objects.select_related("supplier", "cashbox", "created_by"), entity_scope.SUPPLIER_PAYMENT)
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if query:
        queryset = queryset.filter(
            Q(payment_number__icontains=query) | Q(supplier__name__icontains=query)
        )
    if status in {"posted", "cancelled"}:
        queryset = queryset.filter(status=status)
    else:
        status = ""
        if not shows_cancelled(request):  # HG-145: a cancelled document is hidden unless asked for («اعرض الملغي»)
            queryset = without_cancelled_documents(queryset)
    lang = _lang(request)
    page = page_of(request, queryset)
    return render(
        request,
        "payments/list.html",
        _context(
            request,
            page=page,
            query=query,
            status_filter=status,
            saved_actions=payment_actions(request, lang, "supplier"),  # UX Wave 2: the receipt and the next one
            title=STRINGS[lang]["payments"],
            new_label=STRINGS[lang]["new_payment"],
            create_url="purchases:payment_create",
            cancel_url="purchases:payment_cancel",
            party_kind="supplier",
        ),
    )


@require_permission("purchases.pay_supplier")
def payment_create(request):
    lang = _lang(request)
    if request.method == "POST":
        form = SupplierPaymentForm(request.POST, lang=lang)
        if form.is_valid():
            try:
                payment = form.create_with_fresh_number(lambda: record_supplier_payment(user=request.user, **form.cleaned_data))  # UI-TRACK F08
            except ValidationError as exc:
                add_form_error(form, exc)
            else:
                from settings_core.saved_toast import amount_text, say_saved

                say_saved(request, (f"Paid {amount_text(payment.amount, lang)} to «{payment.supplier.name}» ({payment.payment_number})" if lang == "en"
                                    else f"اتسجل دفع {amount_text(payment.amount, lang)} لـ«{payment.supplier.name}» ({payment.payment_number})"))
                return redirect(f"/purchases/payments/?lang={lang}&saved={payment.pk}")
    else:
        form = SupplierPaymentForm(lang=lang, initial=_party_initial(request, "supplier"))
    from parties.views import due_on_form, may_see_balance

    return render(
        request,
        "payments/form.html",
        _context(
            request,
            form=form,
            title=STRINGS[lang]["new_payment"],
            back_url="purchases:payments",
            # UX Wave 2: «مستحق ليه …» with a «المبلغ كله» chip, as on the collection form.
            party_kind="supplier",
            show_due=may_see_balance(request.user, "supplier"),
            due=due_on_form(request.user, "supplier", form["supplier"].value(), form.fields["supplier"].queryset),
            submit_label="Record the payment" if lang == "en" else "سجّل الدفعة",
        ),
    )


@require_permission("purchases.pay_supplier")
def payment_cancel(request, pk):
    if request.method != "POST":
        return redirect("purchases:payments")
    lang = _lang(request)
    payment = entity_scope.get_or_404(SupplierPayment, entity_scope.SUPPLIER_PAYMENT, pk=pk)
    if held(request, "purchases.cancel_payment", pk, {"reason": request.POST.get("reason", "")}, payment.payment_number):  # FB-27
        return redirect(f"/purchases/payments/?lang={lang}")
    try:
        cancel_supplier_payment(pk, request.user, request.POST.get("reason", ""))
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, STRINGS[lang]["payment_cancelled"])
    return redirect(f"/purchases/payments/?lang={lang}")
