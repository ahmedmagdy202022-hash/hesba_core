"""HG-160: «اتنفّذ» said by the program itself: only for a proven version, an exact approval and an untouched request, and only once."""

import time
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from hesba_testing.factories import make_user
from settings_core.module_gate import module_for_path

from . import desk, desk_auto, desk_sign, released, services
from .models import ChangeRequest, DeskStage, DeskWork, RequestStatus
from .tests_desk import R1, R2, RUN, Base, point

REAL = dict(released.FEATURES)
FEATURES = {"lines": {"ar": "المصروف بقى بأكتر من بند.", "en": "An expense has several lines.", "tests": ["t.lines"], "switch": ""},
            "assets": {"ar": "المعدة بتتسجل أصل.", "en": "Equipment becomes an asset.", "tests": ["t.assets"], "switch": "asset_purchases"}}


def made_up_check(keys, purpose, envelope, facts, now):
    """The signature itself is tested in tests_desk and, with real keys, in config/tests_change_desk. Here: who, for what, until when."""

    return envelope and envelope["facts"] == facts and envelope["purpose"] == purpose and envelope["until"] > now and envelope["by"]


def signed(purpose, facts, lasts=600, by="k"):
    return {"purpose": purpose, "facts": facts, "until": int(time.time()) + lasts, "by": by}


@override_settings(CHANGE_DESK_POLICY="tiered", RUNNING_RELEASE=R2)
class AutoBase(Base):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.dict(released.FEATURES, FEATURES, clear=True), mock.patch.object(desk_sign, "check", made_up_check)):
            patch.start()
            self.addCleanup(patch.stop)

    def body(self, row, release=R2, points=None, tests=("t.assets", "t.lines"), slug="alpha", lasts=600, **more):
        row.refresh_from_db()
        points, tests = points or {"1": "lines"}, list(tests)
        text = more.pop("text", None) or released.text_id([points[k] for k in sorted(points)], row.lang)
        facts = {"client": slug, "request": row.pk, "state": desk.state_of(row), "release": release, "text": text, "points": points}
        return {"release": release, "tests": tests, "tested": signed("tested", {"release": release, "tests": tests}), "state": facts["state"], "text": text,
                "points": points, "signature": signed("complete", facts, lasts)} | more

    def order(self, row, **more):
        return desk_auto.order("alpha", row.pk, self.body(row, **more))

    def answers(self, row):
        return AuditLog.objects.filter(module="change_requests", object_type="ChangeRequest", object_id=str(row.pk)).count()

    def untouched(self, row):
        self.assertEqual((self.customer_sees(row), self.answers(row)), (("new", "", False), 0))


@override_settings(CHANGE_DESK_POLICY="tiered", RUNNING_RELEASE=R2)
class AutoTests(AutoBase):
    def test_all_proof_for_the_running_version_answers_in_the_fixed_words_once(self):
        row = self.ask("نص العميل السري")
        body = self.body(row)
        work = desk_auto.order("alpha", row.pk, body)
        self.assertEqual(self.customer_sees(row), ("done", "اللي طلبته اتنفّذ، ومتاح عندك دلوقتي.\nالمصروف بقى بأكتر من بند.", True))
        self.assertEqual(desk.receipt(row, work), {"saved": True, "superseded": False, "seen": False})
        services.mark_seen(self.user, row.pk)
        for _ in range(2):
            self.assertEqual(desk_auto.order("alpha", row.pk, body).pk, work.pk)  # the same event again
            desk_auto.settle("alpha")
        self.assertEqual((self.answers(row), DeskWork.objects.count()), (1, 1))
        self.assertIsNone(services.to_show(self.user))  # and no second popup
        self.assertNotIn("السري", str(list(AuditLog.objects.values("before_data", "after_data", "reason"))) + str(list(DeskWork.objects.values())))

    def test_an_order_waits_for_its_version_and_then_needs_nobody(self):
        row = self.ask()
        with override_settings(RUNNING_RELEASE=R1):
            body = self.body(row)
            for _ in range(2):
                self.assertEqual(desk_auto.order("alpha", row.pk, body).stage, DeskStage.READY)
            desk_auto.settle("alpha")
            self.assertIsNone(desk.take(RUN, R1))  # answered already, only not live yet: nothing to study
            self.untouched(row)
            self.assertEqual(services.waiting(self.user)[0].status, RequestStatus.NEW)  # an approval is not told to the customer
        for nothing in ("", "3" * 40):
            with override_settings(RUNNING_RELEASE=nothing):
                desk_auto.settle("alpha")
                self.untouched(row)
        desk_auto.settle("alpha")
        self.assertEqual(self.customer_sees(row)[0], "done")
        self.assertEqual((DeskWork.objects.count(), self.answers(row)), (1, 1))
        self.assertEqual(list(AuditLog.objects.filter(module="change_desk").order_by("pk").values_list("action", flat=True)), ["desk_ready", "desk_published"])

    def test_nothing_unproven_is_accepted(self):
        row = self.ask()
        good = self.body(row)
        changes = {
            "not_tested": [{"tested": None}, {"tested": signed("tested", {"release": R1, "tests": good["tests"]})}, {"tested": signed("tested", {"release": R2, "tests": ["t.lines"]})},
                           {"tested": signed("tested", {"release": R2, "tests": good["tests"]}, by=None)}],
            "signature_refused": [{"signature": None}, {"signature": signed("publish", good["signature"]["facts"])}, {"signature": self.body(row, slug="beta")["signature"]},
                                  {"signature": self.body(row, lasts=-1)["signature"]}, {"points": {"1": "assets"}}, {"text": "0" * 64}],
            "request_changed": [{"state": "0" * 64}, {"state": None}],
            "bad_order": [{"release": ""}, {"release": "main"}, {"points": {}}, {"points": ["lines"]}, {"tests": []}, {"text": 5}, {"points": {"1": ["lines"]}}],
        }
        for code, bodies in changes.items():
            for change in bodies:
                with self.subTest(code=code, change=str(change)[:60]):
                    self.refused(code, desk_auto.order, "alpha", row.pk, good | change)
        self.refused("not_in_this_version", desk_auto.order, "alpha", row.pk, self.body(row, points={"1": "nothing"}, text="0" * 64))
        self.refused("other_words", desk_auto.order, "alpha", row.pk, self.body(row, text="0" * 64))
        self.refused("not_tested", desk_auto.order, "alpha", row.pk, self.body(row, tests=["t.assets"]))
        self.assertFalse(DeskWork.objects.exists())
        self.untouched(row)

    def test_no_policy_keeps_it_closed_and_the_order_waits(self):
        row = self.ask()
        with override_settings(CHANGE_DESK_POLICY=""):
            self.assertEqual(self.order(row).stage, DeskStage.READY)
            self.untouched(row)

    def test_what_the_owner_must_switch_on_is_on_first(self):
        row = self.ask()
        with mock.patch.dict(desk.SWITCHES, asset_purchases=lambda: False):
            self.assertEqual(self.order(row, points={"1": "lines", "2": "assets"}).stage, DeskStage.READY)
            self.untouched(row)
        with mock.patch.dict(desk.SWITCHES, asset_purchases=lambda: True):
            desk_auto.settle("alpha")
        self.assertEqual(self.customer_sees(row)[0], "done")

    def test_a_person_who_answers_in_between_wins(self):
        row, other = self.ask(), self.ask()
        with override_settings(RUNNING_RELEASE=R1):
            self.order(row)
        services.answer(row.pk, status="review", reply="رد بشري")
        desk_auto.settle("alpha")
        self.assertEqual(self.customer_sees(row)[:2], ("review", "رد بشري"))
        self.assertEqual((DeskWork.objects.get().stage, DeskWork.objects.get().note), (DeskStage.CANCELLED, "request_changed"))
        self.refused("in_human_hands", self.order, row)
        services.answer(other.pk, status="rejected", reply="لا")
        self.refused("request_closed", self.order, other)

    def test_an_approval_that_ran_out_or_whose_key_is_gone_is_cancelled(self):
        row = self.ask()
        with override_settings(RUNNING_RELEASE=R1):
            self.order(row)
        with mock.patch.object(desk_sign, "check", lambda keys, purpose, *rest: purpose == "tested"):
            desk_auto.settle("alpha")
        self.assertEqual(DeskWork.objects.get().note, "signature_refused")
        desk_auto.settle("alpha")
        self.untouched(row)
        self.take(row, release=R2)  # and the request is free to be studied again

    def test_every_point_answered_before_must_be_covered_and_a_refused_one_never_becomes_done(self):
        row = self.ask()
        self.answer(row, point(desk.IN_PROGRESS), point(desk.IN_PROGRESS, "2"))
        self.refused("point_dropped", self.order, row)
        self.order(row, points={"1": "lines", "2": "lines"})
        self.assertEqual(self.customer_sees(row)[0], "done")
        row = self.ask()
        self.answer(row, point(desk.IN_PROGRESS), point(desk.DECLINED, "2"))
        self.refused("needs_its_own_answer", self.order, row, points={"1": "lines", "2": "lines"})
        self.assertEqual(self.customer_sees(row)[0], "review")

    def test_what_was_said_to_wait_for_the_owner_is_done_only_once_it_is_seen_on(self):
        row = self.ask()
        self.answer(row, point(desk.NEEDS_OWNER))
        self.refused("needs_its_own_answer", self.order, row)
        row = self.ask()
        with mock.patch.dict(desk.SWITCHES, asset_purchases=lambda: False):
            self.answer(row, point(desk.NEEDS_OWNER) | {"switch": "asset_purchases"})
            self.assertEqual(self.order(row).stage, DeskStage.READY)  # the feature itself names no switch; the point did
            self.assertNotEqual(self.customer_sees(row)[0], "done")
        with mock.patch.dict(desk.SWITCHES, asset_purchases=lambda: True):
            desk_auto.settle("alpha")
        self.assertEqual(self.customer_sees(row)[0], "done")

    def test_a_draft_under_way_ends_and_its_late_publish_is_refused(self):
        row = self.ask()
        work = self.draft(row, point(desk.IN_PROGRESS), release=R2)
        self.review(row, work)
        self.order(row)
        self.refused("not_reviewed", self.publish, row, work, R2)
        work.refresh_from_db()
        self.assertEqual((work.stage, self.customer_sees(row)[0], self.answers(row)), (DeskStage.CANCELLED, "done", 1))

    def test_a_newer_order_replaces_the_one_that_waits(self):
        row = self.ask()
        self.order(row, release="3" * 40, text="1" * 64)
        self.order(row, release="4" * 40, text="1" * 64)
        self.assertEqual(list(DeskWork.objects.order_by("pk").values_list("stage", "note")), [("cancelled", "newer_order"), ("ready", "")])

    def test_the_list_says_under_review_only_while_the_desk_has_it_and_writes_nothing(self):
        self.client.force_login(self.user)
        row = self.ask()
        url = reverse("change_requests:mine")
        self.assertContains(self.client.get(url), "· جديد")
        work = self.take(row)
        state = desk.state_of(row)
        self.assertContains(self.client.get(url), "· قيد المراجعة")
        self.assertEqual((desk.state_of(row), ChangeRequest.objects.get(pk=row.pk).status), (state, "new"))  # HG-156's API still lists it
        desk.propose("alpha", row.pk, work.pk, RUN, "رد", [point(desk.IN_PROGRESS)], R1, R1)  # and the round goes on
        DeskWork.objects.update(stage=DeskStage.CANCELLED)
        self.assertContains(self.client.get(url), "· جديد")
        self.client.force_login(make_user(username="somebody_else"))
        self.assertNotContains(self.client.get(url), "data-chreq-waiting")

    def test_a_page_settles_its_client_now_and_then_and_never_breaks(self):
        with mock.patch.dict(desk_auto._looked, clear=True), mock.patch.object(desk_auto, "settle", side_effect=RuntimeError("PRIVATE")) as settle:
            desk_auto.on_a_page()  # no client, no keys: off
            with mock.patch.object(desk_auto, "current_tenant", lambda: "alpha"), override_settings(CHANGE_DESK_KEYS="{}"):
                with self.assertLogs("change_requests.desk_auto", "ERROR") as log:
                    desk_auto.on_a_page()
                desk_auto.on_a_page()
        settle.assert_called_once_with("alpha")
        self.assertNotIn("PRIVATE", str(log.output))


class ReleasedTests(SimpleTestCase):
    def test_every_entry_of_this_version_is_complete(self):
        for name, feature in released.FEATURES.items():
            with self.subTest(name):
                self.assertTrue(feature["ar"].strip() and feature["en"].strip() and feature["tests"])
                self.assertIn(feature.get("switch", ""), ("", *desk.SWITCHES))
                self.assertTrue(set(feature) <= {"ar", "en", "tests", "switch", "screen", "permissions"} and (not feature.get("screen") or module_for_path(feature["screen"])))
                self.assertLess(max(len(released.reply([name], lang)) for lang in ("ar", "en")), services.MAX_MESSAGE)


@override_settings(CHANGE_DESK_POLICY="tiered", RUNNING_RELEASE=R2)
class RealCatalogueTests(AutoBase):
    """The first entry of the real catalogue: said only where whoever asked can open the screen and use it."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(released.FEATURES, REAL, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def try_it(self, row):
        return self.order(row, points={"1": "expense-lines"}, tests=["expenses.tests_many"])

    def test_nothing_is_said_while_the_screen_is_closed_or_not_theirs(self):
        row = self.ask()
        allowed = {"cashboxes.view_expenses", "cashboxes.record_expenses"}
        with mock.patch.object(desk_auto, "user_has_permission", lambda user, code: user == row.user and code in allowed):
            with mock.patch.object(desk_auto, "closed_module", lambda path: "expenses" if path == "/expenses/" else None):
                self.assertEqual(self.try_it(row).stage, DeskStage.READY)
                self.untouched(row)
            allowed.discard("cashboxes.record_expenses")
            desk_auto.settle("alpha")
            self.untouched(row)
            allowed.add("cashboxes.record_expenses")
            desk_auto.settle("alpha")
        self.assertEqual(self.customer_sees(row), ("done", released.reply(["expense-lines"], "ar"), True))

    @override_settings(CHANGE_DESK_POLICY="")
    def test_the_entry_alone_publishes_nothing(self):
        row = self.ask()
        desk_auto.settle("alpha")
        self.untouched(row)
        with mock.patch.object(desk_auto, "user_has_permission", lambda *args: True):
            self.assertEqual(self.try_it(row).stage, DeskStage.READY)  # both signatures, but no policy
            desk_auto.settle("alpha")
        self.untouched(row)
