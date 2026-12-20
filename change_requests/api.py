"""HG-156: the team's side — a scheduled routine reads new requests and writes back a status and a reply.

Auth: ``Authorization: Bearer <token>``. The token is one per client (``TENANT_<SLUG>_CHANGE_REQUESTS_TOKEN``, never in the
code); on a single install (no tenancy) it is ``CHANGE_REQUESTS_TOKEN``. The host name picks the client's database exactly as
for every other request (``config.client_tenancy``), so a routine calls each client's own host with that client's token.
No token set means the endpoint does not exist (404); a wrong or missing token is the same 404, so nothing is learned from it.
The token goes in a header only (a URL lands in access logs).
"""

import hmac
import json

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from . import services
from .models import ChangeRequest, RequestStatus


def token_variable(slug):
    return f"TENANT_{slug.upper()}_CHANGE_REQUESTS_TOKEN"


def expected_token():
    from config.client_tenancy import current_tenant

    slug = current_tenant()  # the client's slug on the customer server, None on a single install
    if slug:
        import os

        return os.environ.get(token_variable(slug), "")
    return getattr(settings, "CHANGE_REQUESTS_TOKEN", "")


def _guard(request):
    expected = expected_token()
    header = request.headers.get("Authorization") or ""
    given = header[7:].strip() if header[:7].lower() == "bearer " else ""
    if not expected or not given or not hmac.compare_digest(given.encode(), expected.encode()):
        raise Http404()


def _row(row):
    return {"id": row.pk, "status": row.status, "created_at": row.created_at.isoformat(), "user": row.user.get_username(),
            "screen": row.path, "screen_title": row.screen_title, "message": row.message, "lang": row.lang,
            "reply": row.reply, "replied_at": row.replied_at.isoformat() if row.replied_at else None,
            "seen_by_user": bool(row.reply_seen_at)}


@csrf_exempt
@never_cache
@login_not_required
def collection(request):
    """GET ``?status=new`` (default ``new``; ``all`` for every status; ``limit`` up to 200): the requests, oldest first."""

    _guard(request)
    if request.method != "GET":
        return JsonResponse({"error": "GET only"}, status=405)
    status = request.GET.get("status", RequestStatus.NEW)
    rows = ChangeRequest.objects.select_related("user").order_by("created_at", "pk")
    if status != "all":
        if status not in RequestStatus.values:
            return JsonResponse({"error": "unknown status"}, status=400)
        rows = rows.filter(status=status)
    try:
        limit = max(1, min(200, int(request.GET.get("limit", 100))))
    except ValueError:
        limit = 100
    return JsonResponse({"statuses": RequestStatus.values, "requests": [_row(row) for row in rows[:limit]]})


@csrf_exempt
@never_cache
@login_not_required
def one(request, pk):
    """GET: one request. POST JSON ``{"status": "...", "reply": "..."}`` (either or both): the answer. The user sees an answer once."""

    _guard(request)
    try:
        row = ChangeRequest.objects.select_related("user").get(pk=pk)
    except ChangeRequest.DoesNotExist:
        return JsonResponse({"error": "not found"}, status=404)
    if request.method == "GET":
        return JsonResponse(_row(row))
    if request.method != "POST":
        return JsonResponse({"error": "GET or POST only"}, status=405)
    try:
        body = json.loads(request.body or b"{}")
        if not isinstance(body, dict):
            raise ValueError
    except ValueError:
        return JsonResponse({"error": "JSON object expected"}, status=400)
    if "status" not in body and "reply" not in body:
        return JsonResponse({"error": "send status and/or reply"}, status=400)
    try:
        row = services.answer(pk, status=body.get("status"), reply=body.get("reply"), actor=None, source="api")
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)
    return JsonResponse(_row(ChangeRequest.objects.select_related("user").get(pk=row.pk)))
