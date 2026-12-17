"""Shareholders and their withdrawals (HG-146). Owner only: a withdrawal takes money out of the company.

The money side is ``create_cashbox_operation`` / ``cancel_cashbox_operation`` unchanged; this module only checks who may
do it and which cashbox, and records whose withdrawal it was."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum

from audit.models import AuditEventType, AuditLog
from cashboxes.models import Cashbox, CashboxOperationStatus, CashboxOperationType
from cashboxes.services import cancel_cashbox_operation, create_cashbox_operation
from config.money import money_round
from entities import scope as entity_scope
from sales.short_sales import is_owner

from .models import Shareholder, ShareholderWithdrawal

ZERO = money_round(0)
#: The entity path of a withdrawal (through its cashbox), for ``entities.scope``.
WITHDRAWAL_SCOPE = "cashbox__entity"


#: Ahmed, 11 Dec 2026: the accountant too. Both codes together: only the owner and the accountant hold them.
ACCOUNTANT_CODES = ("accounting.manage_accounts", "cashboxes.move_cash")


def can_manage(user):
    """The owner, or whoever keeps the books and moves the cash (the accountant)."""

    from permissions.services import user_has_permission

    if is_owner(user):
        return True
    return bool(user and user.is_authenticated) and all(user_has_permission(user, code) for code in ACCOUNTANT_CODES)


def require_owner(user):
    if not can_manage(user):
        raise PermissionDenied("Only the owner or the accountant manages shareholders and their withdrawals.")


def _audit(user, action, record, reason="", **data):
    AuditLog.objects.create(event_type=AuditEventType.CREATE if action.startswith("add") or action.startswith("record") else AuditEventType.ADJUSTMENT,
                            actor=user, module="shareholders", action=action, object_type=type(record).__name__, object_id=str(record.pk),
                            reason=reason, after_data=data)


def add_shareholder(name, user, phone="", notes=""):
    require_owner(user)
    name = (name or "").strip()
    if not name:
        raise ValidationError("A shareholder needs a name.")
    if Shareholder.objects.filter(name__iexact=name).exists():
        raise ValidationError("A shareholder with this name already exists.")
    shareholder = Shareholder.objects.create(name=name, phone=(phone or "").strip(), notes=(notes or "").strip(), created_by=user)
    _audit(user, "add_shareholder", shareholder, name=name)
    return shareholder


def _next_number():
    last = ShareholderWithdrawal.objects.select_for_update().order_by("-id").first()
    sequence = ShareholderWithdrawal.objects.count() + 1 if last else 1  # DEPLOY-001: count, not the id
    number = f"SHW-{sequence:06d}"
    while ShareholderWithdrawal.objects.filter(number=number).exists():
        sequence += 1
        number = f"SHW-{sequence:06d}"
    return number


@transaction.atomic
def record_withdrawal(*, shareholder, cashbox, amount, withdrawal_date, user, note=""):
    """Pay ``amount`` out of ``cashbox`` to ``shareholder``. Returns the ShareholderWithdrawal."""

    require_owner(user)
    if shareholder is None or not shareholder.active:
        raise ValidationError("Choose an active shareholder.")
    # SEC-007: the cashbox is re-checked here, not only in the form's choices: one of this entity's cashboxes.
    if cashbox is None or not entity_scope.cashboxes(Cashbox.objects).filter(pk=cashbox.pk, active=True).exists():
        raise ValidationError("Choose one of your active cashboxes.")
    amount = money_round(amount)
    if amount <= 0:
        raise ValidationError("The amount must be greater than zero.")
    note = (note or "").strip()
    number = _next_number()
    operation = create_cashbox_operation(
        reference_number=number,
        operation_date=withdrawal_date,
        operation_type=CashboxOperationType.DIRECT_OUT,
        amount=amount,
        reason=f"مسحوبات المساهم {shareholder.name}" + (f": {note}" if note else ""),
        user=user,
        source_cashbox=cashbox,
    )
    withdrawal = ShareholderWithdrawal.objects.create(number=number, shareholder=shareholder, withdrawal_date=withdrawal_date, cashbox=cashbox,
                                                      amount=operation.amount, note=note, cashbox_operation=operation, created_by=user)
    _audit(user, "record_withdrawal", withdrawal, note, number=number, shareholder=shareholder.name, cashbox_id=cashbox.pk, amount=str(amount))
    return withdrawal


@transaction.atomic
def cancel_withdrawal(withdrawal_id, *, reversal_date, reason, user):
    """Give the money back to the cashbox: the cash operation's own append-only reversal."""

    require_owner(user)
    withdrawal = entity_scope.scope(ShareholderWithdrawal.objects.select_for_update(of=("self",)), WITHDRAWAL_SCOPE).select_related("cashbox_operation").filter(
        pk=withdrawal_id).first()
    if withdrawal is None:
        raise ValidationError("Withdrawal not found.")
    if withdrawal.cashbox_operation.status != CashboxOperationStatus.POSTED:
        raise ValidationError("This withdrawal is already cancelled.")
    cancel_cashbox_operation(withdrawal.cashbox_operation_id, reversal_date, reason, user)
    _audit(user, "cancel_withdrawal", withdrawal, reason, number=withdrawal.number)
    return withdrawal


def withdrawals(shareholder=None):
    """This entity's withdrawals (through their cashbox), newest last."""

    queryset = entity_scope.scope(ShareholderWithdrawal.objects.select_related("shareholder", "cashbox", "cashbox_operation", "created_by"), WITHDRAWAL_SCOPE)
    return queryset.filter(shareholder=shareholder) if shareholder is not None else queryset


def posted(queryset):
    return queryset.filter(cashbox_operation__status=CashboxOperationStatus.POSTED)


def total(queryset):
    return money_round(posted(queryset).aggregate(total=Sum("amount"))["total"] or ZERO)


def statement(shareholder, date_from=None, date_to=None):
    """The shareholder's withdrawals and their reversals, each on its own date, and the totals before, in and to the end of
    the window. A withdrawal cancelled later stays in an earlier window (Codex on #517): the money was out then, as the
    dated cashbox and ledger rows say. One cancelled on its own day nets to zero there, so it shows once, marked."""

    events = []
    for withdrawal in withdrawals(shareholder).order_by("withdrawal_date", "id"):
        operation = withdrawal.cashbox_operation
        live = operation.status == CashboxOperationStatus.POSTED
        returned = None if live else (operation.reversal_date or withdrawal.withdrawal_date)
        if returned is not None and returned <= withdrawal.withdrawal_date:
            events.append((withdrawal.withdrawal_date, 0, withdrawal.pk, "withdrawal", withdrawal, live, ZERO))
            continue
        events.append((withdrawal.withdrawal_date, 0, withdrawal.pk, "withdrawal", withdrawal, live, withdrawal.amount))
        if returned is not None:
            events.append((returned, 1, withdrawal.pk, "reversal", withdrawal, live, -withdrawal.amount))
    events.sort(key=lambda event: event[:3])
    brought_forward = money_round(sum((event[6] for event in events if date_from and event[0] < date_from), ZERO))
    running, rows = brought_forward, []
    for day, _, _, kind, withdrawal, live, amount in events:
        if (date_from and day < date_from) or (date_to and day > date_to):
            continue
        running = money_round(running + amount)
        rows.append({"withdrawal": withdrawal, "live": live, "kind": kind, "date": day, "counts": amount != ZERO,
                     "shown": -withdrawal.amount if kind == "reversal" else withdrawal.amount, "running": running})
    return {"brought_forward": brought_forward, "rows": rows, "period_total": money_round(running - brought_forward), "closing": running}
