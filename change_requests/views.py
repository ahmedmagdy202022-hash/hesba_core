"""HG-156: the signed-in user's side — send a request from any screen, mark an answer as seen."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.shortcuts import render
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


WORDS = {
    "ar": {"title": "طلباتي وردودها", "intro": "الطلبات اللي بعتّها والردود اللي جاتلك عليها. الرد بيظهر لك مرة في نافذة، وبعدها بيفضل هنا.",
           "empty": "لسه مفيش ردود على طلباتك.", "asked": "طلبك", "reply": "الرد", "when": "تاريخ الرد", "screen": "الشاشة", "new": "جديد",
           "pending": "طلبات لسه مستنية رد", "pending_one": "لسه مستني رد"},
    "en": {"title": "My requests and replies", "intro": "The requests you sent and the replies to them. A reply pops up once, then stays here.",
           "empty": "No replies to your requests yet.", "asked": "Your request", "reply": "Reply", "when": "Replied on", "screen": "Screen", "new": "New",
           "pending": "Requests still waiting", "pending_one": "Waiting for a reply"},
}


def mine(request):
    """«طلباتي وردودها»: the signed-in user's answered requests (their own only). Opening it marks them read."""

    lang = "en" if request.GET.get("lang") == "en" else "ar"
    from config.paging import page_of

    page = page_of(request, services.notifications(request.user))
    rows = list(page.object_list)
    unread = {row.pk for row in rows if row.reply_read_at is None}
    waiting = list(services.waiting(request.user))
    services.mark_read(request.user, [row.pk for row in rows])  # only the replies on screen: older unread ones stay unread
    words = WORDS[lang]
    return render(request, "change_requests/mine.html", {
        "lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": words, "page_title": words["title"], "section": "settings",
        "rows": rows, "page": page, "unread": unread, "waiting": waiting,
    })
