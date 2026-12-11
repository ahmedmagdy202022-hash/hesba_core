from django import template

from cashboxes.parties import party_of, reference_of

register = template.Library()


@register.simple_tag(takes_context=True)
def cash_party(context, movement):
    """The customer, supplier, payee or other cashbox of a cash movement; "—" when it has none."""
    return party_of(movement, context.get("lang", "ar")) or "—"


@register.simple_tag
def cash_reference(movement):
    return reference_of(movement) or "—"
