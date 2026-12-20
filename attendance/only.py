"""HG-157: the ready role «حضور وانصراف فقط» (``attendance_only``) for a person whose whole job here is to clock in and out.

The role holds no permission at all. Their login is linked to an employee (the employee's page), and from then on:

* **one screen:** they start on «حضوري وانصرافي» and the menu shows only it; every other page is closed to them by
  ``AttendanceOnlyFenceMiddleware`` (a page they open sends them back to «حضوري وانصرافي», any other POST answers 403).
  The rule is a list of what is allowed, so a screen added later is closed too;
* **what stays open:** that page (clocking, leave requests), the phone and punch calls it makes from the site, their own
  profile and password, sign-in and sign-out, and the static files.

The fence keys on the role's code, not on a permission, because the role has none. A superuser is never fenced, and a user
with any other role is untouched. A user who also holds a custody is fenced by the custody alone (the two fences would
send each other's users back and forth); assigning one to a holder of the other is refused.
"""

from django.http import HttpResponseForbidden
from django.shortcuts import redirect

ROLE_CODE = "attendance_only"

#: What the role may open: the page and the calls it makes (HG-150's phone and punch endpoints), the user's own profile,
#: and what every signed-in user needs.
OPEN_PATHS = ("/staff/attendance/me/", "/staff/attendance/site/phone/", "/staff/attendance/site/phone/options/",
              "/staff/attendance/site/punch/", "/staff/attendance/site/punch/options/")
OPEN_PREFIXES = ("/profile/", "/logout/", "/login/", "/start/", "/static/", "/manifest", "/sw.js", "/favicon", "/healthz/")


def is_attendance_only(user):
    """True for a signed-in user whose role is the ready role «حضور وانصراف فقط»."""

    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if not hasattr(user, "_attendance_only"):  # once per request: the fence, the menu and the landing all ask
        profile = getattr(user, "hesba_profile", None)
        role = getattr(profile, "role", None) if profile is not None else None
        from expenses.custody import custody_of

        # A custody («عهدة») fences its user to the expenses register already: the two fences cannot both send a user
        # elsewhere, so the custody wins (and giving a custody to this role, or this role to a custody user, is refused).
        user._attendance_only = bool(role is not None and role.code == ROLE_CODE and not user.is_superuser and custody_of(user) is None)
    return user._attendance_only


class AttendanceOnlyFenceMiddleware:
    """After authentication and the forced password change; see the module's note."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        path = request.path
        if is_attendance_only(user) and path not in OPEN_PATHS and not path.startswith(OPEN_PREFIXES):
            if request.method in ("GET", "HEAD"):
                lang = "en" if request.GET.get("lang") == "en" else "ar"
                return redirect(f"/staff/attendance/me/?lang={lang}")
            return HttpResponseForbidden()
        return self.get_response(request)
