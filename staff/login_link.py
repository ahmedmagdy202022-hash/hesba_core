"""HG-157: the sign-in address an owner or manager sends to an employee, so that they can sign in and clock in and out.

The address is built from the request's own host (each client has their own domain), and goes to the sign-in page with
«حضوري وانصرافي» as the page to open after it. The message offered for WhatsApp names the sign-in name and **never the
password**: the owner gives that on their own.
"""

from urllib.parse import quote

from django.urls import reverse

from printing.share import whatsapp_link

NEXT_PATH = "/staff/attendance/me/"

MESSAGES = {
    "ar": "أهلاً {name}، ده رابط الدخول على حِسْبَة عشان تسجّل حضورك وانصرافك:\n{url}\nاسم الدخول: {username}\nكلمة السر هتاخدها من صاحب الشغل.",
    "en": "Hi {name}, this is your Hesba sign-in address for clocking in and out:\n{url}\nSign-in name: {username}\nYou will get the password from the owner.",
}


def login_url(request):
    """The sign-in page on this host, opening «حضوري وانصرافي» after it."""

    return f"{request.build_absolute_uri(reverse('login'))}?next={quote(NEXT_PATH, safe='/')}"


def login_box(request, employee, lang="ar"):
    """What the employee page shows for an employee who has a sign-in, or None."""

    user = employee.user
    if user is None or not user.is_active:
        return None
    url = login_url(request)
    text = MESSAGES["en" if lang == "en" else "ar"].format(name=employee.name, url=url, username=user.get_username())
    return {"url": url, "username": user.get_username(), "whatsapp": whatsapp_link(employee.phone, text)}
