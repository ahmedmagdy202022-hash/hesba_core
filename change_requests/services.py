"""HG-156: send a request, answer it, show the answer once."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from audit.models import AuditEventType, AuditLog
from permissions.services import user_has_permission

from . import desk_wake
from .models import DESK_OPEN, ChangeRequest, DeskWork, RequestStatus

PERMISSION = "change_requests.submit"
MAX_MESSAGE = 2000

WORDS = {
    "ar": {"empty": "اكتب الطلب الأول.", "long": "الطلب طويل، اختصره شوية.", "status": "حالة غير معروفة.", "reply_long": "الرد طويل."},
    "en": {"empty": "Write the request first.", "long": "The request is too long.", "status": "Unknown status.", "reply_long": "The reply is too long."},
}


def can_send(user):
    return user_has_permission(user, PERMISSION)


def send(user, message, path="", title="", lang="ar"):
    """The signed-in user's request, tied to the screen it came from. Needs ``change_requests.submit``."""

    if not can_send(user):
        raise PermissionDenied
    words = WORDS["en" if lang == "en" else "ar"]
    message = (message or "").strip()
    if not message:
        raise ValidationError(words["empty"])
    if len(message) > MAX_MESSAGE:
        raise ValidationError(words["long"])
    path = (path or "")[:300]
    if not path.startswith("/"):  # a path on this site, never a full address
        path = ""
    row = ChangeRequest.objects.create(user=user, message=message, path=path, screen_title=(title or "")[:160], lang="en" if lang == "en" else "ar")
    desk_wake.after_commit()  # HG-160: off unless configured; says only that something arrived
    return row


def to_show(user):
    """The oldest answer this user has not seen yet, or None. One indexed query."""

    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return ChangeRequest.objects.filter(user=user, replied_at__isnull=False, reply_seen_at__isnull=True).order_by("replied_at", "pk").first()


def mark_seen(user, pk):
    """Mark one of this user's answers as seen (only theirs, only once). Returns how many rows changed."""

    return ChangeRequest.objects.filter(user=user, pk=pk, replied_at__isnull=False, reply_seen_at__isnull=True).update(reply_seen_at=timezone.now())


def notifications(user):
    """The user's answered requests, newest answer first (a queryset, to be paged): what «طلباتي وردودها» lists. Own rows only."""

    if user is None or not getattr(user, "is_authenticated", False):
        return ChangeRequest.objects.none()
    return ChangeRequest.objects.filter(user=user, replied_at__isnull=False).order_by("-replied_at", "-pk")


def waiting(user, limit=30):
    """The user's requests that have no answer yet, each with the stage it is really at. HG-160: «قيد المراجعة» is worked out from the
    desk's open round and never written: the status itself changes only with an answer."""

    rows = list(ChangeRequest.objects.filter(user=user, replied_at__isnull=True).order_by("-created_at", "-pk")[:limit])
    studied = set(DeskWork.objects.filter(request__in=rows, stage__in=DESK_OPEN).values_list("request_id", flat=True))
    for row in rows:
        if row.status == RequestStatus.NEW and row.pk in studied:
            row.status = RequestStatus.REVIEW
    return rows


def unread_count(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return 0
    return ChangeRequest.objects.filter(user=user, replied_at__isnull=False, reply_read_at__isnull=True).count()


def mark_read(user, ids):
    """Mark these answers (the ones on screen) as read — only this user's, only answered, only the unread. Returns how many changed."""

    return ChangeRequest.objects.filter(user=user, pk__in=list(ids), replied_at__isnull=False, reply_read_at__isnull=True).update(reply_read_at=timezone.now())


def mark_all_read(user):
    """Read every answer (used by tests and tools; the list page marks only the page it shows)."""

    return ChangeRequest.objects.filter(user=user, replied_at__isnull=False, reply_read_at__isnull=True).update(reply_read_at=timezone.now())


@transaction.atomic
def answer(pk, status=None, reply=None, actor=None, source="api"):
    """Set a request's status and/or reply (the team side). A new answer (a decision, or a changed reply text) shows to the user
    once. Returns the request. Raises ValidationError for an unknown status."""

    request = ChangeRequest.objects.select_for_update().get(pk=pk)
    words = WORDS["ar"]
    before = {"status": request.status, "reply": request.reply}
    if status is not None:
        if status not in RequestStatus.values:
            raise ValidationError(words["status"])
    if reply is not None:
        reply = str(reply).strip()
        if len(reply) > MAX_MESSAGE:
            raise ValidationError(words["reply_long"])
    new_status = status if status is not None else request.status
    new_reply = reply if reply is not None else request.reply
    is_answer = (new_status in (RequestStatus.APPROVED, RequestStatus.REJECTED, RequestStatus.DONE) and new_status != request.status) or \
                (bool(new_reply) and new_reply != request.reply)
    request.status = new_status
    request.reply = new_reply
    if is_answer:
        request.replied_at = timezone.now()
        request.reply_seen_at = None
        request.reply_read_at = None  # a new answer is unread again in the notifications
    request.save()
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=actor, module="change_requests", action=f"answer_request_{source}",
                            object_type="ChangeRequest", object_id=str(request.pk),
                            before_data=before, after_data={"status": request.status, "reply_set": bool(request.reply)})
    return request
