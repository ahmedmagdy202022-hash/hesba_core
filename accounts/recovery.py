"""ACCOUNT-RECOVERY: a user who forgot the password or the username recovers it without calling us.

Two public pages, both CSRF-protected and both answering 404 on a showcase (DEMO_MODE: its logins are public):

* ``/account/recover/``: when outgoing email is set up (the same test the daily email uses) one form asks for the
  email address; whoever has an active account on that address gets ONE message with every username and a reset
  link for each. The answer is the same neutral page whether or not the address is known. When email is not set up
  there is no form, only the plain steps (the owner sets a temporary password from user management).
* ``/account/reset/<uidb64>/<token>/``: Django's own signed, expiring, single-use token (it stops working as soon as
  the password changes). The new password goes through AUTH_PASSWORD_VALIDATORS. The user is NOT signed in after.

The link in the email is built from the request's own host, never from PUBLIC_BASE_URL: the customer server serves
many clients from one process and picks the client by host (config/client_tenancy.py), so a server-wide URL would
send one client's user to another client's address. Django has already checked that host against ALLOWED_HOSTS.

Nothing here touches the permission core, models, migrations or the admin's temporary-password flow.
"""

import hashlib
import logging

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.contrib.auth.views import PasswordResetConfirmView
from django.core.cache import cache
from django.core.mail import send_mail
from django.http import Http404
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

from audit.models import AuditEventType, AuditLog
from config.client_ip import client_ip  # SEC-003: forwarded headers trusted only behind Render
from settings_core.daily_email import email_ready

from .models import UserProfile


logger = logging.getLogger(__name__)

# At most this many recovery requests per hour from one address, and for one email address.
RECOVER_LIMIT = 5
RECOVER_WINDOW_SECONDS = 3600


WORDS = {
    "ar": {
        "page_recover": "استعادة الحساب - حسبة",
        "page_reset": "كلمة سر جديدة - حسبة",
        "recover_title": "نسيت اسم المستخدم أو كلمة السر؟",
        "recover_intro": "اكتب الإيميل المسجّل على حسابك. هنبعتلك رسالة فيها اسم المستخدم ورابط تختار منه كلمة سر جديدة.",
        "email": "الإيميل",
        "email_ph": "name@example.com",
        "send": "ابعتلي الرسالة",
        "email_invalid": "اكتب إيميل صحيح.",
        "sent_title": "راجع إيميلك",
        "sent_body": "لو الإيميل ده مسجّل على حساب شغّال، بعتنا عليه رسالة فيها اسم المستخدم ورابط كلمة السر الجديدة. الرسالة ممكن تتأخر دقايق، وراجع كمان فولدر الرسائل غير المرغوبة (Spam).",
        "sent_hours": "الرابط شغّال لمدة {hours} ساعة بس ولمرة واحدة.",
        "back": "الرجوع لتسجيل الدخول",
        "again": "ابعت لإيميل تاني",
        "none_title": "استعادة الحساب",
        "none_intro": "الإيميل لسه مش متظبّط على السيرفر ده، فمش هنقدر نبعتلك رسالة. الخطوات:",
        "none_step_employee": "لو انت موظف (كاشير، محاسب، أمين مخزن…): اطلب من صاحب النشاط أو المدير يحط لك كلمة سر مؤقتة من «الإعدادات ← المستخدمون». هتغيّرها أول ما تدخل. واسم المستخدم هتلاقيه عنده في نفس الشاشة.",
        "none_step_owner": "لو انت صاحب النشاط: اتواصل مع الدعم الفني وهنرجّعلك الحساب.",
        "none_contact": "الدعم الفني",
        "none_whatsapp": "واتساب",
        "none_call": "اتصال",
        "reset_title": "اختار كلمة سر جديدة",
        "reset_intro": "اكتب كلمة السر الجديدة مرتين. 8 حروف على الأقل ومش أرقام بس.",
        "new_password1": "كلمة السر الجديدة",
        "new_password2": "تأكيد كلمة السر الجديدة",
        "reset_save": "حفظ كلمة السر",
        "expired_title": "الرابط ده انتهى أو اتستخدم قبل كده",
        "expired_body": "روابط كلمة السر شغّالة لمدة محدودة ولمرة واحدة. اطلب رابط جديد وجرّب تاني.",
        "expired_again": "اطلب رابط جديد",
        "done": "تم تغيير كلمة السر. سجّل الدخول بيها دلوقتي.",
        "language": "اختيار اللغة",
    },
    "en": {
        "page_recover": "Account recovery - Hesba",
        "page_reset": "New password - Hesba",
        "recover_title": "Forgot username or password?",
        "recover_intro": "Type the email address on your account. We will send you a message with your username and a link to choose a new password.",
        "email": "Email",
        "email_ph": "name@example.com",
        "send": "Send me the message",
        "email_invalid": "Enter a valid email address.",
        "sent_title": "Check your email",
        "sent_body": "If this address belongs to an active account, we have sent a message with the username and the link for a new password. It can take a few minutes; check your spam folder too.",
        "sent_hours": "The link works for {hours} hours only, and once.",
        "back": "Back to sign in",
        "again": "Use another email",
        "none_title": "Account recovery",
        "none_intro": "Email is not set up on this server yet, so we cannot send you a message. The steps:",
        "none_step_employee": "If you are an employee (cashier, accountant, stock keeper...): ask the business owner or manager to set a temporary password for you under Settings > Users. You will change it as soon as you sign in. Your username is on that same screen.",
        "none_step_owner": "If you are the business owner: contact support and we will recover the account for you.",
        "none_contact": "Support",
        "none_whatsapp": "WhatsApp",
        "none_call": "Call",
        "reset_title": "Choose a new password",
        "reset_intro": "Type the new password twice. At least 8 characters, not only digits.",
        "new_password1": "New password",
        "new_password2": "Confirm new password",
        "reset_save": "Save password",
        "expired_title": "This link has expired or was already used",
        "expired_body": "Password links work for a limited time and only once. Request a new link and try again.",
        "expired_again": "Request a new link",
        "done": "Your password was changed. Sign in with it now.",
        "language": "Language",
    },
}

EMAIL_SUBJECT = "حسبة - استعادة الحساب / Hesba - account recovery"


def _lang(request):
    return "en" if request.GET.get("lang") == "en" or request.POST.get("lang") == "en" else "ar"


def _demo_off():
    # A showcase's logins and password are public, so there is nothing to recover and nothing to reset.
    if getattr(settings, "DEMO_MODE", False):
        raise Http404


def link_hours():
    return max(1, round(settings.PASSWORD_RESET_TIMEOUT / 3600))


def support_contact():
    """The optional support number as digits only (a wa.me link needs no plus or spaces); "" when not set."""

    return "".join(ch for ch in (getattr(settings, "SUPPORT_CONTACT_WHATSAPP", "") or "") if ch.isdigit())


def recoverable_users(email):
    """Active accounts on this address (any case). An empty address matches nobody.

    Active means the Django user and the Hesba profile are both on; the support account never gets a link.
    """

    email = (email or "").strip()
    if not email:
        return []
    users = (
        get_user_model()._default_manager.filter(email__iexact=email, is_active=True)
        .exclude(email="")
        .exclude(hesba_profile__active=False)
        .exclude(hesba_profile__is_support_user=True)
        .order_by("username")
    )
    return [user for user in users if user.has_usable_password()]


def _hit(key):
    """Count one more event under ``key`` for an hour and return the count (the cache is per client on the customer server)."""

    if cache.add(key, 1, RECOVER_WINDOW_SECONDS):
        return 1
    try:
        return cache.incr(key)
    except ValueError:  # expired between the two calls
        cache.add(key, 1, RECOVER_WINDOW_SECONDS)
        return 1


def throttled(request, email):
    """Count this request against the address and the email; True once either passed the limit.

    Both counters always move, known address or not, so the limit itself tells an attacker nothing.
    """

    ip_count = _hit(f"account-recover:ip:{client_ip(request)}")
    email_count = _hit("account-recover:email:" + hashlib.sha256(email.lower().encode()).hexdigest())
    return ip_count > RECOVER_LIMIT or email_count > RECOVER_LIMIT


def reset_url(request, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    return request.build_absolute_uri(reverse("account_reset_confirm", args=[uid, default_token_generator.make_token(user)]))


def _audit(actor, user, action):
    # No email address and no token in the log: only who it is about.
    AuditLog.objects.create(event_type=AuditEventType.PERMISSION_CHANGE, actor=actor, module="accounts", action=action,
                            object_type="User", object_id=str(user.pk))


def send_recovery_email(request, email):
    """One message to ``email`` listing every active username on it, each with its own reset link. Returns how many users."""

    users = recoverable_users(email)
    if not users:
        return 0
    accounts = [{"username": user.get_username(), "url": reset_url(request, user)} for user in users]
    body = render_to_string("registration/recovery_email.txt", {"accounts": accounts, "hours": link_hours()})
    try:
        send_mail(EMAIL_SUBJECT, body, None, [email], fail_silently=False)
    except Exception as exc:  # the page must look the same whatever the mail server did
        logger.error("account recovery email failed (%s)", type(exc).__name__)
        return 0
    for user in users:
        _audit(None, user, "password_reset_requested")
    return len(users)


class RecoverForm(forms.Form):
    email = forms.EmailField(max_length=254)

    def __init__(self, *args, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        words = WORDS[lang]
        self.fields["email"].label = words["email"]
        self.fields["email"].error_messages["invalid"] = words["email_invalid"]
        self.fields["email"].error_messages["required"] = words["email_invalid"]
        self.fields["email"].widget.attrs.update({"autocomplete": "email", "inputmode": "email", "dir": "ltr", "placeholder": words["email_ph"]})


def _page(request, template, lang, status=200, **extra):
    words = WORDS[lang]
    context = {"lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": words, "hours_note": words["sent_hours"].format(hours=link_hours()), **extra}
    return render(request, template, context, status=status)


@login_not_required
@never_cache
@csrf_protect
def recover(request):
    _demo_off()
    lang = _lang(request)
    if not email_ready():
        number = support_contact()
        return _page(request, "registration/recover.html", lang, state="unavailable", contact=number)
    if request.method == "POST":
        form = RecoverForm(request.POST, lang=lang)
        if form.is_valid():
            email = form.cleaned_data["email"].strip()
            if not throttled(request, email):
                send_recovery_email(request, email)
            # The same page whether the address is known, unknown or throttled.
            return _page(request, "registration/recover.html", lang, state="sent")
    else:
        form = RecoverForm(lang=lang)
    return _page(request, "registration/recover.html", lang, state="form", form=form)


class ResetConfirmView(PasswordResetConfirmView):
    """Django's confirm view (token moved from the URL into the session so it cannot leak by Referer) in Hesba's look."""

    template_name = "registration/reset_confirm.html"
    form_class = SetPasswordForm
    success_url = reverse_lazy("login")
    post_reset_login = False  # never sign in automatically

    def dispatch(self, request, *args, **kwargs):
        _demo_off()
        response = super().dispatch(request, *args, **kwargs)
        # Django swaps the token for "set-password" with a redirect that drops the query string; keep the language.
        if response.status_code == 302 and request.GET.get("lang") == "en" and "lang=" not in response["Location"]:
            response["Location"] += "?lang=en"
        return response

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        if user is None or user not in recoverable_users(user.email):
            return None  # deactivated since the email went out (or no longer has an email): the link is dead
        return user

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        words = WORDS[_lang(self.request)]
        for name in ("new_password1", "new_password2"):
            form.fields[name].label = words[name]
            form.fields[name].help_text = ""
        return form

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        lang = _lang(self.request)
        context.update({"lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": WORDS[lang]})
        return context

    def form_valid(self, form):
        lang = _lang(self.request)
        super().form_valid(form)  # saves the password, drops the token from the session
        user = form.user
        # The admin's temporary-password flow sets this flag; a password the user just chose is not temporary.
        UserProfile.objects.filter(user=user).update(must_change_password=False)
        _audit(user, user, "password_reset_completed")
        messages.success(self.request, WORDS[lang]["done"])
        return redirect(f"{reverse('login')}?lang={lang}")
