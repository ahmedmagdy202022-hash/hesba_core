"""HG-154: which cashboxes a user may see, pick and pay from.

A user linked to one or more cashboxes (``CashboxUser``, set on the cashbox's own form) works with those cashboxes only: every
cashbox list and picker offers them alone, and every new cash movement they cause must be on one of them. A user linked to none is
not limited, the owner is never limited, and a user who keeps an expenses-only custody (HG-144, ``expenses.custody``) is limited to
that custody's cashbox, which wins over any link. This replaces the single-cashbox custody mode of HG-153.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from audit.models import AuditEventType, AuditLog

from .models import Cashbox, CashboxUser

WORDS = {
    "ar": {"owner": "المالك بيشوف كل الخزن دايمًا.", "inactive": "اختار خزنة شغالة.",
           "not_yours": "تقييد المديرين وتقييد نفسك للمالك بس. المدير بيقيّد اللي تحته."},
    "en": {"owner": "The owner always sees every cashbox.", "inactive": "Choose an active cashbox.",
           "not_yours": "Only the owner limits managers, or limits themselves. A manager limits the people under them."},
}


def check_may_limit(by, user, lang="ar"):
    """HG-155: who may fence ``user`` (a custody, or a link to a cashbox). The owner may fence anyone but the owner. A manager (anyone holding
    ``cashboxes.manage_cashboxes``) fences only the people under them: not themselves, and not another manager. ``by`` None is the system."""

    if by is None or _is_owner(by):
        return
    from permissions.services import user_has_permission

    if by.pk == user.pk or user_has_permission(user, "cashboxes.manage_cashboxes"):
        raise ValidationError(WORDS["en" if lang == "en" else "ar"]["not_yours"])


def _is_owner(user):
    from sales.short_sales import is_owner

    return is_owner(user)


def allowed_cashbox_ids(user, fresh=False):
    """The pks of the cashboxes ``user`` is limited to, or None when they are not limited. Cached on the user for the request
    unless ``fresh`` (the movement guard reads the database, not a copy)."""

    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if not fresh and hasattr(user, "_cashbox_ids"):
        return user._cashbox_ids
    ids = None
    if not _is_owner(user):
        from expenses.models import ExpenseCustody

        custody_box = ExpenseCustody.objects.filter(user=user).values_list("cashbox_id", flat=True).first()
        if custody_box is not None:  # the expenses-only custody wins
            ids = frozenset([custody_box])
        else:
            linked = frozenset(CashboxUser.objects.filter(user=user).values_list("cashbox_id", flat=True))
            ids = linked or None
    if not fresh:
        user._cashbox_ids = ids
    return ids


def users_of(cashbox):
    return [link.user for link in CashboxUser.objects.filter(cashbox=cashbox).select_related("user").order_by("user__username")]


@transaction.atomic
def set_users(cashbox, users, by, lang="ar"):
    """Make ``users`` exactly the users linked to ``cashbox``. Returns (added, removed) as lists of users."""

    words = WORDS["en" if lang == "en" else "ar"]
    wanted = {user.pk: user for user in users}
    if any(_is_owner(user) for user in wanted.values()):
        raise ValidationError(words["owner"])
    if wanted and not cashbox.active:
        raise ValidationError(words["inactive"])
    current = {link.user_id: link for link in CashboxUser.objects.select_for_update().filter(cashbox=cashbox).select_related("user")}
    added = [user for pk, user in wanted.items() if pk not in current]
    removed = [link.user for pk, link in current.items() if pk not in wanted]
    for user in added + removed:
        check_may_limit(by, user, lang)
    for user in added:
        CashboxUser.objects.create(cashbox=cashbox, user=user, created_by=by)
    CashboxUser.objects.filter(cashbox=cashbox, user__in=removed).delete()
    for user in added + removed:
        AuditLog.objects.create(event_type=AuditEventType.CREATE if user in added else AuditEventType.DELETE, actor=by, module="cashboxes",
                                action="link_cashbox_user" if user in added else "unlink_cashbox_user", object_type="Cashbox", object_id=str(cashbox.pk),
                                after_data={"user_id": user.pk, "username": user.get_username(), "cashbox_id": cashbox.pk})
    return added, removed
