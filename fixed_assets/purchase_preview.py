"""HG-159: the figures behind the asset dialog on the purchase form. It reads; it never writes."""

from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_POST

from permissions.decorators import require_permission
from settings_core.templatetags.hesba_format import money as money_text

from . import from_purchase, purchase_posting
from .views import category_choices


def dialog(lang, form, user, editing=None):
    """What the purchase form needs to draw the dialog, or None while the feature is off. ``mode`` says what keeping the details
    means for this user: the writer approves by it; the accountant approves later; on a colleague's draft, its writer does."""

    mode = from_purchase.approver()
    if not mode:
        return None
    if mode == from_purchase.WRITER and editing is not None and editing.status == "draft" and not from_purchase.may_approve(user, mode, editing):
        mode = "colleague"
    project = form.fields.get("project")
    return {"mode": mode, "categories": category_choices(lang), "projects": [(one.pk, f"{one.code} · {one.name}") for one in project.queryset] if project is not None else []}


def _lines(request, lang):
    """The invoice lines as typed, in base units, and which of them each form row is."""

    from purchases.forms import PurchaseLineFormSet, PurchaseLineInputForm
    from units.services import convert_lines

    try:
        count = min(int(request.POST.get("lines-TOTAL_FORMS") or 0), PurchaseLineFormSet.max_num)
    except ValueError:
        count = 0
    lines, where = [], {}
    for number in range(count):
        if not (request.POST.get(f"lines-{number}-item") or "").strip():
            continue
        row = PurchaseLineInputForm(request.POST, prefix=f"lines-{number}", lang=lang)
        if not row.is_valid() or row.cleaned_data.get("quantity") in (None, 0) or row.cleaned_data.get("unit_purchase_price") is None:
            raise ValidationError(from_purchase.WORDS[lang]["lines"])
        where[number] = len(lines)
        lines.append(row.cleaned_data)
    return convert_lines(lines, "unit_purchase_price", lang), where


def refuse(header):
    """What an invoice with an asset line may not have, said while it is being written; posting refuses it as well."""

    from taxes.services import vat_enabled

    if header.get("direct_to_site"):
        raise ValidationError(purchase_posting.SITE)
    if header.get("project") is not None:
        raise ValidationError(purchase_posting.PROJECT)
    if header.get("tax_amount") and not vat_enabled():
        raise ValidationError(purchase_posting.TAX)


@require_POST
@require_permission("purchases.create_purchase_invoice")
def preview(request):
    if not from_purchase.approver():
        raise Http404
    from purchases.forms import PurchaseDraftForm
    from purchases.views import _projects_on

    lang = "en" if request.POST.get("lang") == "en" else "ar"
    words = from_purchase.WORDS[lang]
    try:
        lines, where = _lines(request, lang)
        header = PurchaseDraftForm(request.POST, lang=lang, link_project=_projects_on())
        header.is_valid()  # only its figures are read here: a supplier not chosen yet does not matter
        if "discount_amount" in header.errors or "tax_amount" in header.errors:
            raise ValidationError(words["bad"])
        refuse(header.cleaned_data)
        try:
            data, number = from_purchase.typed_plan(request.POST.get("asset")) or {}, int(request.POST.get("line") or 0)
        except ValueError:
            raise ValidationError(words["bad"])
        if number not in where:
            raise ValidationError(words["lines"])
        costs = from_purchase.line_costs(lines, discount=header.cleaned_data.get("discount_amount"), tax_amount=header.cleaned_data.get("tax_amount"), lang=lang)
        at = where[number]
        project = header.fields.get("project")
        if data.get("cost_only"):
            return JsonResponse({"ok": True, "cost": money_text(costs[at]), "quantity": str(lines[at]["quantity"].normalize().to_integral_value()) if lines[at]["quantity"] % 1 == 0 else ""})
        config, line = from_purchase.config(), lines[at]
        day = header.cleaned_data.get("invoice_date")
        details = from_purchase.read_details(data, line["quantity"], projects=list(project.queryset) if project is not None else [], lang=lang)
        result = from_purchase.figures(details, costs[at], line["quantity"], invoice_date=day, stock_item=line["item"].is_stock_tracked, limit=config["limit"], basis=config["basis"], lang=lang)
        part = purchase_posting.line_seal(line["item"].pk, line["quantity"], costs[at], day, header.cleaned_data.get("receiving_location"))
    except ValidationError as error:
        from settings_core.ui_messages import translate

        return JsonResponse({"ok": False, "error": " ".join(translate(message, lang) for message in error.messages)})
    project = result["project"]
    return JsonResponse({
        "ok": True, "seal": purchase_posting.seal(part, details, config["basis"]), "cost": money_text(result["cost"]), "months": result["months"], "monthly": money_text(result["monthly"]), "total": money_text(result["total"]),
        "salvage": money_text(result["salvage"]), "warnings": result["warnings"],
        "units": [{"number": one["number"], "tag": one["tag"], "cost": money_text(one["cost"]), "monthly": money_text(one["monthly"])} for one in result["units"]],
        "project": {"name": project["name"], "months": project["months"], "total": money_text(project["total"]), "rest": money_text(project["rest"])} if project else None,
        "schedule": [{"month": row["month"].strftime("%Y-%m"), "amount": money_text(row["amount"]), "book_value": money_text(row["book_value"]),
                      "project": money_text(row["project"]) if row["project"] else "—"} for row in result["schedule"]],
    })
