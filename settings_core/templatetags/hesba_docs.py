"""«البيان» of an invoice (the contracting client's request, 11 Dec 2026): what it was for, in a column of the lists and
reports. Its lines' own descriptions (or item names), the first two and how many more; its notes when it has no lines.
Read from ``invoice.lines`` as prefetched by the list, so a page reads the lines once."""

from django import template

register = template.Library()

SHOWN = 2


@register.filter
def statement(invoice):
    if invoice is None:
        return ""
    names = []
    for line in invoice.lines.all():
        text = (getattr(line, "description", "") or "").strip()
        if not text and getattr(line, "item_id", None):
            text = str(line.item)
        if text and text not in names:
            names.append(text)
    if not names:
        return " ".join((getattr(invoice, "notes", "") or "").split())[:80]
    text = "، ".join(names[:SHOWN])
    return f"{text} +{len(names) - SHOWN}" if len(names) > SHOWN else text


@register.filter
def invoice_projects(invoice):
    """The projects an invoice belongs to (``projects.names``), for the screens, the print and the reports."""

    from projects.names import projects_of

    return projects_of(invoice) if invoice is not None else []


@register.filter
def invoice_delivery(invoice):
    """Whether a purchase invoice's materials go (draft) or went (posted) straight to a project's site (``projects.names``)."""

    from projects.names import site_delivery

    return site_delivery(invoice) if invoice is not None else None
