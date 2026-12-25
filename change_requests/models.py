"""HG-156: «طلب تعديل» — a customer user writes what they want changed, on any screen; the team answers; the user sees the answer once.

Lives on the default database, so every client's own database gets its own table (``migrate_tenants``). Not the demo's
``feedback`` app, which is routed to a separate database.
"""

from django.conf import settings
from django.db import models


class RequestStatus(models.TextChoices):
    NEW = "new", "جديد"
    REVIEW = "review", "قيد المراجعة"
    APPROVED = "approved", "اتوافق عليه"
    REJECTED = "rejected", "مش هيتعمل"
    DONE = "done", "اتنفّذ"


#: The statuses that are an answer to the user (the popup is for these, or for any reply text).
DECIDED = (RequestStatus.APPROVED, RequestStatus.REJECTED, RequestStatus.DONE)


class ChangeRequest(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="change_requests")
    path = models.CharField(max_length=300, blank=True)  # the screen it was sent from
    screen_title = models.CharField(max_length=160, blank=True)
    message = models.TextField(max_length=2000)
    lang = models.CharField(max_length=2, default="ar")
    status = models.CharField(max_length=10, choices=RequestStatus.choices, default=RequestStatus.NEW)
    reply = models.TextField(max_length=2000, blank=True)
    replied_at = models.DateTimeField(null=True, blank=True)
    reply_seen_at = models.DateTimeField(null=True, blank=True)  # set the first time the popup shows it
    reply_read_at = models.DateTimeField(null=True, blank=True)  # set when the user opens the notifications list; null = unread
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["user", "reply_seen_at"], name="chreq_user_seen"),  # the popup's query, on every page
            models.Index(fields=["status", "created_at"], name="chreq_status_created"),
        ]

    def __str__(self):
        return f"#{self.pk} {self.get_status_display()}"


class DeskStage(models.TextChoices):
    CLAIMED = "claimed", "بيتدرس"
    PROPOSED = "proposed", "مستني المراجعة"
    REVIEWED = "reviewed", "اتراجع ومستني النشر"
    RETURNED = "returned", "راجع للمنفذ"
    STUCK = "stuck", "محتاج حد يبص عليه"
    HELD = "held", "مفيش جديد في الإصدار ده"
    PUBLISHED = "published", "الرد وصل"
    CANCELLED = "cancelled", "حد رد أو قفل الطلب من بره"
    READY = "ready", "متوافق عليه ومستني إصداره"  # desk_auto: not an open round, and never shown to the customer


#: A request has at most one round in these at a time.
DESK_OPEN = (DeskStage.CLAIMED, DeskStage.PROPOSED, DeskStage.REVIEWED, DeskStage.RETURNED, DeskStage.STUCK)


class DeskWork(models.Model):
    """HG-160: one round of the team's work on a request (``change_requests/desk.py``). The customer never sees this table: they
    see only what a published round wrote into the request itself."""

    request = models.ForeignKey(ChangeRequest, on_delete=models.CASCADE, related_name="desk_work")
    stage = models.CharField(max_length=10, choices=DeskStage.choices, default=DeskStage.CLAIMED)
    seen_state = models.CharField(max_length=64)  # the request, and the last time anyone answered it, when this round began
    settled_state = models.CharField(max_length=64, blank=True)  # the same, as this round left it (published or held)
    replaces_human = models.BooleanField(default=False)  # opened by a separate signed permission to replace a person's reply
    run = models.CharField(max_length=64, blank=True)  # the worker's run that holds the ticket
    claimed_at = models.DateTimeField(null=True, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)  # claims without a draft
    items = models.JSONField(default=list, blank=True)  # [{"key", "state", "evidence", "switch"}]: every point the customer asked for
    status = models.CharField(max_length=10, choices=RequestStatus.choices, blank=True)  # worked out from the items, never chosen
    reply = models.TextField(max_length=2000, blank=True)
    release = models.CharField(max_length=40, blank=True)  # the version that was running
    digest = models.CharField(max_length=64, blank=True)  # what is reviewed and approved, word for word
    review = models.JSONField(default=dict, blank=True)  # {"key", "points"}: whose signature, and what they checked for each point
    approved_by = models.CharField(max_length=64, blank=True)  # the approver's key, where the policy asks for one
    note = models.CharField(max_length=500, blank=True)  # internal
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(fields=["request"], condition=models.Q(stage__in=["claimed", "proposed", "reviewed", "returned", "stuck"]),
                                    name="chreq_one_open_round"),
            # One request under study per client: each client has its own database, so this never holds up another one.
            models.UniqueConstraint(fields=["stage"], condition=models.Q(stage="claimed"), name="chreq_one_under_study"),
            models.UniqueConstraint(fields=["request"], condition=models.Q(stage="ready"), name="chreq_one_ready"),
        ]

    def __str__(self):
        return f"#{self.request_id} {self.stage}"
