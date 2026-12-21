"""HG-152: a stock purchase invoice that goes straight to a project's site.

Rules, stated once:

* the choice is stored on the draft (``ProjectDelivery``) and the invoice is posted exactly as any purchase is
  (``purchases.services.post_purchase_invoice`` is not touched). Right after it, in the same transaction, the invoice's
  stock lines are issued to the project through ``returns.issue_voucher``, from the invoice's receiving location, dated
  the invoice's own date. All or none: if the issue is refused (project closed, closed period, no permission), the
  invoice stays a draft;
* **the project is charged at the item's average cost (``get_item_authoritative_average_cost``, across all stores) after the
  purchase came in, not at the invoice price.** That is the cost every other issue to a site is charged at. The invoice itself is not a ``ProjectPurchase``, so nothing is
  counted twice;
* cancelling or correcting a delivered invoice reverses its site issue in the same transaction (``cancel_with_delivery``)
  when nothing of those items has come back from the site since and the canceller holds ``inventory.adjust_stock``; if
  something did come back, or the permission is missing, it is refused with the way out («ارتجاع خامات من الموقع» for the
  rest first). The bare ``cancel_posted_purchase_invoice`` stays guarded (``on_site_refusal``): its cancellation takes units
  out of the location the issue emptied, and does not check the stock. A purchase *return* is not guarded: it already
  refuses when the store lacks the quantity;
* only for invoices whose lines are all stock lines without serial numbers or batches. A mixed invoice is two invoices.

Every caller that posts a purchase invoice from the invoice screens goes through ``post_with_delivery`` (a service), which calls
``deliver_if_marked`` in the posting's own transaction.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from permissions.services import user_has_permission

from .models import ProjectDelivery

WORDS = {
    "ar": {
        "permission": "التسليم المباشر للموقع محتاج صلاحية صرف خامات للموقع.",
        "mixed": "الفاتورة فيها خامات وخدمات مع بعض. اعمل فاتورتين: واحدة للخامات (بتتسلّم للموقع) وواحدة للخدمات.",
        "no_stock": "التسليم المباشر للخامات المخزنية بس. الفاتورة دي مفيهاش خامات.",
        "tracked": "الأصناف اللي ليها سيريال أو دفعة مينفعش تتسلّم للموقع مباشرة. سجّلها في المخزن وبعدين اصرفها للموقع.",
        "project": "اختار المشروع الأول.",
        "on_site": "الفاتورة دي اتسلّمت للمشروع {code} والخامات لسه في الموقع. اعمل «ارتجاع خامات من الموقع» الأول وبعدين ارجع هنا.",
        "elsewhere": "الخامات اتسلّمت للموقع ورجعت لمخزن غير مخزن الفاتورة ({location}). حوّل الكمية لمخزن الفاتورة الأول وبعدين ألغي الفاتورة.",
        "reason": "تسليم مباشر للموقع من فاتورة {number}",
        "reverse_permission": "إلغاء فاتورة اتسلّمت للموقع محتاج صلاحية عكس عمليات المخزن. اطلب من المالك أو المدير.",
        "reverse_reason": "إلغاء فاتورة {number} المسلّمة للموقع",
    },
    "en": {
        "permission": "Direct delivery to the site needs the permission to issue materials to the site.",
        "mixed": "This invoice mixes materials and services. Make two invoices: one for the materials (delivered to the site) and one for the services.",
        "no_stock": "Direct delivery is for stock materials only. This invoice has none.",
        "tracked": "Items with serial numbers or batches cannot go to the site directly. Receive them into the store, then issue them to the site.",
        "project": "Choose the project first.",
        "on_site": "This invoice was delivered to project {code} and its materials are still on the site. Return the materials from the site first, then come back here.",
        "elsewhere": "The materials were delivered to the site and came back to a store other than the invoice's ({location}). Transfer the quantity back to the invoice's store first, then cancel the invoice.",
        "reason": "Direct delivery to the site from invoice {number}",
        "reverse_permission": "Cancelling an invoice delivered to the site needs the permission to reverse stock operations. Ask the owner or a manager.",
        "reverse_reason": "Cancelled invoice {number} that was delivered to the site",
    },
}


def can_deliver(user):
    return user_has_permission(user, "projects.issue_to_site") or user_has_permission(user, "inventory.adjust_stock")


def check_request(project, line_data, user, lang="ar"):
    """Said before anything is made, so the form stays as typed. ``line_data``: the cleaned rows of the invoice form."""

    words = WORDS["en" if lang == "en" else "ar"]
    if project is None:
        raise ValidationError(words["project"])
    if not can_deliver(user):
        raise ValidationError(words["permission"])
    stock = [row for row in line_data if row["item"].is_stock_tracked]
    if not stock:
        raise ValidationError(words["no_stock"])
    if len(stock) != len(line_data):
        raise ValidationError(words["mixed"])
    if any((row.get("batch_no") or row.get("expiry_date") or row.get("serial_list")) for row in line_data):
        raise ValidationError(words["tracked"])


def link(project, invoice, user):
    return ProjectDelivery.objects.create(project=project, invoice=invoice, created_by=user)


def _deliver(delivery, invoice, user, lang):
    from .returns import issue_voucher

    words = WORDS["en" if lang == "en" else "ar"]
    lines = [{"item": line.item, "quantity": line.quantity} for line in invoice.lines.select_related("item").order_by("line_number")]
    operations = issue_voucher(delivery.project, user, location=invoice.receiving_location, lines=lines,
                               operation_date=invoice.invoice_date, lang=lang)
    voucher = operations[0].reference_number.split("/", 1)[0]
    delivery.voucher, delivery.delivered_at = voucher, timezone.now()
    delivery.save(update_fields=["voucher", "delivered_at"])
    return operations


def deliver_if_marked(invoice, user, lang="ar"):
    """Called inside the posting transaction, right after ``post_purchase_invoice``: issue the invoice's materials to the
    project when the draft was marked for direct delivery. An invoice with no delivery is left exactly as before."""

    delivery = ProjectDelivery.objects.select_for_update().select_related("project").filter(invoice_id=invoice.pk).first()
    if delivery is not None and delivery.delivered_at is None:
        if not can_deliver(user):  # the one who posts need not be the one who saved the draft: a message, not a bare 403
            raise ValidationError(WORDS["en" if lang == "en" else "ar"]["permission"])
        _deliver(delivery, invoice, user, lang)


@transaction.atomic
def post_with_delivery(invoice_id, user, lang="ar"):
    """The service entry point for posting a purchase invoice from the invoice screens: the posting itself
    (``purchases.services.post_purchase_invoice``, untouched), then the delivery to the project's site when the draft was
    marked for it, in the same transaction, so a refused delivery leaves the invoice a draft. Codex on #535: this
    orchestration is business behaviour, so it lives here and the views only call it."""

    from purchases.services import post_purchase_invoice

    invoice = post_purchase_invoice(invoice_id, user)
    deliver_if_marked(invoice, user, lang)
    return invoice


def _delivery_operations(delivery):
    """The issue operations this delivery made (its voucher's lines), posted or not."""

    from .returns import voucher_operations, parse_voucher_reference

    parsed = parse_voucher_reference(delivery.voucher) if delivery.voucher else None
    return voucher_operations(delivery.project, parsed[0], parsed[1]) if parsed else []


def _still_on_site(delivery, invoice):
    """True while the project's net issued quantity of any of the invoice's stock items is above zero."""

    from .returns import net_issued

    return any(line.item.is_stock_tracked and net_issued(delivery.project, line.item)[0] > Decimal("0")
               for line in invoice.lines.select_related("item"))


def on_site_refusal(invoice, lang="ar"):
    """The message when the invoice was delivered to a site and its materials are still issued there, or came back to a store other
    than the invoice's (see ``_elsewhere_refusal``), else None. Free once every issue of the delivery was reversed, or the project's
    net issued quantity of each item is zero (all of it came back) and the invoice's store holds the quantity again."""

    from inventory.models import StockOperationStatus

    from .returns import net_issued

    delivery = ProjectDelivery.objects.select_related("project").filter(invoice_id=invoice.pk, delivered_at__isnull=False).first()
    if delivery is None:
        return None
    operations = _delivery_operations(delivery)
    if not (operations and all(op.status != StockOperationStatus.POSTED for op in operations)):
        for line in invoice.lines.select_related("item"):
            if line.item.is_stock_tracked and net_issued(delivery.project, line.item)[0] > Decimal("0"):
                return WORDS["en" if lang == "en" else "ar"]["on_site"].format(code=delivery.project.code)
    return _elsewhere_refusal(invoice, lang)


def _elsewhere_refusal(invoice, lang):
    """The materials are no longer on the site, but the invoice's own store does not hold them (they came back to another store):
    the bare cancellation takes the invoice's quantity out of that store and does not check the stock, so it would leave that store
    negative and the other one with stock of a cancelled invoice. Said before anything is changed; the way out is a transfer."""

    from inventory.services import get_item_location_stock_quantity
    from purchases.models import PurchaseInvoiceStatus

    if invoice.status != PurchaseInvoiceStatus.POSTED:  # only a posted invoice is about to take its units out
        return None
    needed = {}
    for line in invoice.lines.select_related("item"):
        if line.item.is_stock_tracked:
            needed[line.item_id] = (line.item, needed.get(line.item_id, (None, Decimal("0")))[1] + line.quantity)
    location = invoice.receiving_location
    for item, quantity in needed.values():
        if get_item_location_stock_quantity(item, location) < quantity:
            name = location.name_en or location.name_ar if lang == "en" else location.name_ar
            return WORDS["en" if lang == "en" else "ar"]["elsewhere"].format(location=name)
    return None


@transaction.atomic
def cancel_with_delivery(invoice_id, user, reason="", lang="ar"):
    """Cancel a posted purchase invoice. One delivered straight to a site first has its issue reversed, in the same transaction,
    when nothing of those items has come back from the site since (``returns.reversal_refusal``) and the canceller may reverse a
    stock operation (``inventory.adjust_stock``); otherwise it is refused with the way out. An invoice with no delivery cancels as before."""

    from inventory.models import StockOperationStatus
    from inventory.services import cancel_stock_operation
    from purchases.models import PurchaseInvoice
    from purchases.services import cancel_posted_purchase_invoice

    from .returns import reversal_refusal

    words = WORDS["en" if lang == "en" else "ar"]
    invoice = PurchaseInvoice.objects.select_for_update(of=("self",)).get(pk=invoice_id)
    delivery = ProjectDelivery.objects.select_for_update().select_related("project").filter(invoice_id=invoice.pk, delivered_at__isnull=False).first()
    if delivery is not None:
        posted = [op for op in _delivery_operations(delivery) if op.status == StockOperationStatus.POSTED]
        if posted and not _still_on_site(delivery, invoice):  # everything came back through «ارتجاع خامات من الموقع»: nothing left to reverse
            posted = []
        if posted:
            if not user_has_permission(user, "inventory.adjust_stock"):
                raise ValidationError(words["reverse_permission"])
            for op in posted:
                refusal = reversal_refusal(op.pk)
                if refusal:
                    raise ValidationError(refusal)
            for op in posted:
                cancel_stock_operation(op.pk, invoice.invoice_date, words["reverse_reason"].format(number=invoice.invoice_number), user)
    return cancel_posted_purchase_invoice(invoice_id, user, reason)
