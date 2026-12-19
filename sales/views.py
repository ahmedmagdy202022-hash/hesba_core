import logging
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from barcode.services import item_catalog, scan_words
from master_data.quick import offer_quick_add
from pricing.services import price_book
from loyalty import services as loyalty
from promotions import services as promotions
from taxes.services import create_sales_draft_with_tax, rates_by_item, vat_enabled
from serials.services import attach_sale_serials, check_invoice_serials, prepare_sale_serials
from units.services import convert_lines, units_catalog
from approvals.gate import held
from config.cancelled import shows_cancelled, without_cancelled_documents
from permissions.decorators import require_permission
from entities import scope as entity_scope
from permissions.services import user_has_permission
from config.return_table import chosen_lines, return_table

from .forms import (
    CustomerPaymentForm,
    SalesDraftForm,
    SalesLineFormSet,
    SalesReturnForm,
    SalesReturnTableFormSet,
    SalesReturnReversalForm,
)
from .models import CustomerPayment, SalesInvoice, SalesReturn
from .return_reasons import return_reasons
from . import drafts
from .services import (
    cancel_customer_payment,
    cancel_posted_sales_invoice,
    cancel_sales_return,
    create_sales_return,
    post_sales_invoice,
    record_customer_payment,
)
from config.form_errors import add_form_error
from config.money import money_round
from config.paging import page_of
from settings_core.saved_toast import payment_actions


STRINGS = {
    "ar": {
        "page_title": "المبيعات",
        "invoices": "فواتير البيع",
        "new": "فاتورة بيع جديدة",
        "search": "بحث",
        "empty": "مفيش فواتير بيع بالفلاتر دي.",
        "save_draft": "حفظ المسودة",
        "lines": "بنود الفاتورة",
        "post": "ترحيل الفاتورة",
        "cancel": "إلغاء وعكس الفاتورة",
        "back": "العودة للمبيعات",
        "saved": "تم حفظ مسودة فاتورة البيع.",
        "overpaid": "المدفوع أكبر من إجمالي الفاتورة",
        "posted": "تم ترحيل فاتورة البيع.",
        "cancelled": "تم إلغاء فاتورة البيع وعكس آثارها.",
        "language": "English",
        "dashboard": "لوحة القيادة",
        "all": "كل الحالات",
        "collections": "تحصيلات العملاء",
        "new_collection": "تحصيل جديد من عميل",
        "collection_saved": "تم تسجيل تحصيل العميل.",
        "collection_cancelled": "تم إلغاء تحصيل العميل وعكس آثاره.",
        "new_return": "مرتجع بيع جديد",
        "return_saved": "تم ترحيل مرتجع البيع.",
        "return_reversed": "تم عكس مرتجع البيع.",
        "edit_draft": "تعديل المسودة",
        "delete_draft": "حذف المسودة",
        "draft_edited": "تم حفظ التعديل على المسودة.",
        "draft_deleted": "تم حذف المسودة.",
        "edit_posted": "تعديل الفاتورة",
        "edit_posted_note": "لما تحفظ، الفاتورة دي هتتلغي وتتعمل بدلها فاتورة جديدة مترحّلة برقم جديد. المخزن والخزنة وحساب العميل هيتظبطوا لوحدهم.",
        "posted_edited": "تم تعديل الفاتورة: {old} اتلغت واتعملت بدلها {new}.",
    },
    "en": {
        "page_title": "Sales",
        "invoices": "Sales invoices",
        "new": "New sales invoice",
        "search": "Search",
        "empty": "No matching sales invoices.",
        "save_draft": "Save draft",
        "lines": "Invoice lines",
        "post": "Post invoice",
        "cancel": "Cancel and reverse invoice",
        "back": "Back to sales",
        "saved": "Sales draft saved.",
        "overpaid": "Paid now is more than the invoice total",
        "posted": "Sales invoice posted.",
        "cancelled": "Sales invoice cancelled and reversed.",
        "language": "العربية",
        "dashboard": "Dashboard",
        "all": "All statuses",
        "collections": "Customer collections",
        "new_collection": "New customer collection",
        "collection_saved": "Customer collection recorded.",
        "collection_cancelled": "Customer collection cancelled and reversed.",
        "new_return": "New sales return",
        "return_saved": "Sales return posted.",
        "return_reversed": "Sales return reversed.",
        "edit_draft": "Edit draft",
        "delete_draft": "Delete draft",
        "draft_edited": "Draft changes saved.",
        "draft_deleted": "Draft deleted.",
        "edit_posted": "Edit invoice",
        "edit_posted_note": "Saving cancels this invoice and posts a corrected one with a new number. Stock, the cashbox and the customer's account follow on their own.",
        "posted_edited": "Invoice corrected: {old} was cancelled and replaced by {new}.",
    },
}


def _lang(request):
    return "en" if request.GET.get("lang") == "en" or request.POST.get("lang") == "en" else "ar"


def _party_initial(request, field):
    """PARTY-001: "New invoice" / "Collect" from a party card pre-selects that party."""

    value = request.GET.get(field) or ""
    return {field: value} if value.isdigit() else None


def _activity_invoices(lang):
    """AUDIT-3: the sales list is titled in the activity's own words ("Orders &
    bills" in a restaurant); a shop keeps "Sales invoices"."""

    from settings_core.vocabulary import BASE, term

    words = term("operations", lang)
    return {"invoices": words} if words != BASE["operations"][lang] else {}


def _context(request, **extra):
    from settings_core.vocabulary import term

    lang = _lang(request)
    context = {
        "lang": lang,
        "dir": "ltr" if lang == "en" else "rtl",
        # AUDIT-3: "new order" in a restaurant, "new visit bill" in a clinic...
        "words": dict(STRINGS[lang], new=term("new_sale", lang), back_list=term("back_to_sales", lang), **_activity_invoices(lang)),
        "section": "sales",
        "page_title": STRINGS[lang]["page_title"],
    }
    context.update(extra)
    return context


@require_permission("sales.view_sales_invoices")
def invoice_list(request):
    queryset = entity_scope.scope(SalesInvoice.objects.select_related("customer", "selling_location", "cashbox").prefetch_related("lines__item"), entity_scope.SALES_INVOICE)  # «البيان»
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    can_return = user_has_permission(request.user, "sales.return_sale")
    # UX Wave 2: "Return" from the «⋯» menu (here or at the till) lands here to pick the invoice; a return is always made from one.
    pick_return = can_return and request.GET.get("pick") == "return"
    if pick_return and "status" not in request.GET:
        status = "posted"
    if query:
        queryset = queryset.filter(
            Q(invoice_number__icontains=query) | Q(customer__name__icontains=query)
        )
    if status in {"draft", "posted", "cancelled"}:
        queryset = queryset.filter(status=status)
    else:
        status = ""
        if not shows_cancelled(request):  # HG-145: a cancelled document is hidden unless asked for («اعرض الملغي»)
            queryset = without_cancelled_documents(queryset)
    page = page_of(request, queryset)
    invoices = list(page.object_list)
    settled = _settled_on(invoices)
    for invoice in invoices:  # display only: what is still to collect after a deposit / paid link / gift card (HG-069); nothing is stored
        invoice.outstanding = money_round(invoice.remaining_due - settled.get(invoice.pk, 0)) if invoice.status == "posted" else invoice.remaining_due
    return render(request, "sales/list.html", _context(request, page=page, invoices=invoices, query=query, status_filter=status,
                                                      filter_count=int(bool(query)) + int(bool(status)), pick_return=pick_return, can_return=can_return,
                                                      can_create=user_has_permission(request.user, "sales.create_sales_invoice")))


def _pay_full_amount(header, lines):
    """The total the draft below will charge (lines after the promotion, less the discount and points, plus VAT), for
    the "pay it all" button. Reads the figures only; ``create_sales_draft`` still works out and checks its own."""

    subtotal = sum((money_round(line["quantity"] * line["unit_sale_price"] - (line.get("line_discount_amount") or 0)) for line in lines), Decimal("0"))
    if vat_enabled():
        from taxes.services import compute_lines

        tax = money_round(sum((row[3] for row in compute_lines(lines)), Decimal("0")))
    else:
        tax = header.get("tax_amount") or Decimal("0")
    return max(money_round(subtotal - (header.get("discount_amount") or 0) + tax), Decimal("0"))


@require_permission("sales.create_sales_invoice")
def invoice_create(request):
    from orders.services import invoice_initial, order_for_invoice
    from pharmacy import services as pharmacy

    lang = _lang(request)
    source = request.POST if request.method == "POST" else request.GET
    from_order = order_for_invoice(request.user, source.get("order"))  # T1
    from_prescription = None if from_order is not None else pharmacy.prescription_for_invoice(request.user, source.get("prescription"), saving=request.method == "POST")  # T10
    if request.method == "POST":
        form = SalesDraftForm(request.POST, lang=lang, link_project=_projects_on())
        if vat_enabled():
            del form.fields["tax_amount"]  # TAX-001: charged per line from item rates
        line_formset = SalesLineFormSet(request.POST, prefix="lines", form_kwargs={"lang": lang})
        if form.is_valid() and line_formset.is_valid():
            invoice = _save_sales_draft(request, form, line_formset, lang, from_order, from_prescription)
            if invoice is not None:
                return _after_save(request, invoice, lang)
    else:
        initial = _party_initial(request, "customer") or {}
        line_initial, copy_points, copy_coupon = [], "", ""
        copy = _copy_of(request) if from_order is None and from_prescription is None else None
        if copy is not None:  # FB-27 (undo): a cancelled invoice back as a new draft
            copy_header, line_initial, copy_points, copy_coupon = _copy_initial(copy, lang)
            initial.update(copy_header)
            # Codex #284: the cancelled invoice gave its order's quantities back; the new one takes them again on saving
            from_order = order_for_invoice(request.user, _copy_order(copy))
            if from_order is None:  # Codex #284: likewise the prescription it dispensed, through the usual checks
                from_prescription = pharmacy.prescription_for_invoice(request.user, _copy_prescription(copy))
        elif from_order is not None:  # T1: what is left on the order, at the order's prices
            order_header, line_initial = invoice_initial(from_order, lang)
            initial.update({key: getattr(value, "pk", value) for key, value in order_header.items()})
        elif from_prescription is not None:  # T10: the prescription's drugs, at the customer's price
            rx_header, line_initial = pharmacy.invoice_initial(from_prescription, lang)
            initial.update({key: getattr(value, "pk", value) for key, value in rx_header.items()})
        if not initial.get("customer"):
            from settings_core.setup_services import enabled_modules

            if "customers" not in enabled_modules():  # AUDIT-3: a restaurant sells to walk-ins
                from .pos import walk_in_customer

                initial["customer"] = walk_in_customer().pk
        form = SalesDraftForm(lang=lang, initial=initial, link_project=_projects_on())
        if vat_enabled():
            del form.fields["tax_amount"]
        line_formset = SalesLineFormSet(prefix="lines", form_kwargs={"lang": lang}, initial=line_initial or None)
    return _form_page(request, form, line_formset, lang, from_order=from_order, from_prescription=from_prescription,
                      coupon=request.POST.get("coupon", "") if request.method == "POST" else copy_coupon,
                      redeem_points=request.POST.get("redeem_points", "") if request.method == "POST" else copy_points)


def _form_page(request, form, line_formset, lang, from_order=None, from_prescription=None, coupon="", redeem_points="", editing=None):
    offer_quick_add(form, request.user, lang)  # FB2-QUICKPARTY: + new supplier / customer / warehouse
    return render(request, "sales/form.html", _context(request, form=form, line_formset=line_formset, can_post=True, item_catalog=item_catalog(sale_prices=True, purchase_prices=False), scan_words=scan_words(lang), price_book=price_book(), tax_rates=rates_by_item(), units=units_catalog(), from_order=from_order, from_prescription=from_prescription,
                                                      promotions_on=promotions.enabled(), running_promotions=promotions.running() if promotions.enabled() else [],
                                                      coupon=coupon, pay_full="1" if request.method == "POST" and request.POST.get("pay_full") == "1" else "", loyalty_on=loyalty.enabled(), loyalty_rules=loyalty.rules() if loyalty.enabled() else None,
                                                      redeem_points=redeem_points, editing=editing))


@require_permission("sales.create_sales_invoice")
def invoice_edit(request, pk):
    """Edit a draft (Ahmed, 10 Dec 2026): the same form as a new invoice, filled from the draft. Saving takes the draft
    out and saves the corrected one with its number, in one transaction (``sales.drafts``)."""

    lang = _lang(request)
    draft = get_object_or_404(entity_scope.scope(SalesInvoice.objects.prefetch_related("lines__item"), entity_scope.SALES_INVOICE), pk=pk)
    problems = drafts.edit_problems(draft, SalesLineFormSet.max_num, lang)
    if problems:
        messages.error(request, "; ".join(problems))
        return redirect(f"/sales/{pk}/?lang={lang}")
    if request.method == "POST":
        form = SalesDraftForm(request.POST, lang=lang, own_number=draft.invoice_number, link_project=_projects_on())
        if vat_enabled():
            del form.fields["tax_amount"]
        line_formset = SalesLineFormSet(request.POST, prefix="lines", form_kwargs={"lang": lang})
        if form.is_valid() and line_formset.is_valid():
            replacing = {"id": draft.pk}
            with transaction.atomic():
                invoice = _save_sales_draft(request, form, line_formset, lang, replacing=replacing)
                if invoice is None:
                    transaction.set_rollback(True)  # the draft stays exactly as it was
                else:
                    drafts.record_edit(draft.pk, replacing["before"], invoice, request.user)
            if invoice is not None:
                return _after_save(request, invoice, lang, saved_word="draft_edited")  # posting, if asked, after the edit committed
        coupon, points = request.POST.get("coupon", ""), request.POST.get("redeem_points", "")
    else:
        header, line_initial, points, coupon = _copy_initial(draft, lang)
        header.update(invoice_number=draft.invoice_number, invoice_date=draft.invoice_date, notes=draft.notes,
                      project=getattr(getattr(draft, "project_link", None), "project_id", None))
        form = SalesDraftForm(lang=lang, initial=header, own_number=draft.invoice_number, link_project=_projects_on())
        if vat_enabled():
            del form.fields["tax_amount"]
        line_formset = SalesLineFormSet(prefix="lines", form_kwargs={"lang": lang}, initial=line_initial or None)
    return _form_page(request, form, line_formset, lang, coupon=coupon, redeem_points=points, editing=draft)


@require_permission("sales.create_sales_invoice")
def invoice_edit_posted(request, pk):
    """The contracting client (11 Dec 2026): the owner corrects a posted invoice in one step. The same form, filled from
    it; saving cancels it (its stock, cash and customer-ledger rows reversed on its own date) and saves and posts the
    corrected one with a new number, in one transaction (``sales.drafts``). The old one stays, cancelled, for the record."""

    from django.core.exceptions import PermissionDenied

    from serials.services import check_invoice_serials
    from shifts.gate import require_open_shift

    from .short_sales import is_owner

    lang = _lang(request)
    if not is_owner(request.user):
        raise PermissionDenied(drafts.MESSAGES["en" if lang == "en" else "ar"]["owner_only"])
    invoice = get_object_or_404(entity_scope.scope(SalesInvoice.objects.prefetch_related("lines__item"), entity_scope.SALES_INVOICE), pk=pk)
    problems = drafts.posted_edit_problems(invoice, SalesLineFormSet.max_num, lang, user=request.user)
    if problems:
        messages.error(request, "; ".join(problems))
        return redirect(f"/sales/{pk}/?lang={lang}")
    if request.method == "POST":
        form = SalesDraftForm(request.POST, lang=lang, link_project=_projects_on())  # a new number: left blank, the next one
        if vat_enabled():
            del form.fields["tax_amount"]
        line_formset = SalesLineFormSet(request.POST, prefix="lines", form_kwargs={"lang": lang})
        if form.is_valid() and line_formset.is_valid():
            corrected = None
            try:
                require_open_shift(request.user, lang)  # AN4: the corrected invoice is posted, so a shift must be open
            except ValidationError as exc:
                add_form_error(form, exc)
            else:
                with transaction.atomic():
                    try:
                        before = drafts.cancel_for_edit(pk, request.user, SalesLineFormSet.max_num, lang)
                    except ValidationError as exc:
                        add_form_error(form, exc)
                    else:
                        corrected = _save_sales_draft(request, form, line_formset, lang)
                        if corrected is not None:
                            try:
                                check_invoice_serials(corrected, lang)
                                # Codex on #514: the posted instance, so the correction's audit records it as posted.
                                corrected = post_sales_invoice(corrected.pk, request.user, allow_short=request.POST.get("allow_short") == "1", short_source="invoice")
                            except ValidationError as exc:
                                add_form_error(form, exc)
                                corrected = None
                    if corrected is None:
                        transaction.set_rollback(True)  # the old invoice stays posted, exactly as it was
                    else:
                        drafts.record_posted_edit(pk, before, corrected, request.user)
            if corrected is not None:
                messages.success(request, STRINGS[lang]["posted_edited"].format(old=invoice.invoice_number, new=corrected.invoice_number))
                return redirect(f"/sales/{corrected.pk}/?lang={lang}")
        coupon, points = request.POST.get("coupon", ""), request.POST.get("redeem_points", "")
    else:
        header, line_initial, points, coupon = _copy_initial(invoice, lang)
        note = f"Corrects invoice {invoice.invoice_number}" if lang == "en" else f"بدل الفاتورة {invoice.invoice_number}"
        header.update(invoice_date=invoice.invoice_date, notes=f"{note} — {invoice.notes}" if invoice.notes else note,
                      project=getattr(getattr(invoice, "project_link", None), "project_id", None))
        form = SalesDraftForm(lang=lang, initial=header, link_project=_projects_on())
        if vat_enabled():
            del form.fields["tax_amount"]
        line_formset = SalesLineFormSet(prefix="lines", form_kwargs={"lang": lang}, initial=line_initial or None)
    return _form_page(request, form, line_formset, lang, coupon=coupon, redeem_points=points, editing=invoice)


@require_permission("sales.create_sales_invoice")
def invoice_delete(request, pk):
    lang = _lang(request)
    if request.method != "POST":
        return redirect(f"/sales/{pk}/?lang={lang}")
    entity_scope.get_or_404(SalesInvoice, entity_scope.SALES_INVOICE, pk=pk)  # another entity's draft stays a 404
    try:
        drafts.delete_sales_draft(pk, request.user, lang)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        if not SalesInvoice.objects.filter(pk=pk).exists():  # pressed twice: the first press deleted it
            return redirect(f"/sales/?lang={lang}")
        return redirect(f"/sales/{pk}/?lang={lang}")
    messages.success(request, STRINGS[lang]["draft_deleted"])
    return redirect(f"/sales/?lang={lang}")

def _save_sales_draft(request, form, line_formset, lang, from_order=None, from_prescription=None, replacing=None):
    """The one way a sales draft is saved from the invoice form (new, or an edited draft). Returns the draft, or None
    with the error on the form. ``replacing``: the draft being edited, taken out first under its lock in the caller's
    transaction (so its points no longer count as set aside), its number then given to the corrected one."""

    from orders.services import link_invoice
    from pharmacy import services as pharmacy

    line_data = [row.cleaned_data for row in line_formset.forms if row.cleaned_data.get("item") is not None]
    try:
        if replacing is not None:
            replacing["before"] = drafts.take_out_for_edit(replacing["id"], SalesLineFormSet.max_num, lang)
        line_data = convert_lines(line_data, "unit_sale_price", lang)  # UNITS-001
        line_data = prepare_sale_serials(line_data, lang)  # SERIAL-001
        # T5; S6 (HG-071): a members-only promotion counts for the invoice's customer's active contract
        line_data, promotion, promotion_off = promotions.apply(line_data, coupon=request.POST.get("coupon"), lang=lang,
                                                               customer=form.cleaned_data.get("customer"))
        # T6: points spent go on top of the invoice's own discount; the spending is booked when it is posted.
        points, points_off = loyalty.redeem(form.cleaned_data.get("customer"), request.POST.get("redeem_points"), loyalty.lines_total(line_data), lang)
        if points:
            form.cleaned_data["discount_amount"] = (form.cleaned_data.get("discount_amount") or 0) + points_off
        if request.POST.get("pay_full") == "1":  # "pay it all": the page's figure may predate the promotion, so paid now follows the server's total
            form.cleaned_data["paid_now"] = _pay_full_amount(form.cleaned_data, line_data)
        project = form.cleaned_data.get("project")

        def create():
            header = {key: value for key, value in form.cleaned_data.items() if key != "project"}  # read here: a retry renumbers cleaned_data
            invoice = create_sales_draft_with_tax(header, line_data, request.user)
            attach_sale_serials(invoice, line_data)
            promotions.record(invoice, promotion, promotion_off, request.POST.get("coupon"))  # T5: for the promotions report
            loyalty.remember(invoice, points, points_off)  # T6
            if from_order is not None:  # T1: this invoice takes its quantities off the order
                link_invoice(from_order, invoice, request.user, lang)
            if from_prescription is not None:  # T10: this invoice dispenses the prescription
                pharmacy.link_dispense(from_prescription, invoice, request.user, lang)
            if project is not None:  # the project page's own link, in this same transaction (customer and entity checked there)
                from projects.services import link_invoice as link_project

                link_project(project, invoice, request.user, lang)
            return invoice

        return form.create_with_fresh_number(create)  # AUTONUM: atomic, retried on a taken number
    except ValidationError as exc:
        add_form_error(form, exc, overrides={"remaining_due": STRINGS[lang]["overpaid"]})  # remaining_due < 0 only when paid now is above the total; form.add_error(None, exc) used to 500 on it
        return None


def _after_save(request, invoice, lang, saved_word="saved"):
    # R2-6: "save and post" in one press; UI-TRACK F23: one message, "posted", unless posting failed.
    if request.POST.get("then") == "post":
        _post_now(request, invoice.pk, lang, saved_first=True)
    else:
        messages.success(request, STRINGS[lang][saved_word])
    return redirect(f"/sales/{invoice.pk}/?lang={lang}")


def _owner(user):
    from .short_sales import is_owner

    return is_owner(user)


def _projects_on():
    """«المشروع» on the invoice form: only while the projects module is on (as on the purchase form)."""

    from settings_core.module_gate import closed_module

    return closed_module("/projects/") is None


def _fits_form(invoice):
    """Codex #284: the invoice form takes a limited number of lines; a longer cancelled invoice (a big till sale) is not
    offered to be made again here, as saving it would fail."""

    return invoice.lines.count() <= SalesLineFormSet.max_num


def _copy_of(request):
    raw = request.GET.get("copy", "")
    if not raw.isdigit() or not user_has_permission(request.user, "sales.view_sales_invoices"):  # Codex #284: copying shows the invoice
        return None
    invoice = entity_scope.scope(SalesInvoice.objects.prefetch_related("lines__item"), entity_scope.SALES_INVOICE).filter(pk=raw, status="cancelled").first()
    return invoice if invoice is not None and _fits_form(invoice) else None


def _copy_order(invoice):
    """The sales order the cancelled invoice delivered, if any."""

    from orders.models import OrderInvoiceLine

    return OrderInvoiceLine.objects.filter(sales_line__invoice=invoice).values_list("order_line__order_id", flat=True).first()


def _copy_prescription(invoice):
    """The prescription the cancelled invoice dispensed, if any."""

    from pharmacy.models import PrescriptionInvoice

    return PrescriptionInvoice.objects.filter(invoice=invoice).values_list("prescription_id", flat=True).first()


def _copy_initial(invoice, lang):
    """FB-27 (Ahmed's note #27, undo): a cancelled sale is never brought back to life, but it can be made again in one
    step: the same customer, warehouse, cashbox, discount, payment and lines, as a new draft to check and save.

    Returns ``(header, lines, points, coupon)``. Codex #284: the points the cancelled sale spent (given back when it was
    cancelled) come apart from its discount, so the new draft spends them again through the usual check; a tax typed
    by hand is kept; a tracked line keeps its serials, checked again when the draft is saved."""

    from loyalty.models import InvoiceRedemption
    from promotions.models import InvoicePromotion

    redemption = InvoiceRedemption.objects.filter(invoice=invoice).first()
    # Codex #284: a promotion's discount is worked out again when the copy is saved, once, as it was the first time;
    # copying it onto the lines as well would let the promotion apply on top of itself. Its coupon is filled in again.
    promotion = InvoicePromotion.objects.filter(invoice=invoice).first()
    points_off = redemption.amount if redemption is not None else 0
    header = {"customer": invoice.customer_id, "selling_location": invoice.selling_location_id, "cashbox": invoice.cashbox_id,
              "discount_amount": max(invoice.discount_amount - points_off, 0), "tax_amount": invoice.tax_amount,
              "paid_now": invoice.paid_now, "salesperson": invoice.salesperson_id,
              "notes": (f"Made again from cancelled invoice {invoice.invoice_number}" if lang == "en" else f"معمولة تاني من الفاتورة الملغية {invoice.invoice_number}")}
    lines = [{"item": line.item, "description": line.description, "quantity": line.quantity, "unit_sale_price": line.unit_sale_price,
              "line_discount_amount": line.line_discount_amount,
              "serials": ", ".join(row.serial.serial for row in line.serials.select_related("serial").order_by("pk"))}
             for line in invoice.lines.order_by("line_number")]
    if promotion is not None:
        # Codex #284: only the promotion's own share comes off: a line whose discount is what the promotion gives it is
        # cleared, and a discount typed by hand on another line stays (the promotion never touched those lines).
        from promotions.services import discounts

        offs = discounts(promotion.promotion, [dict(row, line_discount_amount=0) for row in lines])
        for row, off in zip(lines, offs):
            if off and row["line_discount_amount"] == off:
                row["line_discount_amount"] = 0
    return header, lines, (str(redemption.points) if redemption is not None else ""), (promotion.coupon_code if promotion is not None else "")


@require_permission("sales.view_sales_invoices")
def invoice_detail(request, pk):
    invoice = get_object_or_404(
        entity_scope.scope(SalesInvoice.objects.select_related("customer", "selling_location", "cashbox").prefetch_related("lines__item", "returns"), entity_scope.SALES_INVOICE),
        pk=pk,
    )
    return render(
        request,
        "sales/detail.html",
        _context(
            request,
            invoice=invoice,
            can_view_cost=user_has_permission(request.user, "inventory.view_cost"),
            can_view_profit=user_has_permission(request.user, "reports.view_profit_report"),
            can_post=user_has_permission(request.user, "sales.create_sales_invoice"),
            can_copy=invoice.status == "cancelled" and _fits_form(invoice),
            # Ahmed, 10 Dec 2026: a draft can be edited or deleted unless something else leans on it (sales.drafts)
            can_edit_draft=invoice.status == "draft" and user_has_permission(request.user, "sales.create_sales_invoice") and not drafts.edit_problems(invoice, SalesLineFormSet.max_num, _lang(request)),
            can_delete_draft=invoice.status == "draft" and user_has_permission(request.user, "sales.create_sales_invoice") and not drafts.delete_problems(invoice, _lang(request)),
            can_edit_posted=invoice.status == "posted" and _owner(request.user) and not drafts.posted_edit_problems(invoice, SalesLineFormSet.max_num, _lang(request), user=request.user),
            edit_posted_owner_only=invoice.status == "posted" and user_has_permission(request.user, "sales.create_sales_invoice") and not _owner(request.user),
            can_return=user_has_permission(request.user, "sales.return_sale"),
            einvoice_problems=_einvoice_problems(invoice, _lang(request)),
            short_box=_short_box(invoice, request.user),
            applied=_applied(invoice),
        ),
    )


def _settled_on(invoices):
    """HG-069: {invoice_id: amount settled by posted payments} for the posted invoices of a page."""

    from settlements.services import applied

    return applied([invoice.pk for invoice in invoices if invoice.status == "posted"])


def _applied(invoice):
    """HG-069: what a deposit, paid link or gift card already settled on a posted invoice (None when nothing)."""

    from settlements.services import applied_to

    if invoice.status != "posted":
        return None
    amount = applied_to(invoice)
    return {"amount": amount, "remaining": money_round(invoice.remaining_due - amount)} if amount else None


def _short_box(invoice, user):
    """HG-065: the items a draft would take below zero, for the box that asks the seller to agree (None: no box)."""

    from . import short_sales

    if invoice.status != "draft" or not user_has_permission(user, "sales.create_sales_invoice") or not short_sales.enabled():
        return None
    return short_sales.shortages(invoice, list(invoice.lines.all())) or None


def _einvoice_problems(invoice, lang):
    """R2-6: how many things the e-invoice document still lacks (None when e-invoicing is off or the invoice is a draft)."""

    from einvoice.services import build_document
    from settings_core.capabilities import capability_enabled

    if invoice.status != "posted" or not capability_enabled("e_invoice"):
        return None
    try:
        return len(build_document(invoice, lang)[1])
    except Exception:  # a badge only: a malformed e-invoice setting must not break the invoice page
        logging.getLogger("hesba.einvoice").exception("E-invoice readiness failed for %s", invoice.invoice_number)
        return None


def _post_now(request, pk, lang, saved_first=False):
    from shifts.gate import require_open_shift

    invoice = entity_scope.get_or_404(SalesInvoice, entity_scope.SALES_INVOICE, pk=pk)  # another entity's invoice stays a 404
    try:
        require_open_shift(request.user, lang)  # AN4: no sale is posted without an open shift
        with transaction.atomic():
            check_invoice_serials(invoice, lang)  # SERIAL-001: still in stock?
            # HG-065: the seller ticked the box that agrees to sell what is not in stock
            post_sales_invoice(pk, request.user, allow_short=request.POST.get("allow_short") == "1", short_source="invoice")
    except ValidationError as exc:
        # Codex #233: one message either way; after "save and post" it also says the draft was kept.
        reason = "; ".join(exc.messages)
        messages.error(request, f"{STRINGS[lang]['saved']}; {reason}" if saved_first else reason)  # "; " so each part is still translated (ui_messages)
        return False
    messages.success(request, STRINGS[lang]["posted"])
    return True


@require_permission("sales.create_sales_invoice")
def invoice_post(request, pk):
    if request.method != "POST":
        return redirect("sales:detail", pk=pk)
    lang = _lang(request)
    _post_now(request, pk, lang)
    return redirect(f"/sales/{pk}/?lang={lang}")


@require_permission("sales.return_sale")
def invoice_cancel(request, pk):
    if request.method != "POST":
        return redirect("sales:detail", pk=pk)
    lang = _lang(request)
    invoice = entity_scope.get_or_404(SalesInvoice, entity_scope.SALES_INVOICE, pk=pk)
    if held(request, "sales.cancel_invoice", pk, {"reason": request.POST.get("reason", "")}, invoice.invoice_number):  # FB-27
        return redirect(f"/sales/{pk}/?lang={lang}")
    try:
        cancel_posted_sales_invoice(pk, request.user, request.POST.get("reason", ""))
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, STRINGS[lang]["cancelled"])
    return redirect(f"/sales/{pk}/?lang={lang}")


@require_permission("sales.return_sale")
def return_create(request, pk):
    invoice = get_object_or_404(
        entity_scope.scope(SalesInvoice.objects.select_related("customer", "selling_location", "cashbox").prefetch_related("lines__item"), entity_scope.SALES_INVOICE),
        pk=pk,
    )
    lang = _lang(request)
    form = SalesReturnForm(request.POST or None, lang=lang)
    # UI-TRACK F15: one row per line of the invoice, not five empty pickers.
    line_formset = return_table(SalesReturnTableFormSet, invoice, request.POST or None, lang, "sales_return")
    if request.method == "POST" and form.is_valid() and line_formset.is_valid():
        line_data = chosen_lines(line_formset)
        try:
            sales_return = form.create_with_fresh_number(lambda: create_sales_return(  # AUTONUM
                source_invoice_id=invoice.pk,
                lines=line_data,
                user=request.user,
                **form.cleaned_data,
            ))
        except ValidationError as exc:
            add_form_error(form, exc)
        else:
            messages.success(request, STRINGS[lang]["return_saved"])
            return redirect(f"/sales/returns/{sales_return.pk}/?lang={lang}")
    return render(
        request,
        "sales/return_form.html",
        _context(request, invoice=invoice, form=form, line_formset=line_formset, return_reasons=return_reasons(_lang(request))),
    )


@require_permission("sales.view_sales_invoices")
def return_detail(request, pk):
    sales_return = get_object_or_404(
        SalesReturn.objects.select_related(
            "source_invoice__customer", "source_invoice__selling_location", "source_invoice__cashbox"
        ).prefetch_related("lines__source_line__item").filter(entity_scope.q(entity_scope.SALES_RETURN)),
        pk=pk,
    )
    return render(
        request,
        "sales/return_detail.html",
        _context(
            request,
            sales_return=sales_return,
            can_reverse=user_has_permission(request.user, "sales.return_sale"),
            reversal_form=SalesReturnReversalForm(lang=_lang(request)),
        ),
    )


@require_permission("sales.return_sale")
def return_cancel(request, pk):
    if request.method != "POST":
        return redirect("sales:return_detail", pk=pk)
    lang = _lang(request)
    sales_return = entity_scope.get_or_404(SalesReturn, entity_scope.SALES_RETURN, pk=pk)
    form = SalesReturnReversalForm(request.POST, lang=lang)
    if form.is_valid() and held(request, "sales.reverse_return", pk, form.cleaned_data, sales_return.return_number):  # FB-27
        return redirect(f"/sales/returns/{pk}/?lang={lang}")
    if form.is_valid():
        try:
            cancel_sales_return(pk, user=request.user, **form.cleaned_data)
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        else:
            messages.success(request, STRINGS[lang]["return_reversed"])
    else:
        messages.error(request, "; ".join(error for errors in form.errors.values() for error in errors))
    return redirect(f"/sales/returns/{pk}/?lang={lang}")


@require_permission("sales.receive_customer_payment")
def payment_list(request):
    queryset = entity_scope.scope(CustomerPayment.objects.select_related("customer", "cashbox", "created_by"), entity_scope.CUSTOMER_PAYMENT)
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if query:
        queryset = queryset.filter(
            Q(payment_number__icontains=query) | Q(customer__name__icontains=query)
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
            saved_actions=payment_actions(request, lang, "customer"),  # UX Wave 2: the receipt and the next one
            title=STRINGS[lang]["collections"],
            new_label=STRINGS[lang]["new_collection"],
            create_url="sales:payment_create",
            cancel_url="sales:payment_cancel",
            party_kind="customer",
        ),
    )


@require_permission("sales.receive_customer_payment")
def payment_create(request):
    lang = _lang(request)
    if request.method == "POST":
        form = CustomerPaymentForm(request.POST, lang=lang)
        if form.is_valid():
            try:
                payment = form.create_with_fresh_number(lambda: record_customer_payment(user=request.user, **form.cleaned_data))
            except ValidationError as exc:
                add_form_error(form, exc)
            else:
                from settings_core.saved_toast import amount_text, say_saved

                # UX Wave 2: the toast names what was saved; the list offers the receipt and the next collection.
                say_saved(request, (f"Collected {amount_text(payment.amount, lang)} from «{payment.customer.name}» ({payment.payment_number})" if lang == "en"
                                    else f"اتسجل تحصيل {amount_text(payment.amount, lang)} من «{payment.customer.name}» ({payment.payment_number})"))
                return redirect(f"/sales/collections/?lang={lang}&saved={payment.pk}")
    else:
        form = CustomerPaymentForm(lang=lang, initial=_party_initial(request, "customer"))
    from parties.views import due_on_form, may_see_balance

    return render(
        request,
        "payments/form.html",
        _context(
            request,
            form=form,
            title=STRINGS[lang]["new_collection"],
            back_url="sales:payments",
            # UX Wave 2: «مستحق عليه …» with a «المبلغ كله» chip; the figure comes from the party's ledger (read-only).
            party_kind="customer",
            show_due=may_see_balance(request.user, "customer"),
            due=due_on_form(request.user, "customer", form["customer"].value(), form.fields["customer"].queryset),
            submit_label="Record the collection" if lang == "en" else "سجّل التحصيل",
        ),
    )


@require_permission("sales.receive_customer_payment")
def payment_cancel(request, pk):
    if request.method != "POST":
        return redirect("sales:payments")
    lang = _lang(request)
    payment = entity_scope.get_or_404(CustomerPayment, entity_scope.CUSTOMER_PAYMENT, pk=pk)
    if held(request, "sales.cancel_payment", pk, {"reason": request.POST.get("reason", "")}, payment.payment_number):  # FB-27
        return redirect(f"/sales/collections/?lang={lang}")
    try:
        cancel_customer_payment(pk, request.user, request.POST.get("reason", ""))
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, STRINGS[lang]["collection_cancelled"])
    return redirect(f"/sales/collections/?lang={lang}")
