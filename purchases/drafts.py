"""Editing and deleting purchase invoices (the contracting client, 11 Dec 2026), as ``sales.drafts`` does for sales.

A draft moves nothing, so editing it takes the old draft out and saves the corrected one under the same number in one
transaction, and deleting it removes it. A posted invoice is edited by the account owner only: it is cancelled the usual
way (``cancel_posted_purchase_invoice``: its stock, cash and supplier-ledger rows reversed on its own date) and the
corrected one is saved and posted with a new number, all in one transaction. Each is refused while another record leans
on the invoice (a return, a payment, a subcontractor's bill, a quality check...), and each is written to the audit log.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from audit.models import AuditEventType, AuditLog

from .models import PurchaseInvoice, PurchaseInvoiceStatus, PurchaseLine

# The rows the invoice form makes together with a draft; they go when the draft goes.
_FORM_ROWS = {"purchases.PurchaseLine"}
_FORM_LINE_ROWS = {"taxes.PurchaseLineTax", "batches.Batch", "serials.SerialNumber", "fixed_assets.PurchaseAssetLine"}  # HG-159: the asset details
# Received against a purchase order: delete gives the quantities back, edit sends you to the order.
_SOURCE_LINE_ROWS = {"orders.OrderReceiptLine"}
# The form's «المشروع» (a service invoice that is a project cost): a label with no figures on a draft. Its foreign key
# protects the invoice, so it is removed first; an edit links the corrected invoice again.
_PROJECT_ROWS = {"projects.ProjectPurchase", "projects.ProjectDelivery"}  # HG-152: the delivery choice is removed with a draft
# What posting writes; cancelling reverses it.
_POSTING_ROWS = {"inventory.StockMovement", "purchases.SupplierLedgerEntry", "cashboxes.CashboxMovement"}
_POSTING_LINE_ROWS = {"inventory.StockMovement"}

MESSAGES = {
    "ar": {
        "not_draft": "التعديل والحذف هنا للمسودة بس.",
        "held": "الفاتورة دي مربوطة بحاجة تانية في حسبة ({what})، فمينفعش تتعدّل أو تتحذف من هنا.",
        "from_source": "المسودة دي معمولة من أمر شراء. احذفها واعملها تاني من هناك.",
        "too_long": "الفاتورة دي بنودها أكتر من اللي صفحة الفاتورة تشيله.",
        "approval": "فيه طلب موافقة مستني على الفاتورة دي.",
        "cancel_needs_approval": "إلغاء فواتير الشراء محتاج موافقة، فالتعديل هنا لحد يقدر يوافق.",
        "gone": "الفاتورة دي اتغيّرت أو اتحذفت من شوية. افتح قايمة الفواتير تاني.",
        "not_posted": "تعديل الفاتورة دي للفاتورة المترحّلة بس.",
        "owner_only": "تعديل الفاتورة المترحّلة لصاحب الحساب بس.",
        "posted_held": "الفاتورة دي عليها حاجات تانية في حسبة ({what})، فمينفعش تتعدّل من هنا. اعمل لها مرتجع، أو الغيها واعملها تاني.",
        "edit_reason": "تعديل: اتعملت بدلها فاتورة جديدة",
    },
    "en": {
        "not_draft": "Only a draft is edited or deleted here.",
        "held": "This invoice is linked to another record in Hesba ({what}), so it cannot be edited or deleted here.",
        "from_source": "This draft was received against a purchase order. Delete it and make it again from there.",
        "too_long": "This invoice has more lines than the invoice page holds.",
        "approval": "An approval request is waiting on this invoice.",
        "cancel_needs_approval": "Cancelling a purchase invoice needs approval, so only someone who can approve may correct it here.",
        "gone": "This invoice was just changed or deleted. Open the invoice list again.",
        "not_posted": "Only a posted invoice is edited here.",
        "owner_only": "Only the account owner edits a posted invoice.",
        "posted_held": "Other records in Hesba lean on this invoice ({what}), so it cannot be edited here. Make a return, or cancel it and make it again.",
        "edit_reason": "Edit: replaced by a new invoice",
    },
}


def _words(lang):
    return MESSAGES["en" if lang == "en" else "ar"]


def _reverse_relations(model):
    return [field for field in model._meta.get_fields(include_hidden=True) if field.auto_created and not field.concrete and (field.one_to_many or field.one_to_one)]


def _linked(invoice, allowed, allowed_on_lines):
    found = []
    for relation in _reverse_relations(PurchaseInvoice):
        model = relation.related_model
        if model._meta.label not in allowed and model._default_manager.filter(**{relation.field.name: invoice}).exists():
            found.append(str(model._meta.verbose_name))
    for relation in _reverse_relations(PurchaseLine):
        model = relation.related_model
        if model._meta.label not in allowed_on_lines and model._default_manager.filter(**{f"{relation.field.name}__invoice": invoice}).exists():
            found.append(str(model._meta.verbose_name))
    return found


def _held_words(words, linked, lang):
    return ("، " if lang != "en" else ", ").join(sorted(set(linked)))


def _approval_waiting(invoice):
    from approvals.models import ApprovalRequest

    return ApprovalRequest.objects.filter(action__startswith="purchases.", action__endswith="_invoice", object_id=invoice.pk, status="pending").exists()


def delete_problems(invoice, lang="ar"):
    words = _words(lang)
    if invoice.status != PurchaseInvoiceStatus.DRAFT:
        return [words["not_draft"]]
    problems = []
    linked = _linked(invoice, _FORM_ROWS | _PROJECT_ROWS, _FORM_LINE_ROWS | _SOURCE_LINE_ROWS)
    if linked:
        problems.append(words["held"].format(what=_held_words(words, linked, lang)))
    if _approval_waiting(invoice):
        problems.append(words["approval"])
    return problems


def edit_problems(invoice, max_lines, lang="ar"):
    problems = delete_problems(invoice, lang)
    if problems:
        return problems
    words = _words(lang)
    if _linked(invoice, _FORM_ROWS | _PROJECT_ROWS, _FORM_LINE_ROWS):
        problems.append(words["from_source"])
    if invoice.lines.count() > max_lines:
        problems.append(words["too_long"])
    return problems


def _cancel_needs_approval(user):
    """The correction cancels the invoice: where cancelling waits for approval (FB-27), only an approver goes ahead."""

    from approvals.services import can_approve, held_actions

    return user is not None and "purchases.cancel_invoice" in held_actions() and not can_approve(user)


def posted_edit_problems(invoice, max_lines, lang="ar", user=None):
    words = _words(lang)
    if invoice.status != PurchaseInvoiceStatus.POSTED:
        return [words["not_posted"]]
    problems = []
    if _cancel_needs_approval(user):
        problems.append(words["cancel_needs_approval"])
    linked = _linked(invoice, _FORM_ROWS | _PROJECT_ROWS | _POSTING_ROWS, _FORM_LINE_ROWS | _POSTING_LINE_ROWS)
    if linked:
        problems.append(words["posted_held"].format(what=_held_words(words, linked, lang)))
    if _approval_waiting(invoice):
        problems.append(words["approval"])
    if invoice.lines.count() > max_lines:
        problems.append(words["too_long"])
    return problems


def _snapshot(invoice):
    return {
        "invoice_number": invoice.invoice_number,
        "status": invoice.status,
        "invoice_date": str(invoice.invoice_date),
        "supplier_id": invoice.supplier_id,
        "receiving_location_id": invoice.receiving_location_id,
        "cashbox_id": invoice.cashbox_id,
        "project_id": getattr(getattr(invoice, "project_purchase", None), "project_id", None),
        "total_amount": str(invoice.total_amount),
        "paid_now": str(invoice.paid_now),
        "lines": [{"item_id": line.item_id, "quantity": str(line.quantity), "unit_purchase_price": str(line.unit_purchase_price),
                   "line_total_amount": str(line.line_total_amount), **({"asset": line.asset_details.name, "asset_months": line.asset_details.useful_months,
                                                                       "asset_approved_by": line.asset_details.approved_by_id} if hasattr(line, "asset_details") else {})}
                  for line in invoice.lines.select_related("asset_details").order_by("line_number")],
    }


def _locked(invoice_id, lang):
    invoice = PurchaseInvoice.objects.select_for_update(of=("self",)).filter(pk=invoice_id).first()
    if invoice is None:
        raise ValidationError(_words(lang)["gone"])  # pressed twice: the first press already took it
    return invoice


def _remove(invoice):
    from projects.models import ProjectDelivery, ProjectPurchase

    ProjectPurchase.objects.filter(invoice=invoice).delete()
    ProjectDelivery.objects.filter(invoice=invoice).delete()
    invoice.delete()


@transaction.atomic
def delete_purchase_draft(invoice_id, user=None, lang="ar"):
    invoice = _locked(invoice_id, lang)
    problems = delete_problems(invoice, lang)
    if problems:
        raise ValidationError(problems)
    before = _snapshot(invoice)
    _remove(invoice)
    AuditLog.objects.create(event_type=AuditEventType.DELETE, actor=user, module="purchases", action="delete_purchase_draft",
                            object_type="PurchaseInvoice", object_id=str(invoice_id), before_data=before)
    return before


def take_out_for_edit(invoice_id, max_lines, lang="ar"):
    """Inside the edit's transaction: check the draft again under its lock and delete it. Rolled back with the edit."""

    invoice = _locked(invoice_id, lang)
    problems = edit_problems(invoice, max_lines, lang)
    if problems:
        raise ValidationError(problems)
    before = _snapshot(invoice)
    _remove(invoice)
    return before


def cancel_for_edit(invoice_id, user, max_lines, lang="ar"):
    """Inside the edit's transaction: check the posted invoice again under its lock, then cancel it."""

    from projects.delivery import cancel_with_delivery  # HG-152: a delivered invoice gives its site issue back first

    invoice = _locked(invoice_id, lang)
    problems = posted_edit_problems(invoice, max_lines, lang, user=user)
    if problems:
        raise ValidationError(problems)
    before = _snapshot(invoice)
    cancel_with_delivery(invoice_id, user, _words(lang)["edit_reason"], lang)
    return before


def record_edit(old_id, before, invoice, user=None, posted=False):
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="purchases",
                            action="edit_posted_purchase_invoice" if posted else "edit_purchase_draft",
                            object_type="PurchaseInvoice", object_id=str(invoice.pk),
                            before_data=dict(before, id=old_id), after_data=dict(_snapshot(invoice), id=invoice.pk))
