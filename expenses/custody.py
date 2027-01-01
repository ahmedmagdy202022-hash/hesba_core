"""The contracting client, 11 Dec 2026: a custody user («مستخدم عهدة») records expenses out of their own custody cashbox only.

The owner gives a user a custody (``ExpenseCustody``: the user and one cashbox). From then on:

* **one screen:** every page but the expenses register (its list, the new-expense form and the form's quick category)
  is closed to them by ``CustodyFenceMiddleware``; a page they open sends them back to the register, any other POST
  answers 403. The rule is a list of what is allowed, so a screen added later is closed too;
* **one cashbox:** ``expenses.services.record_expense`` refuses any other cashbox for them (the form offers only theirs);
* **no cancelling:** ``cancel_expense`` refuses them (the register shows no cancel button), and the view refuses them
  before any approval request is made, since an approved request would run in their name;
* **the owner reviews:** the register filters by the custody cashbox and by who recorded each expense.

HG-154: a user limited to cashboxes without being fenced (an accountant who also records invoices) is no longer a custody: the
limit is a link between the user and each cashbox, chosen on the cashbox's own form (``cashboxes.access``). This module keeps the
fence and applies the one limit rule to payments, to the new-cash-movement guard and to every request.

What the user may do otherwise still comes from their role; the fence only takes screens away. The owner (or the owner
account) never gets a custody, and the fence never applies to one.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models.signals import pre_save
from django.dispatch import receiver
from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from audit.models import AuditEventType, AuditLog

from cashboxes.access import allowed_cashbox_ids

from .models import ExpenseCustody

FENCED = "fenced"

#: What a custody user may open. Exact paths for the register; prefixes for what every signed-in user needs
#: (HG-156: «/requests/» is the user's own «طلب تعديل» — send, the reply popup's seen mark, and their replies list).
OPEN_PATHS = ("/expenses/", "/expenses/new/", "/expenses/categories/quick/")
OPEN_PREFIXES = ("/profile/password/", "/logout/", "/login/", "/requests/", "/static/", "/manifest", "/sw.js", "/favicon")

WORDS = {
    "ar": {
        "owner": "المالك مش محتاج عهدة.",
        "taken": "المستخدم ده معاه عهدة بالفعل.",
        "inactive": "اختار خزنة شغالة.",
        "cashbox_only": "مستخدم العهدة بيصرف من خزنة عهدته بس.",
        "no_cancel": "مستخدم العهدة مايقدرش يلغي مصروف. اطلب من المالك أو المدير.",
        "attendance_only": "المستخدم ده «حضور وانصراف فقط»؛ غيّر دوره الأول.",
    },
    "en": {
        "owner": "The owner does not need a custody.",
        "taken": "This user already has a custody.",
        "inactive": "Choose an active cashbox.",
        "cashbox_only": "A custody user pays from their custody cashbox only.",
        "no_cancel": "A custody user cannot cancel an expense. Ask the owner or a manager.",
        "attendance_only": "This user is «Attendance only»; change their role first.",
    },
}


def _words(lang):
    return WORDS["en" if lang == "en" else "ar"]


def _exempt(user):
    from sales.short_sales import is_owner

    return is_owner(user)


def custody_of(user):
    """The user's custody (with its cashbox), or None. The owner never has one."""

    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if not hasattr(user, "_expense_custody"):  # once per request: the fence, the menu and the register all ask
        user._expense_custody = None if _exempt(user) else ExpenseCustody.objects.select_related("cashbox").filter(user=user).first()
    return user._expense_custody


def fence_of(user):
    """The user's custody when it fences them to the expenses register, else None. Every custody fences: HG-154 moved the
    «خزنة واحدة» mode (a limit without the fence) to the cashbox links, so this is ``custody_of``."""

    return custody_of(user)


def records_without_register(user):
    """True for a user whose role may record expenses but not open the register («عرض المصروفات»), e.g. a site keeper.

    The menu's «المصروفات» entry and the register need the view permission, so such a user had no way in to the entry form
    (CUSTOMER-006). The menu and the dashboard offer them «تسجيل مصروف» instead. The entry form keeps every check it had:
    the record permission, the cashbox limit and the custody fence are enforced by the view and by ``record_expense``."""

    from permissions.services import user_has_permission

    from .services import RECORD_PERMISSION, VIEW_PERMISSION

    return user_has_permission(user, RECORD_PERMISSION) and not user_has_permission(user, VIEW_PERMISSION)


def check_cashbox(user, cashbox, lang="ar"):
    """Called by ``record_expense``: a user limited to cashboxes (custody or links) pays from those only."""

    allowed = allowed_cashbox_ids(user)
    if allowed is not None and getattr(cashbox, "pk", cashbox) not in allowed:
        raise PermissionDenied(_words(lang)["cashbox_only"])


def check_may_cancel(user, lang="ar"):
    """Called by ``cancel_expense`` and the register's cancel: a custody user cannot cancel."""

    if fence_of(user) is not None:  # a cashbox-only user keeps the cancelling their role gives them
        raise PermissionDenied(_words(lang)["no_cancel"])


def _audit(user, action, custody):
    AuditLog.objects.create(event_type=AuditEventType.CREATE if action == "give_custody" else AuditEventType.DELETE, actor=user,
                            module="expenses", action=action, object_type="ExpenseCustody", object_id=str(custody.pk),
                            after_data={"user_id": custody.user_id, "username": custody.user.get_username(), "cashbox_id": custody.cashbox_id, "mode": custody.mode})


@transaction.atomic
def give(user, cashbox, by, lang="ar"):
    """The owner gives ``user`` a custody of ``cashbox`` (checked by the caller to be one the owner can see)."""

    words = _words(lang)
    if _exempt(user):
        raise ValidationError(words["owner"])
    profile_role = getattr(getattr(user, "hesba_profile", None), "role", None)
    if profile_role is not None and profile_role.code == "attendance_only":  # HG-157: its own fence would send them back and forth
        raise ValidationError(words["attendance_only"])
    from cashboxes.access import check_may_limit

    check_may_limit(by, user, lang)  # HG-155: a manager gives a custody to the people under them only
    if cashbox is None or not cashbox.active:
        raise ValidationError(words["inactive"])
    if ExpenseCustody.objects.select_for_update().filter(user=user).exists():
        raise ValidationError(words["taken"])
    custody = ExpenseCustody.objects.create(user=user, cashbox=cashbox, mode=FENCED, created_by=by)
    _audit(by, "give_custody", custody)
    return custody


@transaction.atomic
def take_back(custody_id, by, lang="ar"):
    from cashboxes.access import check_may_limit

    custody = ExpenseCustody.objects.select_for_update().select_related("user").get(pk=custody_id)
    check_may_limit(by, custody.user, lang)  # HG-155
    _audit(by, "take_back_custody", custody)
    custody.delete()


@receiver(pre_save, sender="cashboxes.CashboxMovement", dispatch_uid="hg153_cashbox_limit")
def _guard_movement(sender, instance, **kwargs):
    """HG-153/154: a user limited to cashboxes causes cash movements on those cashboxes only. Every ``CashboxMovement`` carries who
    made it (``created_by``); a new one on another cashbox is refused whatever service or form made it. The boxes only their own
    screens move (cheques in transit, a courier's collections, unspent gift cards: ``HELD_KINDS``) are not a cashbox anyone picks, so
    a sale that settles through one of them is not refused."""

    if not instance._state.adding or instance.created_by_id is None:
        return
    allowed = allowed_cashbox_ids(instance.created_by, fresh=True)  # from the database, not a copy cached on the user
    if allowed is None or instance.cashbox_id in allowed:
        return
    from cashboxes.models import HELD_KINDS

    if instance.cashbox.kind in HELD_KINDS:
        return
    raise PermissionDenied(_words("ar")["cashbox_only"])


class CustodyFenceMiddleware:
    """A custody user sees the expenses register only (after authentication and the forced password change). The cashboxes
    a user is limited to (custody or links) are set for the request (HG-154)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from entities.current import limited_to_cashbox

        user = getattr(request, "user", None)
        path = request.path
        custody = custody_of(user) if user is not None and user.is_authenticated else None
        if custody is not None and path not in OPEN_PATHS and not path.startswith(OPEN_PREFIXES):
            if request.method in ("GET", "HEAD"):
                lang = "en" if request.GET.get("lang") == "en" else "ar"
                return redirect(f"/expenses/?lang={lang}")
            return HttpResponseForbidden()
        with limited_to_cashbox(allowed_cashbox_ids(user) if user is not None and user.is_authenticated else None):
            return self.get_response(request)
