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
* a delivered invoice cannot be cancelled or corrected while any of its materials are still on the site
  (``on_site_refusal``): the cancellation takes the units back out of the location, which the issue emptied, and does not
  check the stock. The materials come back first through «ارتجاع خامات من الموقع». A purchase *return* is not guarded: it
  already refuses when the store lacks the quantity;
* only for invoices whose lines are all stock lines without serial numbers or batches. A mixed invoice is two invoices.

Every caller that posts a purchase invoice from the invoice screens goes through ``purchases.views._post_invoice``, which calls
``deliver_if_marked`` in the posting's own transaction.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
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
        "reason": "تسليم مباشر للموقع من فاتورة {number}",
    },
    "en": {
        "permission": "Direct delivery to the site needs the permission to issue materials to the site.",
        "mixed": "This invoice mixes materials and services. Make two invoices: one for the materials (delivered to the site) and one for the services.",
        "no_stock": "Direct delivery is for stock materials only. This invoice has none.",
        "tracked": "Items with serial numbers or batches cannot go to the site directly. Receive them into the store, then issue them to the site.",
        "project": "Choose the project first.",
        "on_site": "This invoice was delivered to project {code} and its materials are still on the site. Return the materials from the site first, then come back here.",
        "reason": "Direct delivery to the site from invoice {number}",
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


def on_site_refusal(invoice, lang="ar"):
    """The message when the invoice was delivered to a site and any of its items is still issued there, else None.
    Conservative on purpose: the project's net issued quantity of the item (all issues less all returns) must be zero."""

    from .returns import net_issued

    delivery = ProjectDelivery.objects.select_related("project").filter(invoice_id=invoice.pk, delivered_at__isnull=False).first()
    if delivery is None:
        return None
    for line in invoice.lines.select_related("item"):
        if line.item.is_stock_tracked and net_issued(delivery.project, line.item)[0] > Decimal("0"):
            return WORDS["en" if lang == "en" else "ar"]["on_site"].format(code=delivery.project.code)
    return None
