"""FB-27: the actions the owner can hold for a second person's approval.

Each one is a cancellation or reversal of a posted document, sent from its own screen with a reason (and, for some,
a reversal date). ``run`` calls the same service that screen calls, in the requester's name.
"""

from dataclasses import dataclass
from datetime import date
from typing import Callable


@dataclass(frozen=True)
class Action:
    code: str
    ar: str
    en: str
    url: Callable[[int], str]
    run: Callable
    model: str  # "app.Model" of the document
    scope: str  # its entities.scope path, so a request is decided only where the document can be seen
    permissions: tuple  # what the screen asks of the person acting (any one of them), checked again on approval

    def visible_ids(self):
        """The documents of this kind the person working now can see (entities scope), as a subquery."""

        from django.apps import apps

        from entities import scope as entity_scope

        model = apps.get_model(self.model)
        return entity_scope.scope(model.objects, getattr(entity_scope, self.scope)).values("pk")

    def visible(self, object_id):
        return self.visible_ids().filter(pk=object_id).exists()

    def reachable_by(self, object_id, user):
        """Whether ``user`` may still work on the document, in any entity they are allowed (Codex #280)."""

        from django.apps import apps

        from entities import scope as entity_scope

        model = apps.get_model(self.model)
        path = getattr(entity_scope, self.scope)
        paths = path if isinstance(path, tuple) else (path,)  # an operation between two places: either side will do
        return any(entity_scope.for_user(model.objects.all(), one, user).filter(pk=object_id).exists() for one in paths)


def _day(data):
    return date.fromisoformat(data["reversal_date"])


def _cancel_sales_invoice(request):
    from sales.services import cancel_posted_sales_invoice

    cancel_posted_sales_invoice(request.object_id, request.requested_by, request.data.get("reason", ""))


def _cancel_purchase_invoice(request):
    from projects.delivery import cancel_with_delivery  # HG-152: a delivered invoice gives its site issue back first

    cancel_with_delivery(request.object_id, request.requested_by, request.data.get("reason", ""))


def _cancel_customer_payment(request):
    from sales.services import cancel_customer_payment

    cancel_customer_payment(request.object_id, request.requested_by, request.data.get("reason", ""))


def _cancel_supplier_payment(request):
    from purchases.services import cancel_supplier_payment

    cancel_supplier_payment(request.object_id, request.requested_by, request.data.get("reason", ""))


def _reverse_sales_return(request):
    from sales.services import cancel_sales_return

    cancel_sales_return(request.object_id, reversal_date=_day(request.data), reason=request.data.get("reason", ""), user=request.requested_by)


def _reverse_purchase_return(request):
    from purchases.services import cancel_purchase_return

    cancel_purchase_return(request.object_id, reversal_date=_day(request.data), reason=request.data.get("reason", ""), user=request.requested_by)


def _cancel_expense(request):
    from expenses.services import cancel_expense

    cancel_expense(request.object_id, reversal_date=_day(request.data), reason=request.data.get("reason", ""), user=request.requested_by)


def _reverse_stock_operation(request):
    from inventory.services import cancel_stock_operation
    from manufacturing.guards import before_stock_operation_reversal

    # F11b (HG-102): the stock screen no longer sends a production run's or order's operation here; a request that
    # was already waiting for one fails with the reason, and nothing moves.
    before_stock_operation_reversal(request.object_id)
    cancel_stock_operation(request.object_id, reversal_date=_day(request.data), reason=request.data.get("reason", ""), user=request.requested_by)


def _reverse_cash_operation(request):
    from django.core.exceptions import ValidationError

    from cashboxes.models import CashboxOperation
    from cashboxes.services import cancel_cashbox_operation

    if CashboxOperation.objects.filter(pk=request.object_id, shareholder_withdrawal__isnull=False).exists():
        # HG-146: a request waiting for a shareholder's withdrawal fails with the reason, and nothing moves.
        raise ValidationError("This operation is a shareholder's withdrawal; cancel it from the shareholders screen.")
    cancel_cashbox_operation(request.object_id, reversal_date=_day(request.data), reason=request.data.get("reason", ""), user=request.requested_by)


def _gift_card_breakage(request):
    from giftcards.models import GiftCard
    from giftcards.services import breakage

    breakage(GiftCard.objects.get(pk=request.object_id), request.requested_by, request.data.get("reason", ""))


def _gift_card_reverse(request):
    from giftcards.models import GiftCardEntry
    from giftcards.services import reverse

    entry = GiftCardEntry.objects.get(pk=request.object_id)  # the request is held per entry (a card has a sale and write-offs)
    reverse(entry, _day(request.data), request.data.get("reason", ""), request.requested_by)


def _production_run_page(pk):
    # HG-107: in a restaurant (manufacturing pages closed) a kitchen preparation is cancelled from its dish's page; the
    # approvals screen links there, and the module check on approval asks that page, not the closed run page.
    from manufacturing.guards import run_page

    return run_page(pk)


def _cancel_production_run(request):
    from manufacturing.models import ProductionRun
    from manufacturing.services import cancel_run

    lang = "en" if request.data.get("lang") == "en" else "ar"  # a refusal is kept in the language the requester worked in
    cancel_run(ProductionRun.objects.get(pk=request.object_id), request.requested_by, reason=request.data.get("reason", ""), lang=lang)


ACTIONS = {action.code: action for action in (
    Action("sales.cancel_invoice", "إلغاء فاتورة بيع مترحّلة", "Cancel a posted sales invoice", lambda pk: f"/sales/{pk}/", _cancel_sales_invoice, "sales.SalesInvoice", "SALES_INVOICE", ("sales.return_sale",)),
    Action("sales.reverse_return", "عكس مرتجع مبيعات", "Reverse a sales return", lambda pk: f"/sales/returns/{pk}/", _reverse_sales_return, "sales.SalesReturn", "SALES_RETURN", ("sales.return_sale",)),
    Action("sales.cancel_payment", "إلغاء تحصيل من عميل", "Cancel a customer collection", lambda pk: "/sales/collections/", _cancel_customer_payment, "sales.CustomerPayment", "CUSTOMER_PAYMENT", ("sales.receive_customer_payment",)),
    Action("purchases.cancel_invoice", "إلغاء فاتورة شراء مترحّلة", "Cancel a posted purchase invoice", lambda pk: f"/purchases/{pk}/", _cancel_purchase_invoice, "purchases.PurchaseInvoice", "PURCHASE_INVOICE", ("purchases.return_purchase",)),
    Action("purchases.reverse_return", "عكس مرتجع مشتريات", "Reverse a purchase return", lambda pk: f"/purchases/returns/{pk}/", _reverse_purchase_return, "purchases.PurchaseReturn", "PURCHASE_RETURN", ("purchases.return_purchase",)),
    Action("purchases.cancel_payment", "إلغاء دفعة لمورد", "Cancel a supplier payment", lambda pk: "/purchases/payments/", _cancel_supplier_payment, "purchases.SupplierPayment", "SUPPLIER_PAYMENT", ("purchases.pay_supplier",)),
    Action("expenses.cancel", "إلغاء مصروف", "Cancel an expense", lambda pk: "/expenses/", _cancel_expense, "expenses.Expense", "EXPENSE", ("cashboxes.record_expenses",)),
    Action("inventory.reverse_operation", "عكس تسوية أو تحويل مخزون", "Reverse a stock adjustment or transfer", lambda pk: "/inventory/operations/", _reverse_stock_operation, "inventory.StockOperation", "STOCK_OPERATION", ("inventory.transfer_stock", "inventory.adjust_stock")),
    Action("cashboxes.reverse_operation", "عكس حركة خزنة", "Reverse a cashbox operation", lambda pk: "/cashboxes/operations/", _reverse_cash_operation, "cashboxes.CashboxOperation", "CASHBOX_OPERATION", ("cashboxes.move_cash",)),
    # S6 (HG-071): writing off a gift card's unspent rest, and reversing a card's sale or write-off.
    Action("giftcards.breakage", "شطب باقي كارت هدية (إيراد متنوع)", "Write off a gift card's rest (sundry income)", lambda pk: f"/giftcards/{pk}/", _gift_card_breakage, "giftcards.GiftCard", "GIFT_CARD", ("giftcards.breakage",)),
    Action("giftcards.reverse", "عكس بيع كارت هدية أو شطبه", "Reverse a gift card's sale or write-off", lambda pk: f"/giftcards/entry/{pk}/", _gift_card_reverse, "giftcards.GiftCardEntry", "GIFT_CARD_ENTRY", ("giftcards.breakage",)),
    # Manufacturing F11 (HG-100): cancelling a production run reverses its stock adjustments, so it can be held like them.
    Action("manufacturing.cancel_run", "إلغاء تشغيلة إنتاج", "Cancel a production run", _production_run_page, _cancel_production_run, "manufacturing.ProductionRun", "PRODUCTION_RUN", ("inventory.adjust_stock",)),
)}


def label(code, lang="ar"):
    action = ACTIONS.get(code)
    return (action.en if lang == "en" else action.ar) if action else code
