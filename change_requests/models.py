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
