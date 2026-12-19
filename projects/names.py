"""The project an invoice belongs to, for the screens, the print and the reports that show an invoice.

A purchase invoice reaches a project in three ways (a service cost: ``ProjectPurchase``; materials sent straight to the site:
``ProjectDelivery``; a subcontractor's bill: ``SubcontractBill`` through its subcontract) and a sales invoice in two
(``ProjectInvoice``; a progress certificate: ``Certificate``). Each link is one-to-one with the invoice, so an invoice has at most
one link of each kind. This only reads: no figure and no link is changed.

A list that shows many invoices reads the links without a query per row by selecting ``SALES_RELATED`` / ``PURCHASE_RELATED``.
"""

from django.core.exceptions import ObjectDoesNotExist

SALES_RELATED = ("project_link__project", "project_certificate__project")
PURCHASE_RELATED = ("project_purchase__project", "project_delivery__project", "subcontract_bill__subcontract__project")

#: (reverse accessor, path from the link to its project)
_SALES_LINKS = (("project_link", ("project",)), ("project_certificate", ("project",)))
_PURCHASE_LINKS = (("project_purchase", ("project",)), ("project_delivery", ("project",)), ("subcontract_bill", ("subcontract", "project")))


def projects_of(invoice):
    """The projects this invoice belongs to: usually none or one, in link order and without repeats."""

    links = _SALES_LINKS if hasattr(invoice, "customer_id") else _PURCHASE_LINKS
    found = []
    for accessor, path in links:
        try:
            target = getattr(invoice, accessor)
            for step in path:
                target = getattr(target, step)
        except ObjectDoesNotExist:
            continue
        if all(target.pk != seen.pk for seen in found):
            found.append(target)
    return found


def project_names(invoice):
    """The names to print for the invoice, one per project: the code is not part of what a client reads."""

    return [project.name for project in projects_of(invoice)]


def site_delivery(invoice):
    """For a purchase invoice marked to go straight to a project's site: ``{"state": "pending"|"delivered", "project": name}``,
    else None. A draft is pending (the materials are issued when it posts); a posted one is delivered once the issue was made."""

    try:
        delivery = invoice.project_delivery
    except ObjectDoesNotExist:
        return None
    if invoice.status == "draft":
        return {"state": "pending", "project": delivery.project.name}
    if invoice.status == "posted" and delivery.delivered_at is not None:
        return {"state": "delivered", "project": delivery.project.name}
    return None
