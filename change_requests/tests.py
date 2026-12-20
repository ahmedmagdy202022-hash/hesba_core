"""HG-156: «طلب تعديل» — the button follows the permission, a request keeps its screen, an answer shows once, the routine's API needs its token."""

import json
import os
from unittest import mock

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import Role, RoleCode
from permissions.role_services import create_role
from reports.tests_dashboard import prepared_client

from . import services
from .models import ChangeRequest, RequestStatus

BUTTON = "data-chreq-open"
ANSWER = "data-chreq-answer"
TOKEN = "t" * 40
MODULES = "customers,suppliers,items_services,sales_operations,purchases,inventory,cashboxes,expenses,reports"


def person(role, username):
    user = make_user(username=username)
    make_user_profile(user=user, role=make_seeded_role(role))
    return user


class Setup(TestCase):
    def setUp(self):
        prepared_client("commercial", "retail", modules=MODULES)
        self.owner = person(RoleCode.OWNER, "cr_owner")
        self.manager = person(RoleCode.MANAGER, "cr_manager")
        role = create_role(name_ar="يطلب تعديل", codes=[services.PERMISSION, "cashboxes.view_expenses"], actor=self.owner)
        self.asker = make_user(username="cr_asker")
        make_user_profile(user=self.asker, role=role)

    def page(self, user, url="/expenses/?lang=ar"):
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return response.content.decode()


class PermissionTests(Setup):
    def test_the_owner_has_it_and_the_seeded_roles_do_not(self):
        self.assertTrue(services.can_send(self.owner))
        for code in (RoleCode.MANAGER, RoleCode.CASHIER, RoleCode.ACCOUNTANT, RoleCode.STOCK_KEEPER):
            self.assertFalse(services.can_send(person(code, f"cr_other_{code.value}")), code)

    def test_the_button_follows_the_permission_on_every_kind_of_screen(self):
        screens = ["/expenses/?lang=ar", "/sales/?lang=ar", "/master-data/?lang=ar", "/settings/?lang=ar"]  # operations, sales, master data, settings
        for url in screens:
            self.assertIn(BUTTON, self.page(self.owner, url), url)
            self.assertIn(BUTTON, self.page(self.asker, url) if url.startswith("/expenses") else self.page(self.owner, url))
            self.assertNotIn(BUTTON, self.page(self.manager, url), url)

    def test_a_manager_cannot_send_and_nothing_is_stored(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.post(reverse("change_requests:send"), {"message": "حاجة"}).status_code, 403)
        self.assertFalse(ChangeRequest.objects.exists())

    def test_it_is_hidden_in_the_demo_where_the_feedback_button_lives(self):
        with override_settings(DEMO_MODE=True):
            self.assertNotIn(BUTTON, self.page(self.owner))


class SendTests(Setup):
    def send(self, user, **data):
        self.client.force_login(user)
        return self.client.post(reverse("change_requests:send"), {"lang": "ar", **data})

    def test_a_request_keeps_its_screen_and_its_writer(self):
        response = self.send(self.asker, message="  عايز عمود الخصم يظهر  ", path="/sales/?lang=ar", title="فواتير البيع")
        self.assertEqual(response.status_code, 200)
        row = ChangeRequest.objects.get()
        self.assertEqual((row.user, row.message, row.path, row.screen_title, row.status), (self.asker, "عايز عمود الخصم يظهر", "/sales/?lang=ar", "فواتير البيع", RequestStatus.NEW))

    def test_an_empty_or_huge_request_is_refused_and_a_path_must_be_ours(self):
        self.assertEqual(self.send(self.asker, message="   ").status_code, 400)
        self.assertEqual(self.send(self.asker, message="س" * 2001).status_code, 400)
        self.send(self.asker, message="تمام", path="https://elsewhere.example/x")
        self.assertEqual(ChangeRequest.objects.get().path, "")

    def test_it_must_be_a_post(self):
        self.client.force_login(self.asker)
        self.assertEqual(self.client.get(reverse("change_requests:send")).status_code, 405)


class AnswerTests(Setup):
    def asked(self):
        return services.send(self.asker, "عايز تقرير", "/expenses/", "المصروفات")

    def test_the_answer_shows_once_to_the_one_who_asked(self):
        row = self.asked()
        self.assertNotIn(ANSWER, self.page(self.asker))  # nothing yet
        services.answer(row.pk, status="approved", reply="هيتعمل الأسبوع الجاي", source="test")
        page = self.page(self.asker)
        self.assertIn(ANSWER, page)
        self.assertIn("هيتعمل الأسبوع الجاي", page)
        self.assertNotIn(ANSWER, self.page(self.owner))  # not someone else's
        self.client.force_login(self.asker)
        self.assertEqual(self.client.post(reverse("change_requests:seen", args=[row.pk])).status_code, 200)
        self.assertNotIn(ANSWER, self.page(self.asker))
        self.assertIsNotNone(ChangeRequest.objects.get().reply_seen_at)

    def test_someone_else_cannot_mark_it_seen(self):
        row = self.asked()
        services.answer(row.pk, status="done", source="test")
        self.client.force_login(self.owner)
        self.client.post(reverse("change_requests:seen", args=[row.pk]))
        self.assertIsNone(ChangeRequest.objects.get().reply_seen_at)

    def test_a_status_that_is_not_an_answer_does_not_pop_up_but_a_reply_does(self):
        row = self.asked()
        services.answer(row.pk, status="review", source="test")
        self.assertIsNone(ChangeRequest.objects.get().replied_at)
        services.answer(row.pk, reply="بنراجعه", source="test")
        self.assertIsNotNone(ChangeRequest.objects.get().replied_at)

    def test_a_new_reply_shows_again_but_the_same_text_does_not(self):
        row = self.asked()
        services.answer(row.pk, status="approved", reply="أول رد", source="test")
        services.mark_seen(self.asker, row.pk)
        services.answer(row.pk, reply="أول رد", source="test")
        self.assertIsNone(services.to_show(self.asker))
        services.answer(row.pk, reply="رد تاني", source="test")
        self.assertEqual(services.to_show(self.asker).pk, row.pk)


class NotificationTests(Setup):
    """The reply popup shows once; the reply then lives in the user's notifications (bell + «طلباتي وردودها»)."""

    def answered(self, reply="هيتعمل"):
        row = services.send(self.asker, "عايز تقرير", "/expenses/", "المصروفات")
        services.answer(row.pk, status="approved", reply=reply, source="test")
        return row

    def test_after_the_popup_the_reply_stays_unread_in_notifications(self):
        row = self.answered()
        services.mark_seen(self.asker, row.pk)  # the popup was shown
        self.assertIsNone(services.to_show(self.asker))
        self.assertEqual(services.unread_count(self.asker), 1)
        self.assertEqual([r.pk for r in services.notifications(self.asker)], [row.pk])

    def test_opening_the_list_shows_the_reply_marks_it_read_and_it_stays(self):
        row = self.answered("رد محفوظ")
        page = self.page(self.asker, "/requests/mine/?lang=ar")
        self.assertIn("رد محفوظ", page)
        self.assertIn(f'data-chreq-row="{row.pk}"', page)
        self.assertEqual(services.unread_count(self.asker), 0)
        again = self.page(self.asker, "/requests/mine/?lang=ar")
        self.assertIn("رد محفوظ", again)  # still there after it was read

    def test_a_new_answer_is_unread_again(self):
        row = self.answered("أول")
        services.mark_all_read(self.asker)
        services.answer(row.pk, reply="تاني", source="test")
        self.assertEqual(services.unread_count(self.asker), 1)

    def test_you_only_see_your_own_replies(self):
        self.answered("سري بتاع السائل")
        self.assertNotIn("سري بتاع السائل", self.page(self.owner, "/requests/mine/?lang=ar"))
        self.assertEqual(services.unread_count(self.owner), 0)

    def test_the_dashboard_bell_counts_unread_replies_and_clears_after_reading(self):
        self.answered()
        from reports.dashboard_views import _change_request_alerts

        strings = {"severity_soon": "قريبًا"}
        alerts = _change_request_alerts(self.asker, "ar", strings)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["path"], "/requests/mine/")
        services.mark_all_read(self.asker)
        self.assertEqual(_change_request_alerts(self.asker, "ar", strings), [])
        self.assertEqual(_change_request_alerts(self.owner, "ar", strings), [])

    def test_the_list_pages_and_reads_only_what_it_shows(self):
        rows = [self.answered(f"رد رقم {i}") for i in range(12)]
        first = self.page(self.asker, "/requests/mine/?lang=ar&per=10")
        self.assertIn(f'data-chreq-row="{rows[11].pk}"', first)  # the newest answers first
        self.assertNotIn(f'data-chreq-row="{rows[0].pk}"', first)  # the oldest is on page 2
        self.assertEqual(services.unread_count(self.asker), 2)  # the two older ones are not shown, so not read
        second = self.page(self.asker, "/requests/mine/?lang=ar&per=10&page=2")
        self.assertEqual(services.unread_count(self.asker), 0)
        self.assertEqual(len(rows), 12)
        self.assertIn(f'data-chreq-row="{rows[0].pk}"', second)

    def test_a_custody_user_can_still_send_and_read_replies(self):
        from expenses import custody
        from hesba_testing.factories import make_cashbox

        box = make_cashbox(cashbox_code="CB-CR", name_ar="عهدة")
        custody.give(self.asker, box, self.owner)
        self.client.force_login(self.asker)
        self.assertEqual(self.client.post(reverse("change_requests:send"), {"message": "من صاحب عهدة", "path": "/expenses/"}).status_code, 200)
        self.assertEqual(self.client.get("/requests/mine/?lang=ar").status_code, 200)

    def test_the_popup_and_the_dialog_link_to_the_list(self):
        self.answered()
        self.assertIn('/requests/mine/', self.page(self.asker))


class ApiTests(Setup):
    def setUp(self):
        super().setUp()
        self.row = services.send(self.asker, "عايز تعديل", "/sales/", "فواتير")
        self.api = Client(enforce_csrf_checks=True)  # the routine has no cookie: the API must not ask for a CSRF token
        self.url = reverse("change_requests_api")

    def call(self, method, url, token=TOKEN, body=None):
        extra = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token is not None else {}
        if body is None:
            return getattr(self.api, method)(url, **extra)
        return getattr(self.api, method)(url, data=json.dumps(body), content_type="application/json", **extra)

    def test_without_a_token_set_the_endpoint_does_not_exist(self):
        self.assertEqual(self.call("get", self.url).status_code, 404)

    @override_settings(CHANGE_REQUESTS_TOKEN=TOKEN)
    def test_a_missing_or_wrong_token_is_a_404_and_the_right_one_works(self):
        self.assertEqual(self.call("get", self.url, token=None).status_code, 404)
        self.assertEqual(self.call("get", self.url, token="x" * 40).status_code, 404)
        self.assertEqual(self.call("post", reverse("change_requests_api_one", args=[self.row.pk]), token="x" * 40, body={"status": "done"}).status_code, 404)
        self.assertEqual(ChangeRequest.objects.get().status, RequestStatus.NEW)
        response = self.call("get", self.url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([r["id"] for r in data["requests"]], [self.row.pk])
        self.assertEqual(data["requests"][0]["screen"], "/sales/")
        self.assertEqual(data["requests"][0]["user"], "cr_asker")

    @override_settings(CHANGE_REQUESTS_TOKEN=TOKEN)
    def test_the_list_filters_by_status(self):
        services.answer(self.row.pk, status="approved", source="test")
        self.assertEqual(self.call("get", self.url).json()["requests"], [])
        self.assertEqual(len(self.call("get", self.url + "?status=approved").json()["requests"]), 1)
        self.assertEqual(len(self.call("get", self.url + "?status=all").json()["requests"]), 1)
        self.assertEqual(self.call("get", self.url + "?status=bogus").status_code, 400)

    @override_settings(CHANGE_REQUESTS_TOKEN=TOKEN)
    def test_the_routine_answers_and_the_user_sees_it_once(self):
        one = reverse("change_requests_api_one", args=[self.row.pk])
        response = self.call("post", one, body={"status": "rejected", "reply": "مش هينفع لأن كذا"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "rejected")
        self.assertIn(ANSWER, self.page(self.asker))
        entry = AuditLog.objects.get(module="change_requests")
        self.assertEqual((entry.object_id, entry.after_data["status"]), (str(self.row.pk), "rejected"))
        self.assertNotIn("مش هينفع", json.dumps(entry.after_data, ensure_ascii=False))  # the reply text is not copied into the log

    @override_settings(CHANGE_REQUESTS_TOKEN=TOKEN)
    def test_bad_input_is_refused_and_changes_nothing(self):
        one = reverse("change_requests_api_one", args=[self.row.pk])
        self.assertEqual(self.call("post", one, body={"status": "bogus"}).status_code, 400)
        self.assertEqual(self.call("post", one, body={}).status_code, 400)
        self.assertEqual(self.call("post", one + "", body=[1]).status_code, 400)
        self.assertEqual(self.call("post", reverse("change_requests_api_one", args=[99999]), body={"status": "done"}).status_code, 404)
        self.assertEqual(self.call("delete", one).status_code, 405)
        self.assertEqual(ChangeRequest.objects.get().status, RequestStatus.NEW)

    def test_on_the_customer_server_each_client_has_its_own_token_variable(self):
        with mock.patch("config.client_tenancy.current_tenant", return_value="acme"), mock.patch.dict(os.environ, {"TENANT_ACME_CHANGE_REQUESTS_TOKEN": TOKEN}):
            self.assertEqual(self.call("get", self.url).status_code, 200)
        with mock.patch("config.client_tenancy.current_tenant", return_value="other"), mock.patch.dict(os.environ, {"TENANT_ACME_CHANGE_REQUESTS_TOKEN": TOKEN}):
            self.assertEqual(self.call("get", self.url).status_code, 404)  # another client's token opens nothing here


class SeedTests(TestCase):
    def test_only_the_owner_role_is_granted_it_by_the_migration(self):
        holders = set(Role.objects.filter(rolepermission__permission__code=services.PERMISSION, rolepermission__allow=True).values_list("code", flat=True))
        self.assertEqual(holders, {"owner"})
