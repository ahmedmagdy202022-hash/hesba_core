"""HG-156: the signed-in user's side — send a request from any screen, mark an answer as seen."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from . import services


@require_POST
def send(request):
    if not services.can_send(request.user):
        raise PermissionDenied
    lang = "en" if request.POST.get("lang") == "en" else "ar"
    try:
        row = services.send(request.user, request.POST.get("message"), request.POST.get("path"), request.POST.get("title"), lang)
    except ValidationError as exc:
        return JsonResponse({"ok": False, "error": " ".join(exc.messages)}, status=400)
    return JsonResponse({"ok": True, "id": row.pk})


@require_POST
def seen(request, pk):
    services.mark_seen(request.user, pk)  # only the user's own answer, and only once; anyone else's id changes nothing
    return JsonResponse({"ok": True})
