from django import forms
from django.contrib import messages
from django.shortcuts import redirect, render

from audit.models import AuditEventType, AuditLog

from .two_factor import device_for


STRINGS = {
    "ar": {"page_title": "الملف الشخصي", "dashboard": "لوحة القيادة", "language": "English", "profile": "ملفي الشخصي", "role": "الدور", "permissions": "صلاحياتي", "none": "مفيش صلاحيات تشغيل مربوطة بالمستخدم ده."},
    "en": {"page_title": "Profile", "dashboard": "Dashboard", "language": "العربية", "profile": "My profile", "role": "Role", "permissions": "My permissions", "none": "No operational permissions are linked to this user."},
}


EMAIL_WORDS = {
    "ar": {"email": "الإيميل (لاستعادة الحساب والإيميل اليومي)", "password": "كلمة السر الحالية (للتأكيد)", "wrong_password": "كلمة السر الحالية غلط.",
           "invalid": "اكتب إيميل صحيح.", "saved": "تم حفظ الإيميل.", "save": "حفظ الإيميل",
           "help": "لو نسيت اسم المستخدم أو كلمة السر، هنبعت الرابط على الإيميل ده."},
    "en": {"email": "Email (for account recovery and the daily email)", "password": "Current password (to confirm)", "wrong_password": "The current password is wrong.",
           "invalid": "Enter a valid email address.", "saved": "Email saved.", "save": "Save email",
           "help": "If you forget your username or password, the link is sent to this address."},
}


class OwnEmailForm(forms.Form):
    """A user sets or clears their own email. The current password is asked because this address receives the recovery link."""

    email = forms.EmailField(required=False, max_length=254)
    current_password = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def __init__(self, *args, user, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        words = EMAIL_WORDS[lang]
        self.fields["email"].label = words["email"]
        self.fields["email"].help_text = words["help"]
        self.fields["email"].error_messages["invalid"] = words["invalid"]
        self.fields["email"].widget.attrs.update({"autocomplete": "email", "inputmode": "email", "dir": "ltr"})
        self.fields["current_password"].label = words["password"]
        self._wrong_password = words["wrong_password"]

    def clean_email(self):
        return (self.cleaned_data.get("email") or "").strip().lower()

    def clean_current_password(self):
        password = self.cleaned_data.get("current_password") or ""
        if not self.user.check_password(password):
            raise forms.ValidationError(self._wrong_password)
        return password


def own_email(request):
    """POST only: the signed-in user's own email (any user, including the owner, whom user management never edits)."""

    lang = "en" if request.GET.get("lang") == "en" or request.POST.get("lang") == "en" else "ar"
    if request.method != "POST":
        return redirect(f"/profile/?lang={lang}")
    form = OwnEmailForm(request.POST, user=request.user, lang=lang)
    if form.is_valid():
        user = request.user
        before = user.email
        user.email = form.cleaned_data["email"]
        user.save(update_fields=["email"])
        if before != user.email:
            AuditLog.objects.create(event_type=AuditEventType.PERMISSION_CHANGE, actor=user, module="accounts", action="update_own_email",
                                    object_type="User", object_id=str(user.pk), before_data={"email": before}, after_data={"email": user.email})
        messages.success(request, EMAIL_WORDS[lang]["saved"])
        return redirect(f"/profile/?lang={lang}")
    return _render_profile(request, lang, email_form=form)


def profile(request):
    lang = "en" if request.GET.get("lang") == "en" else "ar"
    return _render_profile(request, lang)


def _render_profile(request, lang, email_form=None):
    if email_form is None:
        email_form = OwnEmailForm(user=request.user, lang=lang, initial={"email": request.user.email})
    user_profile = getattr(request.user, "hesba_profile", None)
    role = user_profile.role if user_profile and user_profile.active else None
    permissions = []
    if role and role.active:
        permissions = role.rolepermission_set.filter(
            allow=True, permission__active=True
        ).select_related("permission").order_by("permission__module", "permission__code")
        # TRACK-START S07: what this business uses, like the roles screen (UI-TRACK F25).
        from settings_core.operational_views import _section_fits

        fits = {}
        for row in permissions:
            if row.permission.module not in fits:
                fits[row.permission.module] = _section_fits(row.permission.module)
        permissions = [row for row in permissions if fits[row.permission.module]]
    return render(
        request,
        "accounts/profile.html",
        {
            "lang": lang,
            "dir": "ltr" if lang == "en" else "rtl",
            "words": STRINGS[lang],
            "page_title": STRINGS[lang]["page_title"],
            "user_profile": user_profile,
            "role": role,
            "role_permissions": permissions,
            "two_factor_on": device_for(request.user) is not None,
            "email_form": email_form,
            "email_words": EMAIL_WORDS[lang],
        },
    )

