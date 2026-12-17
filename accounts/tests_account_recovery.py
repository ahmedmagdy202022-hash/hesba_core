"""ACCOUNT-RECOVERY: forgotten password / username, by email when it is set up, plain guidance when it is not."""

import re

from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from audit.models import AuditLog
from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode

from .models import UserProfile


SMTP = "django.core.mail.backends.smtp.EmailBackend"
NEW = "Fresh-Pass-2026-xq"
HOST = "shop.client.example"


def person(username, email="", role=RoleCode.CASHIER, **profile):
    user = make_user(username=username, email=email)
    make_user_profile(user=user, role=make_seeded_role(role), **profile)
    return user


def reset_link(user, host=HOST):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    return reverse("account_reset_confirm", args=[uid, default_token_generator.make_token(user)])


class RecoveryBase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)


@override_settings(DEMO_MODE=False)
class LoginLinkTests(RecoveryBase):
    def test_login_page_links_to_recovery_in_both_languages(self):
        body = self.client.get(reverse("login")).content.decode()
        self.assertIn('data-forgot-link data-i18n="forgot"', body)
        self.assertIn(reverse("account_recover"), body)
        # The words live in the page's own ar/en dictionary, like every other string on that page.
        self.assertIn("نسيت اسم المستخدم أو كلمة السر؟", body)
        self.assertIn("Forgot username or password?", body)
        self.assertIn("forgot:", body)

    @override_settings(DEMO_MODE=True, DEMO_PASSWORD="Demo-pass-1")
    def test_link_is_hidden_on_a_showcase(self):
        body = self.client.get(reverse("login")).content.decode()
        self.assertNotIn('<a class="login-link"', body)
        self.assertNotIn('data-forgot-link data-i18n', body)
        self.assertNotIn(reverse("account_recover"), body)


@override_settings(DEMO_MODE=True, DEMO_PASSWORD="Demo-pass-1")
class DemoModeTests(RecoveryBase):
    def test_every_recovery_route_is_a_404_on_a_showcase(self):
        user = person("demo_cashier", "demo@example.com")
        link = reset_link(user)
        for method, path in (("get", reverse("account_recover")), ("post", reverse("account_recover")), ("get", link), ("post", link)):
            with self.subTest(method=method, path=path):
                self.assertEqual(getattr(self.client, method)(path, {"email": "demo@example.com"}).status_code, 404)
        self.assertEqual(mail.outbox, [])


@override_settings(EMAIL_HOST="smtp.example.com", DEMO_MODE=False, PUBLIC_BASE_URL="")
class RecoveryEmailTests(RecoveryBase):
    def post(self, email, lang="", **extra):
        return self.client.post(reverse("account_recover") + (f"?lang={lang}" if lang else ""), {"email": email}, **extra)

    def test_form_is_shown_when_email_is_configured(self):
        response = self.client.get(reverse("account_recover"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="email"')
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertContains(response, 'data-state="form"')

    def test_known_email_gets_one_message_with_every_username_and_a_working_link(self):
        first = person("owner_one", "Shared@Example.com")
        second = person("cashier_two", "shared@example.com")
        person("somebody_else", "other@example.com")
        response = self.post("shared@EXAMPLE.com")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-recover-sent")
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["shared@EXAMPLE.com"])
        self.assertIn("owner_one", message.body)
        self.assertIn("cashier_two", message.body)
        self.assertNotIn("somebody_else", message.body)
        # Arabic first, then English.
        self.assertLess(message.body.index("استعادة الحساب"), message.body.index("account recovery"))
        self.assertLess(message.body.index("account recovery"), message.body.index("owner_one"))
        links = re.findall(r"http://testserver/account/reset/\S+", message.body)
        self.assertEqual(len(links), 2)
        for user in (first, second):
            self.assertTrue(any(link.endswith(reset_link(user)) for link in links))
        # The link is real: it leads to the new-password form.
        redirected = self.client.get(links[0].replace("http://testserver", ""))
        self.assertEqual(redirected.status_code, 302)
        form = self.client.get(redirected["Location"])
        self.assertContains(form, 'name="new_password1"')

    @override_settings(ALLOWED_HOSTS=[HOST, "testserver"], PUBLIC_BASE_URL="https://wrong-client.example.com")
    def test_link_uses_the_request_host_never_public_base_url(self):
        person("host_user", "host@example.com")
        self.post("host@example.com", HTTP_HOST=HOST)
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn(f"http://{HOST}/account/reset/", body)
        self.assertNotIn("wrong-client.example.com", body)
        self.assertNotIn("testserver", body)

    def test_unknown_email_looks_exactly_the_same_and_sends_nothing(self):
        person("known", "known@example.com")
        known = self.post("known@example.com")
        cache.clear()
        unknown = self.post("nobody@example.com")
        self.assertEqual(len(mail.outbox), 1)  # only the known one
        self.assertEqual((known.status_code, unknown.status_code), (200, 200))
        strip = lambda response: re.sub(r"csrfmiddlewaretoken\" value=\"[^\"]+\"", "", response.content.decode())
        self.assertEqual(strip(known), strip(unknown))

    def test_inactive_and_empty_email_users_get_nothing(self):
        user = person("gone", "gone@example.com")
        user.is_active = False
        user.save()
        person("profile_off", "off@example.com", active=False)
        support = person("support_acct", "support@example.com", is_support_user=True)
        person("blank_one", "")
        person("blank_two", "")
        for email in ("gone@example.com", "off@example.com", "support@example.com"):
            self.post(email)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(support.email, "support@example.com")
        # An empty email is rejected by the form and can never match the users with no email.
        response = self.post("")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-recover-invalid")
        self.assertEqual(mail.outbox, [])

    def test_a_user_with_no_hesba_profile_still_gets_a_link(self):
        make_user(username="owner_no_profile", email="plain@example.com")
        self.post("plain@example.com")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("owner_no_profile", mail.outbox[0].body)

    def test_throttle_after_the_limit_sends_nothing_and_shows_the_same_page(self):
        person("busy", "busy@example.com")
        pages = [self.post("busy@example.com") for _ in range(7)]
        self.assertEqual(len(mail.outbox), 5)
        self.assertEqual({page.status_code for page in pages}, {200})
        self.assertTrue(all(b"data-recover-sent" in page.content for page in pages))

    def test_throttle_also_counts_by_address_across_different_emails(self):
        for n in range(8):
            person(f"user{n}", f"user{n}@example.com")
            self.post(f"user{n}@example.com")
        self.assertEqual(len(mail.outbox), 5)

    def test_a_mail_server_failure_does_not_leak_or_crash(self):
        person("smtp_down", "down@example.com")
        with self.settings(EMAIL_BACKEND="hesba_testing.no_such_backend.Backend"):
            response = self.post("down@example.com")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-recover-sent")

    def test_english_page_and_english_part_of_the_email(self):
        person("english_user", "en@example.com")
        response = self.post("en@example.com", lang="en")
        self.assertContains(response, "Check your email")
        self.assertContains(response, 'dir="ltr"')
        self.assertIn("New password link", mail.outbox[0].body)

    def test_requests_are_audited_without_the_email_or_the_token(self):
        user = person("audited", "audit@example.com")
        self.post("audit@example.com")
        self.post("nobody@example.com")
        rows = AuditLog.objects.filter(action="password_reset_requested")
        self.assertEqual(rows.count(), 1)  # nothing is written for an unknown address
        row = rows.get()
        self.assertEqual(row.object_id, str(user.pk))
        blob = f"{row.before_data}{row.after_data}{row.reason}"
        self.assertNotIn("audit@example.com", blob)
        self.assertNotIn("audit@example.com", row.object_id)

    def test_csrf_is_enforced(self):
        from django.test import Client

        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(strict.post(reverse("account_recover"), {"email": "a@example.com"}).status_code, 403)

    def test_get_with_no_post_sends_nothing(self):
        person("quiet", "quiet@example.com")
        self.client.get(reverse("account_recover") + "?email=quiet@example.com")
        self.assertEqual(mail.outbox, [])


@override_settings(DEMO_MODE=False)
class EmailNotConfiguredTests(RecoveryBase):
    @override_settings(EMAIL_BACKEND=SMTP, EMAIL_HOST="", SUPPORT_CONTACT_WHATSAPP="")
    def test_guidance_page_without_form_or_contact_link(self):
        response = self.client.get(reverse("account_recover"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-recover-unavailable")
        self.assertContains(response, "الإعدادات ← المستخدمون")
        self.assertNotContains(response, 'name="email"')
        self.assertNotContains(response, "<form")
        self.assertNotContains(response, "wa.me")
        self.assertNotContains(response, "data-support-contact")

    @override_settings(EMAIL_BACKEND=SMTP, EMAIL_HOST="", SUPPORT_CONTACT_WHATSAPP="+20 100 123 4567")
    def test_whatsapp_link_appears_only_when_the_setting_is_set(self):
        response = self.client.get(reverse("account_recover") + "?lang=en")
        self.assertContains(response, "https://wa.me/201001234567")
        self.assertContains(response, "tel:+201001234567")
        self.assertContains(response, "Settings &gt; Users")

    @override_settings(EMAIL_BACKEND=SMTP, EMAIL_HOST="")
    def test_posting_sends_nothing(self):
        person("nomail", "nomail@example.com")
        response = self.client.post(reverse("account_recover"), {"email": "nomail@example.com"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-recover-unavailable")
        self.assertEqual(mail.outbox, [])


@override_settings(DEMO_MODE=False)
class ResetTests(RecoveryBase):
    def setUp(self):
        super().setUp()
        self.user = person("resetter", "reset@example.com", must_change_password=True)

    def open(self, link):
        """Django moves the token out of the URL: the first GET redirects to the .../set-password/ form."""

        response = self.client.get(link)
        self.assertEqual(response.status_code, 302)
        return response["Location"]

    def test_valid_token_sets_the_password_clears_the_flag_and_does_not_sign_in(self):
        form_url = self.open(reset_link(self.user))
        self.assertEqual(self.client.get(form_url).status_code, 200)
        response = self.client.post(form_url, {"new_password1": NEW, "new_password2": NEW})
        self.assertRedirects(response, reverse("login") + "?lang=ar", fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW))
        self.assertFalse(UserProfile.objects.get(user=self.user).must_change_password)
        self.assertNotIn("_auth_user_id", self.client.session)  # not signed in automatically
        login = self.client.get(response["Location"])
        self.assertContains(login, "data-login-notice")
        self.assertTrue(self.client.login(username="resetter", password=NEW))
        done = AuditLog.objects.get(action="password_reset_completed")
        self.assertEqual((done.actor, done.object_id), (self.user, str(self.user.pk)))
        self.assertNotIn(NEW, f"{done.before_data}{done.after_data}")

    def test_the_link_cannot_be_used_twice(self):
        link = reset_link(self.user)
        form_url = self.open(link)
        self.client.post(form_url, {"new_password1": NEW, "new_password2": NEW})
        fresh = self.client.get(link)
        self.assertContains(fresh, "data-reset-expired")
        self.client.post(link, {"new_password1": "Another-Pass-2026-zz", "new_password2": "Another-Pass-2026-zz"})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW))

    def test_a_bad_token_shows_the_expired_page_not_a_server_error(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        for path in (reverse("account_reset_confirm", args=[uid, "bad-token"]), reverse("account_reset_confirm", args=["zzzz", "bad-token"]),
                     reverse("account_reset_confirm", args=["MjM0NTY3ODkw", "x"])):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "data-reset-expired")
                self.assertContains(response, reverse("account_recover"))
                self.assertNotContains(response, "new_password1")

    def test_the_password_validators_are_enforced(self):
        form_url = self.open(reset_link(self.user))
        weak = {"short": "abc1", "digits": "98765432101", "common": "password", "mismatch": None}
        for name, password in weak.items():
            with self.subTest(case=name):
                data = {"new_password1": password, "new_password2": password} if password else {"new_password1": NEW, "new_password2": NEW + "x"}
                response = self.client.post(form_url, data)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "data-reset-error")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("service-tests-only"))
        self.assertTrue(UserProfile.objects.get(user=self.user).must_change_password)

    def test_a_user_deactivated_after_the_email_cannot_use_the_link(self):
        link = reset_link(self.user)
        self.user.is_active = False
        self.user.save()
        response = self.client.get(link)
        self.assertContains(response, "data-reset-expired")
        self.user.is_active = True
        self.user.save()
        UserProfile.objects.filter(user=self.user).update(active=False)
        self.assertContains(self.client.get(link), "data-reset-expired")

    def test_the_admin_temporary_password_flow_is_untouched(self):
        from .user_services import reset_user_password

        owner = person("flow_owner", "", role=RoleCode.OWNER)
        reset_user_password(self.user, password="Temp-Pass-2026-ab", actor=owner)
        self.assertTrue(UserProfile.objects.get(user=self.user).must_change_password)

    def test_english_reset_page_and_login_redirect_keep_the_language(self):
        link = reset_link(self.user)
        redirect = self.client.get(link + "?lang=en")
        self.assertEqual(redirect.status_code, 302)
        self.assertTrue(redirect["Location"].endswith("?lang=en"))
        page = self.client.get(redirect["Location"])
        self.assertContains(page, "Choose a new password")
        done = self.client.post(redirect["Location"], {"new_password1": NEW, "new_password2": NEW})
        self.assertEqual(done["Location"], reverse("login") + "?lang=en")


@override_settings(DEMO_MODE=False)
class OwnEmailTests(RecoveryBase):
    def setUp(self):
        super().setUp()
        self.owner = make_user(username="the_owner", email="")
        self.owner.is_superuser = True  # user management never edits this account (ADMIN-001)
        self.owner.save()
        make_user_profile(user=self.owner, role=make_seeded_role(RoleCode.OWNER))
        self.client.force_login(self.owner)

    def test_the_profile_page_shows_the_email_form(self):
        response = self.client.get(reverse("accounts:profile"))
        self.assertContains(response, "data-own-email")
        self.assertContains(response, 'name="email"')

    def test_owner_sets_own_email_with_the_current_password(self):
        response = self.client.post(reverse("accounts:own_email"), {"email": "Owner@Example.COM ", "current_password": "service-tests-only"})
        self.assertRedirects(response, "/profile/?lang=ar", fetch_redirect_response=False)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.email, "owner@example.com")
        self.assertTrue(AuditLog.objects.filter(action="update_own_email", actor=self.owner).exists())

    def test_wrong_password_or_bad_address_changes_nothing(self):
        for data in ({"email": "x@example.com", "current_password": "nope"}, {"email": "not-an-email", "current_password": "service-tests-only"}):
            with self.subTest(data=data):
                response = self.client.post(reverse("accounts:own_email"), data)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "op-field-error")
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.email, "")

    @override_settings(EMAIL_HOST="smtp.example.com")
    def test_the_owner_can_then_recover_by_email(self):
        self.client.post(reverse("accounts:own_email"), {"email": "owner@example.com", "current_password": "service-tests-only"})
        self.client.logout()
        self.client.post(reverse("account_recover"), {"email": "owner@example.com"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("the_owner", mail.outbox[0].body)

    def test_get_is_not_a_way_to_change_it(self):
        response = self.client.get(reverse("accounts:own_email") + "?email=evil@example.com")
        self.assertEqual(response.status_code, 302)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.email, "")

    def test_user_management_form_already_has_an_email_field(self):
        from .user_views import UserForm

        self.assertIn("email", UserForm().fields)
