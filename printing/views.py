"""PRINT-001: printable invoices, returns and vouchers (A4 and 80 mm receipt).

The browser prints the page, and "Save as PDF" in the same dialog produces the
PDF, so no PDF library is needed. Every document is read-only: nothing here
posts, moves stock or touches a balance. Cost and profit are never printed.
"""

from decimal import Decimal

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.clickjacking import xframe_options_sameorigin

from permissions.decorators import require_permission
from entities import scope as entity_scope
from permissions.services import user_has_permission
from purchases.models import PurchaseInvoice, PurchaseReturn, SupplierPayment
from sales.models import CustomerPayment, SalesInvoice, SalesReturn
from settings_core.display_labels import choice_label
from settings_core.models import ClientProfile

from .amount_words import amount_in_words
from .company import COMPANY_NAME_MAX, FIELDS, MAX_LOGO_BYTES, clean_company_name, company_details, save_company_details, save_company_name
from reports.navigation import display_name


WORDS = {
    "ar": {
        "print": "طباعة",
        "pdf_hint": "لحفظها PDF اختار «حفظ كـ PDF» من نافذة الطباعة.",
        "a4": "A4",
        "receipt": "إيصال 80 مم",
        "back": "رجوع",
        "number": "رقم",
        "date": "التاريخ",
        "status": "الحالة",
        "item": "الصنف",
        "qty": "الكمية",
        "price": "السعر",
        "discount": "الخصم",
        "total": "الإجمالي",
        "subtotal": "الإجمالي قبل الخصم",
        "invoice_discount": "خصم الفاتورة",
        "tax": "الضريبة",
        "grand_total": "الصافي",
        "paid": "المدفوع",
        "remaining": "المتبقي (آجل)",
        "paid_in_advance": "مدفوع مقدم (عربون)",
        "to_collect": "الباقي للتحصيل",
        "cashbox": "الخزنة",
        "notes": "ملاحظات",
        "amount": "المبلغ",
        "words": "المبلغ بالحروف",
        "phone": "تليفون",
        "tax_number": "رقم ضريبي",
        "cr": "سجل تجاري",
        "customer": "العميل",
        "supplier": "المورد",
        "received_from": "استلمنا من",
        "paid_to": "صرفنا إلى",
        "source_invoice": "عن الفاتورة",
        "reason": "السبب",
        "refund_cash": "رُدّ نقدًا",
        "refund_due": "خُصم من الآجل",
        "signature_receiver": "توقيع المستلم",
        "signature_cashier": "توقيع الكاشير",
        "thanks": "شكرًا لتعاملكم معنا",
        "draft": "مسودة",
        "cancelled": "ملغاة",
        "printed_by": "طُبع بواسطة",
        "sales_invoice": "فاتورة بيع",
        "purchase_invoice": "فاتورة شراء",
        "sales_return": "مرتجع بيع",
        "purchase_return": "مرتجع شراء",
        "customer_payment": "سند قبض",
        "supplier_payment": "سند صرف",
        "company_title": "بيانات الشركة على الفواتير",
        "company_intro": "البيانات دي بتظهر في رأس وأسفل كل فاتورة وإيصال بتطبعه. اسم الشركة تقدر تغيّره من هنا، وهو اللي بيظهر في التطبيق وفي رأس الفاتورة.",
        "save": "حفظ",
        "saved": "تم حفظ بيانات الشركة.",
        "unchanged": "مفيش تغيير.",
        "company_name": "اسم الشركة",
        "preview": "معاينة",
        "logo_title": "لوجو الشركة", "logo_hint": "بيظهر في رأس الفاتورة والإيصال. PNG أو JPG أو WebP، أقل من 300 كيلوبايت، والأفضل خلفية شفافة.",
        "logo_upload": "رفع اللوجو", "logo_remove": "شيل اللوجو", "logo_missing": "اختار صورة اللوجو الأول.", "logo_none": "مفيش لوجو لسه؛ اسم الشركة بيتكتب مكانه.",
        "brand_label": "اعرض علامة «حسبة» الصغيرة أسفل المستندات", "brand_save": "حفظ",
    },
    "en": {
        "print": "Print",
        "pdf_hint": "To save it as a PDF, choose “Save as PDF” in the print dialog.",
        "a4": "A4",
        "receipt": "80 mm receipt",
        "back": "Back",
        "number": "No.",
        "date": "Date",
        "status": "Status",
        "item": "Item",
        "qty": "Qty",
        "price": "Price",
        "discount": "Discount",
        "total": "Total",
        "subtotal": "Subtotal",
        "invoice_discount": "Invoice discount",
        "tax": "Tax",
        "grand_total": "Net total",
        "paid": "Paid",
        "remaining": "Remaining (credit)",
        "paid_in_advance": "Paid in advance (deposit)",
        "to_collect": "Still to collect",
        "cashbox": "Cashbox",
        "notes": "Notes",
        "amount": "Amount",
        "words": "Amount in words",
        "phone": "Phone",
        "tax_number": "Tax no.",
        "cr": "C.R.",
        "customer": "Customer",
        "supplier": "Supplier",
        "received_from": "Received from",
        "paid_to": "Paid to",
        "source_invoice": "Against invoice",
        "reason": "Reason",
        "refund_cash": "Refunded in cash",
        "refund_due": "Taken off the balance",
        "signature_receiver": "Receiver's signature",
        "signature_cashier": "Cashier's signature",
        "thanks": "Thank you for your business",
        "draft": "DRAFT",
        "cancelled": "CANCELLED",
        "printed_by": "Printed by",
        "sales_invoice": "Sales invoice",
        "purchase_invoice": "Purchase invoice",
        "sales_return": "Sales return",
        "purchase_return": "Purchase return",
        "customer_payment": "Receipt voucher",
        "supplier_payment": "Payment voucher",
        "company_title": "Company details on documents",
        "company_intro": "These details appear at the top and bottom of every invoice and receipt you print. The company name is the one shown in the app and at the top of invoices, and you can change it here.",
        "save": "Save",
        "saved": "Company details saved.",
        "unchanged": "Nothing changed.",
        "company_name": "Company name",
        "preview": "Preview",
        "logo_title": "Company logo", "logo_hint": "Printed at the top of invoices and receipts. PNG, JPG or WebP under 300 KB; a transparent background looks best.",
        "logo_upload": "Upload logo", "logo_remove": "Remove logo", "logo_missing": "Choose the logo image first.", "logo_none": "No logo yet; the company name is printed instead.",
        "brand_label": "Show the small Hesba mark at the foot of documents", "brand_save": "Save",
    },
}


def _lang(request):
    return "en" if request.GET.get("lang") == "en" or request.POST.get("lang") == "en" else "ar"


def _format(request):
    return "receipt" if request.GET.get("format") == "receipt" else "a4"


def _party(party):
    return {"name": party.name, "phone": party.phone, "address": party.address}


def _item_label(item, description=""):
    return description or item.search_label


def _watermark(status, words):
    if status == "draft":
        return words["draft"]
    if status == "cancelled":
        return words["cancelled"]
    return ""


def _pos_back(doc, lang):
    """Back to the till; after a sales receipt the till shows its after-sale banner for that invoice (UX Wave 1)."""

    url = f"/sales/pos/?lang={lang}"
    if doc.get("kind") == "sales_invoice" and doc.get("object_pk"):
        url += f"&last={doc['object_pk']}"
    return url


def _render(request, doc, back_url, public=False):
    lang = _lang(request)
    words = WORDS[lang]
    company = company_details()
    # PRINT-003: a posted document shows the company details of the day it was posted.
    from .snapshots import snapshot_for

    frozen = snapshot_for(doc.get("kind"), doc.get("object_pk")) if doc.get("object_pk") else None
    if frozen:
        company = dict(company, **frozen)
    doc.setdefault("watermark", _watermark(doc.get("status"), words))
    if "words_amount" in doc:
        doc["amount_words"] = amount_in_words(doc["words_amount"], company["currency"], lang)
    return render(
        request,
        "printing/document.html",
        {
            "lang": lang,
            "dir": "ltr" if lang == "en" else "rtl",
            "words": words,
            "company": company,
            "doc": doc,
            "format": _format(request),
            "back_url": _pos_back(doc, lang) if request.GET.get("next") == "pos" else f"{back_url}?lang={lang}",
            "return_after_print": request.GET.get("next") == "pos" and request.GET.get("autoprint") == "1",
            "page_title": f"{doc['title']} {doc['number']}",
            "printed_by": display_name(request.user) if request.user.is_authenticated else "",
            "public": public,
        },
    )


def _invoice_doc(invoice, kind, lang, party_kind, price_field):
    words = WORDS[lang]
    lines = [
        {
            "label": _item_label(line.item, line.description),
            "quantity": line.quantity,
            "unit_price": getattr(line, price_field),
            "discount": line.line_discount_amount,
            "total": line.line_total_amount,
        }
        for line in invoice.lines.select_related("item").order_by("line_number")
    ]
    totals = [(words["subtotal"], invoice.subtotal)]
    if invoice.discount_amount:
        totals.append((words["invoice_discount"], -invoice.discount_amount))
    if invoice.tax_amount:
        totals.append((words["tax"], invoice.tax_amount))
    party = invoice.customer if party_kind == "customer" else invoice.supplier
    brand = None
    if kind == "sales_invoice":  # R11 (HG-117): a restaurant bill sold under a brand names it; the issuer and the tax registration stay the company's
        from restaurant.brands import print_block

        brand = print_block(invoice, lang)
    applied = Decimal("0.00")
    if party_kind == "customer" and invoice.status == "posted":
        from settlements.services import applied_to

        applied = applied_to(invoice)  # HG-069: a deposit / link / card shown as a note, never as paid_now
    return {
        "kind": kind,
        "object_pk": invoice.pk,
        "title": words[kind],
        "number": invoice.invoice_number,
        "date": invoice.invoice_date,
        "status": invoice.status,
        "status_label": choice_label(invoice, "status", lang),
        "party_label": words[party_kind],
        "party": _party(party),
        "lines": lines,
        "has_discounts": any(line["discount"] for line in lines),
        "totals": totals,
        "grand_total": invoice.total_amount,
        "paid": invoice.paid_now,
        "remaining": invoice.remaining_due,
        "applied": applied,
        "to_collect": invoice.remaining_due - applied,
        "cashbox": invoice.cashbox,
        "salesperson": getattr(invoice, "salesperson", None),  # PERF-001
        "notes": invoice.notes,
        "words_amount": invoice.total_amount,
        **({"brand": brand} if brand else {}),
    }


def _return_doc(document, kind, lang, party_kind, invoice_url):
    words = WORDS[lang]
    source = document.source_invoice
    lines = [
        {
            "label": _item_label(line.source_line.item, line.source_line.description),
            "quantity": line.quantity,
            "unit_price": (line.amount / line.quantity) if line.quantity else line.amount,
            "discount": 0,
            "total": line.amount,
        }
        for line in document.lines.select_related("source_line__item")
    ]
    party = source.customer if party_kind == "customer" else source.supplier
    return {
        "kind": kind,
        "object_pk": document.pk,
        "title": words[kind],
        "number": document.return_number,
        "date": document.return_date,
        "status": document.status,
        "status_label": choice_label(document, "status", lang),
        "party_label": words[party_kind],
        "party": _party(party),
        "reference": (words["source_invoice"], source.invoice_number),
        "lines": lines,
        "has_discounts": False,
        "totals": [],
        "grand_total": document.total_amount,
        "refund_cash": document.cash_amount,
        "refund_due": document.due_amount,
        "notes": document.reason,
        "notes_label": words["reason"],
        "words_amount": document.total_amount,
    }


def _voucher_doc(payment, kind, lang, party_kind):
    words = WORDS[lang]
    party = payment.customer if party_kind == "customer" else payment.supplier
    return {
        "kind": kind,
        "object_pk": payment.pk,
        "voucher": True,
        "title": words[kind],
        "number": payment.payment_number,
        "date": payment.payment_date,
        "status": payment.status,
        "status_label": choice_label(payment, "status", lang),
        "party_label": words["received_from"] if party_kind == "customer" else words["paid_to"],
        "party": _party(party),
        "grand_total": payment.amount,
        "cashbox": payment.cashbox,
        "notes": payment.notes,
        "words_amount": payment.amount,
    }


@xframe_options_sameorigin  # R-BUTCHER-001: the quick counter prints the receipt by itself from a hidden frame of its own page
@require_permission("sales.view_sales_invoices")
def sales_invoice(request, pk):
    invoice = get_object_or_404(entity_scope.scope(SalesInvoice.objects.select_related("customer", "cashbox"), entity_scope.SALES_INVOICE), pk=pk)
    doc = _invoice_doc(invoice, "sales_invoice", _lang(request), "customer", "unit_sale_price")
    from ereceipt.services import printed_qr

    doc["ereceipt_qr"] = printed_qr(invoice)  # T8: the e-receipt's QR, once it is issued
    return _render(request, doc, f"/sales/{pk}/")


@require_permission("purchases.view_purchase_invoices")
def purchase_invoice(request, pk):
    invoice = get_object_or_404(entity_scope.scope(PurchaseInvoice.objects.select_related("supplier", "cashbox"), entity_scope.PURCHASE_INVOICE), pk=pk)
    return _render(request, _invoice_doc(invoice, "purchase_invoice", _lang(request), "supplier", "unit_purchase_price"), f"/purchases/{pk}/")


@require_permission("sales.view_sales_invoices")
def sales_return(request, pk):
    document = get_object_or_404(entity_scope.scope(SalesReturn.objects.select_related("source_invoice__customer"), entity_scope.SALES_RETURN), pk=pk)
    return _render(request, _return_doc(document, "sales_return", _lang(request), "customer", "sales"), f"/sales/returns/{pk}/")


@require_permission("purchases.view_purchase_invoices")
def purchase_return(request, pk):
    document = get_object_or_404(entity_scope.scope(PurchaseReturn.objects.select_related("source_invoice__supplier"), entity_scope.PURCHASE_RETURN), pk=pk)
    return _render(request, _return_doc(document, "purchase_return", _lang(request), "supplier", "purchases"), f"/purchases/returns/{pk}/")


@require_permission("sales.receive_customer_payment")
def customer_payment(request, pk):
    payment = get_object_or_404(entity_scope.scope(CustomerPayment.objects.select_related("customer", "cashbox"), entity_scope.CUSTOMER_PAYMENT), pk=pk)
    return _render(request, _voucher_doc(payment, "customer_payment", _lang(request), "customer"), "/sales/collections/")


@require_permission("purchases.pay_supplier")
def supplier_payment(request, pk):
    payment = get_object_or_404(entity_scope.scope(SupplierPayment.objects.select_related("supplier", "cashbox"), entity_scope.SUPPLIER_PAYMENT), pk=pk)
    return _render(request, _voucher_doc(payment, "supplier_payment", _lang(request), "supplier"), "/purchases/payments/")


@require_permission("settings.view_settings")
def company_settings(request):
    lang = _lang(request)
    words = WORDS[lang]
    can_manage = user_has_permission(request.user, "settings.manage_settings")
    details = company_details()
    if request.method == "POST":
        if not can_manage:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Changing company details needs settings.manage_settings.")
        from django.core.exceptions import ValidationError

        from .company import remove_logo, save_logo, set_hesba_brand

        action = request.POST.get("action", "details")
        if action == "logo":
            upload = request.FILES.get("logo")
            try:
                if upload is None:
                    raise ValidationError(words["logo_missing"])
                save_logo(upload.read(MAX_LOGO_BYTES + 1), request.user, lang)
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                messages.success(request, words["saved"])
        elif action == "remove_logo":
            remove_logo(request.user)
            messages.success(request, words["saved"])
        elif action == "brand":
            set_hesba_brand(request.POST.get("show_hesba_brand") == "1", request.user)
            messages.success(request, words["saved"])
        else:
            # S18: one page, one save. The details, the Hesba mark and a newly chosen logo are saved together;
            # a bad logo is refused on its own and the rest still saves.
            name_error = None
            if "company_name" in request.POST:
                try:
                    clean_company_name(request.POST["company_name"], lang)
                except ValidationError as exc:
                    name_error = " ".join(exc.messages)
            if name_error:
                # Nothing is saved; the page comes back with what was typed so the owner only fixes the name.
                messages.error(request, name_error)
                return _render_company_settings(request, lang, words, details, can_manage, posted=request.POST, name_error=name_error)
            changed = save_company_details({key: request.POST.get(key, "") for key, *_ in FIELDS}, request.user)
            if "company_name" in request.POST:
                try:
                    changed = save_company_name(request.POST["company_name"], request.user, lang) or changed
                except ValidationError as exc:
                    messages.error(request, " ".join(exc.messages))
            if request.POST.get("brand_present") == "1":
                wanted = request.POST.get("show_hesba_brand") == "1"
                if wanted != bool(details.get("show_hesba_brand")):
                    set_hesba_brand(wanted, request.user)
                    changed = True
            upload = request.FILES.get("logo")
            if upload is not None:
                try:
                    save_logo(upload.read(MAX_LOGO_BYTES + 1), request.user, lang)
                    changed = True
                except ValidationError as exc:
                    messages.error(request, " ".join(exc.messages))
            messages.success(request, words["saved"] if changed else words["unchanged"])
        return redirect(f"/settings/company/?lang={lang}")
    return _render_company_settings(request, lang, words, details, can_manage)


def _render_company_settings(request, lang, words, details, can_manage, posted=None, name_error=None):
    posted = posted or {}
    current = dict(zip((key for key, *_ in FIELDS), (details["phone"], details["address"], details["tax_number"], details["commercial_register"], details["footer_note"])))
    fields = [
        {"key": key, "label": label_en if lang == "en" else label_ar, "multiline": multiline, "value": posted.get(key, current[key])}
        for key, label_ar, label_en, multiline in FIELDS
    ]
    return render(
        request,
        "printing/company_settings.html",
        {
            "lang": lang,
            "dir": "ltr" if lang == "en" else "rtl",
            "words": words,
            "page_title": words["company_title"],
            "company": details,
            "company_name_value": posted.get("company_name", details["name"]),
            "company_name_max": COMPANY_NAME_MAX,
            "name_error": name_error,
            "name_editable": can_manage and ClientProfile.get_active() is not None,
            "fields": fields,
            "can_manage": can_manage,
        },
    )


def shared_document(request, token):
    """SHARE-001: the public, read-only page behind a shared link."""

    from django.http import Http404

    from .share import read_token

    found = read_token(token)
    if found is None:
        from .share import expired_page

        return expired_page(request, _lang(request))
    kind, pk = found
    lang = _lang(request)
    if kind == "appointment":  # M3: the patient's confirm page; a dead link of any kind is the one expired page
        from appointments.public import page as appointment_page

        return appointment_page(request, pk)
    if kind == "project":  # C10 (HG-135): the owner's project page; the variation approval has its own endpoint
        from projects.public import page as project_page

        return project_page(request, pk)
    if kind == "work_order":  # S2: status and quote of a work order; approve / refuse have their own endpoints
        from workorders.models import WorkOrder
        from workorders.public import page

        return page(request, get_object_or_404(WorkOrder, pk=pk))
    if kind == "sales_invoice":
        invoice = get_object_or_404(SalesInvoice.objects.select_related("customer", "cashbox"), pk=pk)
        doc = _invoice_doc(invoice, "sales_invoice", lang, "customer", "unit_sale_price")
    elif kind == "sales_return":
        from sales.models import SalesReturn

        doc = _return_doc(get_object_or_404(SalesReturn, pk=pk), "sales_return", lang, "customer", "sales")
    elif kind == "customer_payment":
        from sales.models import CustomerPayment

        doc = _voucher_doc(get_object_or_404(CustomerPayment, pk=pk), "customer_payment", lang, "customer")
    elif kind == "sales_quote":  # T1: a quotation (or the order it became) sent to the customer
        from orders.models import SalesOrder
        from orders.views import _doc as order_doc

        doc = order_doc(get_object_or_404(SalesOrder.objects.select_related("customer", "salesperson"), pk=pk), lang)
    elif kind == "customer_statement":
        from master_data.models import Customer
        from parties.services import statement
        from parties.views import WORDS as PARTY_WORDS, statement_words

        customer = get_object_or_404(Customer, pk=pk)
        data = statement("customer", customer)
        for row in data["rows"]:
            row["type_label"] = PARTY_WORDS[lang]["types"].get(row["entry"].entry_type, row["entry"].entry_type)
        return render(request, "parties/statement_print.html", {
            "lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": statement_words(lang, "customer"), "kind": "customer", "party": customer,
            "code": customer.customer_code, "data": data, "date_from": None, "date_to": None, "company": company_details(), "printed_by": "", "public": True,
        })
    else:
        raise Http404
    response = _render(request, doc, "", public=True)
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
