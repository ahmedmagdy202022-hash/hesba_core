"""Edit and delete a sales draft (Ahmed, 10 Dec 2026: a client typed a draft wrong and had no way to fix or remove it).

A draft has no stock, cash, ledger or report effect: those happen only when it is posted. So a draft can be changed or
removed outright, as long as nothing else leans on it:

* Only a **draft** is touched. A posted invoice keeps its own way out (a return, or cancel and make it again).
* A draft another part of Hesba made or points at (a restaurant order, an appointment, a work order, a payment link,
  an e-receipt, an approval waiting on it...) is left alone: changing it here would leave that record pointing at
  nothing. Any reverse relation found on the draft or its lines refuses, except the rows the invoice form itself makes
  with the draft (its lines, their VAT and serials, its promotion and its points), which go with it.
* **Delete** also takes a draft made from a sales order or a prescription: the order gets its quantities back and the
  prescription is no longer dispensed by it (their link rows are removed with it).
* **Edit** refuses those two: the edited draft would have to take the order's quantities or the prescription again
  through their own checks. Delete it and make it again from the order or the prescription.

Edit keeps the draft's number: the view deletes the draft and saves the corrected one in the same transaction, through
the very same path as a new invoice (``sales.views._save_sales_draft``), so the totals, VAT, promotion and points are
worked out exactly as for any draft. Both actions leave an audit row.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from audit.models import AuditEventType, AuditLog

from .models import SalesInvoice, SalesInvoiceStatus, SalesLine

# The rows the invoice form makes together with a draft; they go when the draft goes.
_FORM_ROWS = {"sales.SalesLine", "promotions.InvoicePromotion", "loyalty.InvoiceRedemption"}
_FORM_LINE_ROWS = {"taxes.SalesLineTax", "serials.SerialSale"}
# Made from a sales order / a prescription: delete gives them back, edit sends you there.
_SOURCE_ROWS = {"pharmacy.PrescriptionInvoice"}
_SOURCE_LINE_ROWS = {"orders.OrderInvoiceLine"}
# The draft's project (the invoice form's «المشروع», or the project page's link): a label with no figures while it is a
# draft. Its foreign key protects the invoice, so it is removed first; an edit links the corrected draft again.
_PROJECT_ROWS = {"projects.ProjectInvoice"}
# What posting an invoice from the form writes: its stock, customer-ledger and cash rows. Cancelling it reverses them.
_POSTING_ROWS = {"inventory.StockMovement", "sales.CustomerLedgerEntry", "cashboxes.CashboxMovement"}
_POSTING_LINE_ROWS = {"inventory.StockMovement"}

MESSAGES = {
    "ar": {
        "not_draft": "التعديل والحذف للمسودة بس. الفاتورة المترحّلة تتصلّح بمرتجع، أو بإلغائها وعملها تاني.",
        "held": "المسودة دي مربوطة بحاجة تانية في حسبة ({what})، فمينفعش تتعدّل أو تتحذف من هنا.",
        "from_source": "المسودة دي معمولة من أمر بيع أو روشتة. احذفها واعملها تاني من هناك.",
        "too_long": "المسودة دي بنودها أكتر من اللي صفحة الفاتورة تشيله. احذفها واعملها تاني.",
        "approval": "فيه طلب موافقة مستني على الفاتورة دي.",
        "cancel_needs_approval": "إلغاء فواتير البيع محتاج موافقة، فالتعديل هنا لحد يقدر يوافق.",
        "gone": "المسودة دي اتغيّرت أو اتحذفت من شوية. افتح قايمة الفواتير تاني.",
        "not_posted": "تعديل الفاتورة دي للفاتورة المترحّلة بس.",
        "owner_only": "تعديل الفاتورة المترحّلة لصاحب الحساب بس.",
        "posted_held": "الفاتورة دي عليها حاجات تانية في حسبة ({what})، فمينفعش تتعدّل من هنا. اعمل لها مرتجع، أو الغيها واعملها تاني.",
        "edit_reason": "تعديل: اتعملت بدلها فاتورة جديدة",
    },
    "en": {
        "not_draft": "Only a draft can be edited or deleted. A posted invoice is fixed with a return, or by cancelling it and making it again.",
        "held": "This draft is linked to another record in Hesba ({what}), so it cannot be edited or deleted here.",
        "from_source": "This draft was made from a sales order or a prescription. Delete it and make it again from there.",
        "too_long": "This draft has more lines than the invoice page holds. Delete it and make it again.",
        "approval": "An approval request is waiting on this invoice.",
        "cancel_needs_approval": "Cancelling a sales invoice needs approval, so only someone who can approve may correct it here.",
        "gone": "This draft was just changed or deleted. Open the invoice list again.",
        "not_posted": "Only a posted invoice is edited here.",
        "owner_only": "Only the account owner edits a posted invoice.",
        "posted_held": "Other records in Hesba lean on this invoice ({what}), so it cannot be edited here. Make a return, or cancel it and make it again.",
        "edit_reason": "Edit: replaced by a new invoice",
    },
}


def _words(lang):
    return MESSAGES["en" if lang == "en" else "ar"]


def _reverse_relations(model):
    """Every relation pointing at ``model``, hidden ones (``related_name="+"``) included."""

    return [field for field in model._meta.get_fields(include_hidden=True) if field.auto_created and not field.concrete and (field.one_to_many or field.one_to_one)]


def _linked(invoice, allowed, allowed_on_lines):
    """The models (verbose names) of rows that point at the draft or its lines, outside the allowed ones."""

    found = []
    for relation in _reverse_relations(SalesInvoice):
        model = relation.related_model
        if model._meta.label in allowed:
            continue
        if model._default_manager.filter(**{relation.field.name: invoice}).exists():
            found.append(str(model._meta.verbose_name))
    for relation in _reverse_relations(SalesLine):
        model = relation.related_model
        if model._meta.label in allowed_on_lines:
            continue
        if model._default_manager.filter(**{f"{relation.field.name}__invoice": invoice}).exists():
            found.append(str(model._meta.verbose_name))
    return found


def _approval_waiting(invoice):
    from approvals.models import ApprovalRequest

    return ApprovalRequest.objects.filter(action__startswith="sales.", action__endswith="_invoice", object_id=invoice.pk, status="pending").exists()


def delete_problems(invoice, lang="ar"):
    """Why the draft cannot be deleted ([] when it can)."""

    words = _words(lang)
    if invoice.status != SalesInvoiceStatus.DRAFT:
        return [words["not_draft"]]
    problems = []
    linked = _linked(invoice, _FORM_ROWS | _SOURCE_ROWS | _PROJECT_ROWS, _FORM_LINE_ROWS | _SOURCE_LINE_ROWS)
    if linked:
        problems.append(words["held"].format(what="، ".join(sorted(set(linked))) if lang != "en" else ", ".join(sorted(set(linked)))))
    if _approval_waiting(invoice):
        problems.append(words["approval"])
    return problems


def edit_problems(invoice, max_lines, lang="ar"):
    """Why the draft cannot be edited ([] when it can). ``max_lines``: the most lines the invoice form takes."""

    problems = delete_problems(invoice, lang)
    if problems:
        return problems
    words = _words(lang)
    if _linked(invoice, _FORM_ROWS | _PROJECT_ROWS, _FORM_LINE_ROWS):  # what is left beyond delete's allowance: an order or a prescription
        problems.append(words["from_source"])
    if invoice.lines.count() > max_lines:
        problems.append(words["too_long"])
    return problems


def _snapshot(invoice):
    return {
        "invoice_number": invoice.invoice_number,
        "status": invoice.status,
        "invoice_date": str(invoice.invoice_date),
        "project_id": getattr(getattr(invoice, "project_link", None), "project_id", None),
        "customer_id": invoice.customer_id,
        "selling_location_id": invoice.selling_location_id,
        "cashbox_id": invoice.cashbox_id,
        "total_amount": str(invoice.total_amount),
        "paid_now": str(invoice.paid_now),
        "lines": [
            {"item_id": line.item_id, "quantity": str(line.quantity), "unit_sale_price": str(line.unit_sale_price),
             "line_discount_amount": str(line.line_discount_amount), "line_total_amount": str(line.line_total_amount)}
            for line in invoice.lines.order_by("line_number")
        ],
    }


def _locked_draft(invoice_id, lang="ar"):
    # Two presses on a phone: the second waits on the lock, then finds the draft already gone. A message, not a 500.
    invoice = SalesInvoice.objects.select_for_update(of=("self",)).filter(pk=invoice_id).first()
    if invoice is None:
        raise ValidationError(_words(lang)["gone"])
    return invoice


def _remove(invoice):
    from projects.models import ProjectInvoice

    ProjectInvoice.objects.filter(invoice=invoice).delete()
    invoice.delete()


@transaction.atomic
def delete_sales_draft(invoice_id, user=None, lang="ar"):
    """Remove a draft and the rows the form made with it. Raises ``ValidationError`` when it may not go."""

    invoice = _locked_draft(invoice_id, lang)
    problems = delete_problems(invoice, lang)
    if problems:
        raise ValidationError(problems)
    before = _snapshot(invoice)
    _remove(invoice)
    AuditLog.objects.create(event_type=AuditEventType.DELETE, actor=user, module="sales", action="delete_sales_draft",
                            object_type="SalesInvoice", object_id=str(invoice_id), before_data=before)
    return before


def take_out_for_edit(invoice_id, max_lines, lang="ar"):
    """Inside the edit's transaction: check the draft again under its lock and delete it, so the corrected draft can be
    saved in its place with the same number. Returns what it was, for ``record_edit``. Rolled back with the edit."""

    invoice = _locked_draft(invoice_id, lang)
    problems = edit_problems(invoice, max_lines, lang)
    if problems:
        raise ValidationError(problems)
    before = _snapshot(invoice)
    _remove(invoice)
    return before


def record_edit(old_id, before, invoice, user=None):
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="sales", action="edit_sales_draft",
                            object_type="SalesInvoice", object_id=str(invoice.pk),
                            before_data=dict(before, id=old_id), after_data=dict(_snapshot(invoice), id=invoice.pk))



# ---- a posted invoice, edited by the owner (the contracting client, 11 Dec 2026) --------------------------------------
#
# Nothing is rewritten. The invoice is cancelled the usual way (``cancel_posted_sales_invoice``: its stock, cash and
# customer-ledger rows reversed on its own date) and the corrected invoice is saved and posted with a new number, all in
# one transaction, so a failure anywhere leaves the old invoice exactly as it was. Only an invoice the form made and
# nothing else leans on: a certificate, a return, a payment, an order... is refused and keeps its own way of being fixed.


def _cancel_needs_approval(user):
    """The correction cancels the invoice: where cancelling waits for approval (FB-27), only an approver goes ahead."""

    from approvals.services import can_approve, held_actions

    return user is not None and "sales.cancel_invoice" in held_actions() and not can_approve(user)


def posted_edit_problems(invoice, max_lines, lang="ar", user=None):
    words = _words(lang)
    if invoice.status != SalesInvoiceStatus.POSTED:
        return [words["not_posted"]]
    problems = []
    if _cancel_needs_approval(user):
        problems.append(words["cancel_needs_approval"])
    linked = _linked(invoice, _FORM_ROWS | _PROJECT_ROWS | _POSTING_ROWS, _FORM_LINE_ROWS | _POSTING_LINE_ROWS)
    if linked:
        problems.append(words["posted_held"].format(what="، ".join(sorted(set(linked))) if lang != "en" else ", ".join(sorted(set(linked)))))
    if _approval_waiting(invoice):
        problems.append(words["approval"])
    if invoice.lines.count() > max_lines:
        problems.append(words["too_long"])
    return problems


def cancel_for_edit(invoice_id, user, max_lines, lang="ar"):
    """Inside the edit's transaction: check the invoice again under its lock, then cancel it. Returns its snapshot."""

    from .services import cancel_posted_sales_invoice

    words = _words(lang)
    invoice = SalesInvoice.objects.select_for_update(of=("self",)).filter(pk=invoice_id).first()
    if invoice is None:
        raise ValidationError(words["gone"])
    problems = posted_edit_problems(invoice, max_lines, lang, user=user)
    if problems:
        raise ValidationError(problems)
    before = _snapshot(invoice)
    cancel_posted_sales_invoice(invoice_id, user, words["edit_reason"])
    return before


def record_posted_edit(old_id, before, invoice, user=None):
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="sales", action="edit_posted_sales_invoice",
                            object_type="SalesInvoice", object_id=str(invoice.pk),
                            before_data=dict(before, id=old_id), after_data=dict(_snapshot(invoice), id=invoice.pk))
