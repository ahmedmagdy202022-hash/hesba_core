"""HG-156: what the shell needs on every page — may this user write a request, and is an answer waiting for them."""

from . import desk_auto, services


def change_requests(request):
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return {}
    from django.conf import settings

    if getattr(settings, "DEMO_MODE", False):  # the demo has its own «ملاحظاتك» button in the same corner
        from config import demo_lab

        if not demo_lab.is_on(request):  # HG-160: only for a visitor who started the trial of requests, in their own copy
            return {}
        return {"cr_can_send": services.can_send(user), "cr_answer": services.to_show(user), "cr_above_feedback": True}
    desk_auto.on_a_page()  # HG-160: before the answer is looked up, so it is there on this very page
    can_send = services.can_send(user)
    # An answer is shown to its owner whatever their permission is now: they asked while they could.
    return {"cr_can_send": can_send, "cr_answer": services.to_show(user)}
