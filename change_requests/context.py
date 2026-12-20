"""HG-156: what the shell needs on every page — may this user write a request, and is an answer waiting for them."""

from . import services


def change_requests(request):
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return {}
    from django.conf import settings

    if getattr(settings, "DEMO_MODE", False):  # the demo has its own «ملاحظاتك» button in the same corner
        return {}
    can_send = services.can_send(user)
    # An answer is shown to its owner whatever their permission is now: they asked while they could.
    return {"cr_can_send": can_send, "cr_answer": services.to_show(user)}
