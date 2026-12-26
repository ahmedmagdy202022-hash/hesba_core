"""HG-160: the desk's rules on one database: who is under study, what counts as a person's answer, signatures, publishing once."""

import base64
import json
import time
from datetime import timedelta
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.db import IntegrityError, transaction
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from audit.models import AuditLog
from config.client_tenancy import Tenant
from hesba_testing.factories import make_user

from . import desk, desk_api, desk_sign, desk_wake, services
from .models import ChangeRequest, DeskStage, DeskWork, RequestStatus

R1, R2, R3 = "1" * 40, "2" * 40, "3" * 40
RUN, OTHER = "run-aaaaaaaa", "run-bbbbbbbb"


def point(state, key="1", evidence="اختبار الشاشة", switch=""):
    return {"key": key, "state": state, "evidence": "" if state == desk.IN_PROGRESS else evidence, "switch": switch}


def yes(purpose, facts):
    return purpose


def no(purpose, facts):
    return None


class Base(TestCase):
    def setUp(self):
        self.user = make_user(username="desk_customer")

    def ask(self, text="عايز تقرير"):
        return ChangeRequest.objects.create(user=self.user, message=text, path="/expenses/")

    def take(self, row, release=R1, run=RUN):
        work = desk.take(run, release)
        self.assertEqual(work and work.request_id, row.pk)
        return work

    def draft(self, row, *items, reply="رد", release=R1):
        return desk.propose("alpha", row.pk, self.take(row, release).pk, RUN, reply, list(items), release, release)

    def review(self, row, work, **more):
        points = [{"key": i["key"], "evidence": "راجعته بنفسي"} for i in work.items]
        return desk.record_review("alpha", row.pk, work.pk, work.digest, more.get("points", points), more.get("signed_by", yes))

    def publish(self, row, work, release=R1, policy="reviewed", signed_by=yes):
        return desk.publish("alpha", row.pk, work.pk, work.digest, release, policy, signed_by)

    def answer(self, row, *items, reply="رد", release=R1):
        work = self.draft(row, *items, reply=reply, release=release)
        self.review(row, work)
        return self.publish(row, work, release)[0]

    def refused(self, code, call, *args, **kwargs):
        with self.assertRaises(desk.DeskError) as caught:
            call(*args, **kwargs)
        self.assertEqual(str(caught.exception), code)

    def customer_sees(self, row):
        row.refresh_from_db()
        return row.status, row.reply, bool(row.replied_at)


class QueueTests(Base):
    def test_one_request_under_study_and_the_same_run_gets_the_same_ticket(self):
        first, second = self.ask("أ"), self.ask("ب")
        self.assertEqual({self.take(first).pk for _ in range(3)}, {DeskWork.objects.get().pk})
        self.assertIsNone(desk.take(OTHER, R1))  # another run waits while one is under study
        desk.propose("alpha", first.pk, DeskWork.objects.get().pk, RUN, "رد", [point(desk.IN_PROGRESS)], R1, R1)
        self.take(second, run=OTHER)  # a draft waiting for its review does not hold the next one up

    def test_the_database_itself_refuses_a_second_one(self):
        first, second = self.ask(), self.ask()
        self.take(first)
        with self.assertRaises(IntegrityError), transaction.atomic():
            DeskWork.objects.create(request=second, stage=DeskStage.CLAIMED)
        with self.assertRaises(IntegrityError), transaction.atomic():
            DeskWork.objects.create(request=first, stage=DeskStage.RETURNED)

    def test_losing_the_race_is_no_ticket_not_an_error(self):
        first, _ = self.ask(), self.ask()
        self.take(first, run=OTHER)
        with mock.patch.object(desk, "_expire", return_value=False):  # what a run sees when both looked at the same moment
            self.assertIsNone(desk.take(RUN, R1))
        self.assertEqual(DeskWork.objects.count(), 1)

    def test_a_run_that_vanished_gives_its_ticket_back_and_in_the_end_a_person_looks(self):
        row, other = self.ask(), self.ask()
        for attempt in range(desk.MAX_ATTEMPTS):
            work = self.take(row, run=f"run-{attempt}-xxxx")
            DeskWork.objects.filter(pk=work.pk).update(lease_until=timezone.now() - timedelta(seconds=1))
        self.refused("taken_by_another_run", desk.propose, "alpha", row.pk, work.pk, "run-0-xxxx", "رد", [point(desk.IN_PROGRESS)], R1, R1)
        self.take(other)
        self.assertEqual(DeskWork.objects.get(request=row).stage, DeskStage.STUCK)

    def test_a_stuck_request_does_not_stop_the_next_and_comes_back_when_cleared(self):
        row, other = self.ask(), self.ask()
        work = self.take(row)
        self.refused("note_missing", desk.put_down, row.pk, work.pk, RUN, " ", R1, True)
        desk.put_down(row.pk, work.pk, RUN, "محتاج توضيح", R1, True)
        self.draft(other, point(desk.IN_PROGRESS))
        self.assertIsNone(desk.take(RUN, R1))
        desk.send_back(row.pk, work.pk, "المقصود تقرير الشهر")
        self.assertEqual(self.take(row).note, "المقصود تقرير الشهر")

    def test_new_requests_and_follow_ups_take_turns(self):
        old = [self.ask() for _ in range(3)]
        for row in old:
            self.answer(row, point(desk.IN_PROGRESS))
        new = [self.ask() for _ in range(3)]
        order = []
        for _ in range(6):
            work = desk.take(RUN, R2)
            order.append(work.request_id)
            desk.propose("alpha", work.request_id, work.pk, RUN, "تاني", [point(desk.IN_PROGRESS)], R2, R2)
        self.assertEqual(order, [old[0].pk, new[0].pk, old[1].pk, new[1].pk, old[2].pk, new[2].pk])

    def test_an_answered_request_comes_back_with_the_next_version_and_a_closed_one_never(self):
        row = self.ask()
        self.answer(row, point(desk.IN_PROGRESS))
        self.assertIsNone(desk.take(RUN, R1))
        self.answer(row, point(desk.LIVE), reply="خلص", release=R2)
        self.assertEqual(self.customer_sees(row)[:2], ("done", "خلص"))
        self.assertIsNone(desk.take(RUN, R3))

    def test_hold_waits_for_the_next_version_but_a_new_request_needs_an_answer_first(self):
        row = self.ask()
        work = self.take(row)
        self.refused("needs_a_first_reply", desk.put_down, row.pk, work.pk, RUN, "", R1, False)
        desk.propose("alpha", row.pk, work.pk, RUN, "رد", [point(desk.IN_PROGRESS)], R1, R1)
        self.publish(row, self.review(row, DeskWork.objects.get()))
        desk.put_down(row.pk, self.take(row, R2).pk, RUN, "لسه", R2, False)
        self.assertIsNone(desk.take(RUN, R2))
        self.take(row, R3)

    def test_the_owner_switching_it_on_brings_the_request_back_without_a_new_version(self):
        on = {"value": False}
        with mock.patch.dict(desk.SWITCHES, {"asset_purchases": lambda: on["value"]}):
            row = self.ask()
            self.answer(row, point(desk.NEEDS_OWNER, switch="asset_purchases"))
            self.assertEqual(self.customer_sees(row)[0], "approved")
            self.assertIsNone(desk.take(RUN, R1))
            on["value"] = True
            work = self.take(row)
            on["value"] = False
            self.refused("switched_off", desk.propose, "alpha", row.pk, work.pk, RUN, "شغال", [point(desk.LIVE, switch="asset_purchases")], R1, R1)
            on["value"] = True
            desk.propose("alpha", row.pk, work.pk, RUN, "لسه محتاج تفعيل", [point(desk.NEEDS_OWNER, switch="asset_purchases")], R1, R1)
            desk.send_back(row.pk, work.pk, "اتفعّل خلاص")
            desk.put_down(row.pk, self.take(row).pk, RUN, "بنتأكد", R1, False)
            self.assertIsNone(desk.take(RUN, R1))  # held after a look: not round and round

    def test_the_real_switch_reads_the_clients_own_setting(self):
        with mock.patch("fixed_assets.from_purchase.approver", side_effect=["", "writer"]):
            self.assertEqual([desk.SWITCHES["asset_purchases"]() for _ in range(2)], [False, True])


class PagesTests(Base):
    def drafts(self, count):
        rows = [self.ask(f"طلب {n}") for n in range(count)]
        for row in rows:
            work = DeskWork(request=row, stage=DeskStage.PROPOSED, seen_state=desk.state_of(row), items=[point(desk.IN_PROGRESS)], status="review", reply=f"رد {row.pk}", release=R1)
            work.save()
            work.digest = desk.digest_of("alpha", work)
            work.save()
        return rows

    def test_every_one_of_230_drafts_is_reached_once_even_while_publishing(self):
        rows, seen, after = self.drafts(230), [], 0
        while after is not None:
            page, after = desk.overview(desk.DRAFTS, after, 50)
            self.assertLessEqual(len(page), 50)
            seen += [row.pk for row, _, _ in page]
            for row, _, work in page[::2]:  # half of what was just read leaves the list
                self.review(row, work)
                self.publish(row, work)
        self.assertEqual(seen, [row.pk for row in rows])
        self.assertEqual(len(desk.overview(desk.DRAFTS, 0, 500)[0]), 115)

    def test_what_needs_a_person_is_found_behind_many_that_do_not(self):
        self.drafts(60)
        row = self.ask()
        services.answer(row.pk, status="review", reply="من حد")
        page, after = desk.overview(desk.ATTENTION, 0, 50)
        self.assertEqual(([(r.pk, stage) for r, stage, _ in page], after), ([(row.pk, "human")], None))


class PeopleFirstTests(Base):
    def test_the_same_words_and_status_again_end_the_round(self):
        row = self.ask()
        self.answer(row, point(desk.IN_PROGRESS), reply="بنشتغل عليه")
        work = self.draft(row, point(desk.LIVE), reply="خلص", release=R2)
        self.review(row, work)
        before = ChangeRequest.objects.values("status", "reply", "replied_at").get()
        services.answer(row.pk, status="review", reply="بنشتغل عليه")  # a person says it again: nothing on the row's face changes
        self.assertEqual(ChangeRequest.objects.values("status", "reply", "replied_at").get(), before)
        self.refused("request_changed", self.publish, row, work, R2)
        self.assertEqual((DeskWork.objects.get(pk=work.pk).stage, self.customer_sees(row)[1]), (DeskStage.CANCELLED, "بنشتغل عليه"))
        self.assertIsNone(desk.take(RUN, R3))  # it is theirs now

    def test_a_direct_write_that_leaves_no_audit_row_is_seen_too(self):
        row = self.ask()
        work = self.draft(row, point(desk.LIVE))
        row.refresh_from_db()
        row.save()
        self.refused("request_changed", self.review, row, work)

    def test_the_audit_row_alone_is_enough(self):
        row = self.ask()
        before = desk.state_of(row)
        services.answer(row.pk, status="new", reply="")
        self.assertNotEqual(desk.state_of(row), before)  # ``row`` itself still holds the old time

    def test_a_person_can_come_first_at_every_step(self):
        def human(row):
            services.answer(row.pk, status="review", reply="رد بشري")

        row = self.ask()
        work = self.take(row)
        human(row)
        self.refused("request_changed", desk.propose, "alpha", row.pk, work.pk, RUN, "رد", [point(desk.LIVE)], R1, R1)
        row = self.ask()
        work = self.take(row)
        human(row)
        self.refused("request_changed", desk.put_down, row.pk, work.pk, RUN, "x", R1, True)
        row = self.ask()
        work = self.draft(row, point(desk.LIVE))
        human(row)
        self.refused("request_changed", desk.send_back, row.pk, work.pk, "تاني")
        self.assertEqual(self.customer_sees(row)[:2], ("review", "رد بشري"))
        self.assertIsNone(desk.take(RUN, R2))

    def test_a_retry_after_a_persons_edit_says_so_and_writes_nothing(self):
        row = self.ask()
        work = self.answer(row, point(desk.IN_PROGRESS))
        services.answer(row.pk, reply="صلّحها حد")
        audit = AuditLog.objects.count()
        again, already = self.publish(row, work)
        row.refresh_from_db()
        self.assertEqual((already, desk.receipt(row, again)), (True, {"saved": False, "superseded": True, "seen": False}))
        self.assertEqual((row.reply, AuditLog.objects.count()), ("صلّحها حد", audit))

    def test_the_customer_reading_the_answer_is_not_an_edit(self):
        row = self.ask()
        work = self.answer(row, point(desk.IN_PROGRESS))
        services.mark_seen(self.user, row.pk)
        services.mark_read(self.user, [row.pk])
        row.refresh_from_db()
        self.assertEqual(desk.receipt(row, work), {"saved": True, "superseded": False, "seen": True})
        self.take(row, R2)

    def test_replacing_a_persons_reply_needs_its_own_permission_for_that_very_reply(self):
        row = self.ask()
        services.answer(row.pk, status="review", reply="رد بشري")
        row.refresh_from_db()
        state, asked = desk.state_of(row), []

        def key(purpose, facts):
            asked.append((purpose, facts))
            return "k"

        self.refused("in_human_hands", desk.reopen, "alpha", row.pk, "", yes)
        self.refused("signature_refused", desk.reopen, "alpha", row.pk, "", no, state)
        services.answer(row.pk, reply="رد بشري")  # they touched it again: the old permission is for a reply that is gone
        self.refused("in_human_hands", desk.reopen, "alpha", row.pk, "", yes, state)
        row.refresh_from_db()
        state = desk.state_of(row)
        desk.reopen("alpha", row.pk, "", key, state)
        self.assertEqual(asked, [("replace", {"client": "alpha", "request": row.pk, "state": state})])
        work = self.draft(row, point(desk.IN_PROGRESS), reply="رد المكتب")
        self.review(row, work)
        self.refused("approval_needed", self.publish, row, work, signed_by=no)  # whatever the policy says
        self.publish(row, work)
        self.assertEqual(self.customer_sees(row)[1], "رد المكتب")


class DecisionTests(Base):
    def test_a_draft_changes_nothing_the_customer_sees(self):
        row = self.ask()
        self.review(row, self.draft(row, point(desk.LIVE)))
        self.assertEqual(self.customer_sees(row), ("new", "", False))
        self.assertFalse(AuditLog.objects.exclude(module="change_desk").exists())

    def test_publishing_answers_once_even_when_sent_again(self):
        row = self.ask()
        work = self.answer(row, point(desk.LIVE))
        services.mark_seen(self.user, row.pk)
        row.refresh_from_db()
        when = row.replied_at
        self.assertTrue(self.publish(row, work)[1])
        row.refresh_from_db()
        self.assertEqual((row.replied_at, AuditLog.objects.exclude(module="change_desk").count(), services.to_show(self.user)), (when, 1, None))

    def test_nothing_is_published_without_a_review_or_a_policy(self):
        row = self.ask()
        work = self.draft(row, point(desk.LIVE))
        self.refused("not_reviewed", self.publish, row, work)
        self.refused("signature_refused", self.review, row, work, signed_by=no)
        self.review(row, work)
        for policy in ("", "anything"):
            self.refused("publishing_is_closed", self.publish, row, work, policy=policy)
        self.assertEqual(self.customer_sees(row)[0], "new")

    def test_the_review_checks_every_point_with_its_own_evidence(self):
        row = self.ask()
        work = self.draft(row, point(desk.LIVE, "1"), point(desk.IN_PROGRESS, "2"))
        ok = [{"key": "1", "evidence": "فتحتها"}, {"key": "2", "evidence": "لسه فعلًا"}]
        for points, code in ((ok[:1], "every_point_needs_a_check"), ([ok[0], {"key": "2", "evidence": " "}], "every_point_needs_a_check"),
                             ([{"key": "1", "evidence": "اختبار الشاشة"}, ok[1]], "evidence_copied_from_the_worker"), ("x", "bad_review")):
            self.refused(code, self.review, row, work, points=points)
        self.review(row, work, points=ok)

    def test_which_answers_need_an_approver(self):
        cases = {"signed": ("review", "approved", "done", "rejected"), "tiered": ("approved", "done", "rejected"), "reviewed": ("rejected",)}
        for policy, needed in cases.items():
            for status in ("review", "approved", "done", "rejected"):
                self.assertEqual(desk.needs_approver(DeskWork(status=status), policy), status in needed, (policy, status))
        for state, status in ((desk.LIVE, "done"), (desk.NEEDS_OWNER, "approved"), (desk.IN_PROGRESS, "review")):  # one refused point among others
            row = self.ask()
            work = self.draft(row, point(state, "1"), point(desk.DECLINED, "2"))
            self.assertEqual(work.status, status)
            self.review(row, work)
            for policy in ("reviewed", "tiered", "signed"):
                self.refused("approval_needed", self.publish, row, work, policy=policy, signed_by=no)
            self.assertEqual(self.customer_sees(row)[0], "new")
            self.assertEqual(self.publish(row, work)[0].approved_by, "publish")
        row = self.ask()
        work = self.draft(row, point(desk.LIVE))
        self.review(row, work)
        self.refused("approval_needed", self.publish, row, work, policy="tiered", signed_by=no)
        self.assertEqual(self.publish(row, work, policy="tiered")[0].approved_by, "publish")

    def test_a_deploy_in_between_sends_a_live_claim_back(self):
        row = self.ask()
        work = self.draft(row, point(desk.LIVE))
        self.review(row, work)
        self.refused("not_the_running_release", self.publish, row, work, R2)
        self.assertEqual((DeskWork.objects.get().stage, self.customer_sees(row)[0]), (DeskStage.RETURNED, "new"))

    def test_the_owner_switching_it_off_before_the_publish_sends_it_back(self):
        on = {"value": True}
        with mock.patch.dict(desk.SWITCHES, {"asset_purchases": lambda: on["value"]}):
            row = self.ask()
            work = self.draft(row, point(desk.LIVE, switch="asset_purchases"))
            self.review(row, work)
            on["value"] = False
            self.refused("switched_off", self.publish, row, work)
        self.assertEqual((DeskWork.objects.get().stage, self.customer_sees(row)[0]), (DeskStage.RETURNED, "new"))

    def test_a_live_claim_needs_the_running_version_and_evidence(self):
        row = self.ask()
        work = self.take(row)
        for said, running, items, code in ((R2, R1, [point(desk.LIVE)], "not_the_running_release"), ("", "", [point(desk.LIVE)], "not_the_running_release"),
                                           (R1, R1, [point(desk.LIVE, evidence="")], "evidence_missing"), (R1, R1, [], "bad_items")):
            self.refused(code, desk.propose, "alpha", row.pk, work.pk, RUN, "رد", items, said, running)

    def test_the_status_is_the_least_finished_point(self):
        live, owner, going, declined = (point(s) for s in desk.STATES)
        self.assertEqual([desk.status_for(i) for i in ([live, going], [live, owner], [live, declined], [declined])],
                         [RequestStatus.REVIEW, RequestStatus.APPROVED, RequestStatus.DONE, RequestStatus.REJECTED])

    def test_the_six_requests_keep_their_real_stage(self):
        states = [desk.LIVE, desk.IN_PROGRESS, desk.NEEDS_OWNER, desk.IN_PROGRESS, desk.LIVE, desk.IN_PROGRESS]
        rows = [self.ask(f"طلب {n}") for n in range(6)]
        for n, (row, state) in enumerate(zip(rows, states)):
            self.answer(row, point(state), reply=f"رد {n}")
        self.assertEqual([self.customer_sees(row)[0] for row in rows], ["done", "review", "approved", "review", "done", "review"])
        self.assertEqual([row.pk for row, _, _ in desk.overview(desk.OPEN, 0, 50)[0]], [rows[n].pk for n in (1, 2, 3, 5)])

    def test_the_six_in_one_request_stay_open_until_the_last_is_done(self):
        row = self.ask()
        states = [desk.LIVE, desk.IN_PROGRESS, desk.NEEDS_OWNER, desk.IN_PROGRESS, desk.LIVE, desk.IN_PROGRESS]
        self.answer(row, *(point(state, str(n)) for n, state in enumerate(states)))
        self.assertEqual(self.customer_sees(row)[0], "review")
        self.answer(row, *(point(desk.LIVE, str(n)) for n in range(6)), reply="كله خلص", release=R2)
        self.assertEqual(self.customer_sees(row)[0], "done")

    def test_bad_drafts(self):
        row = self.ask()
        work = self.take(row)
        for reply in ("", "  ", None, 5, "س" * 2001):
            self.refused("bad_reply", desk.propose, "alpha", row.pk, work.pk, RUN, reply, [point(desk.LIVE)], R1, R1)
        for items in (None, [], ["x"], [{"key": "1"}], [point("finished")], [point(desk.LIVE), point(desk.LIVE)], [{**point(desk.LIVE), "status": "done"}],
                      [{"key": 1, "state": "live", "evidence": "x"}], [point(desk.LIVE, switch="nothing")]):
            self.refused("bad_items", desk.propose, "alpha", row.pk, work.pk, RUN, "رد", items, R1, R1)

    def test_an_unfinished_point_cannot_disappear(self):
        row = self.ask()
        self.answer(row, point(desk.LIVE, "1"), point(desk.IN_PROGRESS, "2"))
        work = self.take(row, R2)
        self.refused("point_dropped", desk.propose, "alpha", row.pk, work.pk, RUN, "خلص", [point(desk.LIVE, "1")], R2, R2)

    def test_the_same_draft_sent_again_is_the_same_draft(self):
        row = self.ask()
        work = self.draft(row, point(desk.IN_PROGRESS))
        again = desk.propose("alpha", row.pk, work.pk, RUN, "رد", [point(desk.IN_PROGRESS)], R1, R1)
        self.assertEqual(again.digest, work.digest)
        self.refused("wrong_stage", desk.propose, "alpha", row.pk, work.pk, RUN, "غيره", [point(desk.IN_PROGRESS)], R1, R1)

    def test_a_changed_draft_does_not_carry_its_old_review(self):
        row = self.ask()
        work = self.draft(row, point(desk.LIVE))
        self.review(row, work)
        DeskWork.objects.update(reply="كلام تاني")
        self.refused("not_reviewed", self.publish, row, work)


def make_key():
    private = Ed25519PrivateKey.generate()
    return private, base64.b64encode(private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


class SignatureTests(SimpleTestCase):
    def setUp(self):
        (self.rev, rev), (self.app, app) = make_key(), make_key()
        self.raw = {"rev": {"role": "reviewer", "public": rev}, "app": {"role": "approver", "public": app}}
        self.keys = desk_sign.read_keys(json.dumps(self.raw))
        self.facts = {"client": "alpha", "request": 7, "ticket": 3, "digest": "d"}

    def test_only_the_right_key_for_exactly_this(self):
        good = desk_sign.sign(self.rev, "review", "rev", 200, self.facts)
        self.assertEqual(desk_sign.check(self.keys, "review", good, self.facts, 100), "rev")
        for changed in ({"client": "beta"}, {"request": 8}, {"ticket": 4}, {"digest": "e"}, {"points": []}):
            self.assertIsNone(desk_sign.check(self.keys, "review", good, self.facts | changed, 100), changed)
        self.assertIsNone(desk_sign.check(self.keys, "publish", good, self.facts, 100))
        self.assertIsNone(desk_sign.check(self.keys, "publish", desk_sign.sign(self.rev, "publish", "rev", 200, self.facts), self.facts, 100))
        self.assertIsNone(desk_sign.check(self.keys, "review", desk_sign.sign(self.app, "review", "rev", 200, self.facts), self.facts, 100))
        self.assertIsNone(desk_sign.check(self.keys, "replace", desk_sign.sign(self.app, "publish", "app", 200, self.facts), self.facts, 100))
        self.assertIsNone(desk_sign.check(self.keys, "review", good | {"expires": 300}, self.facts, 100))
        self.assertIsNone(desk_sign.check(self.keys, "review", good, self.facts, 200))  # expired
        far = 100 + desk_sign.LONGEST + 1
        self.assertIsNone(desk_sign.check(self.keys, "review", desk_sign.sign(self.rev, "review", "rev", far, self.facts), self.facts, 100))
        for junk in (None, "x", {}, good | {"signature": "@"}, good | {"key": "nobody"}, good | {"key": ["rev"]}, good | {"expires": True}):
            self.assertIsNone(desk_sign.check(self.keys, "review", junk, self.facts, 100), junk)

    def test_one_key_cannot_have_two_roles(self):
        self.raw["app"]["public"] = self.raw["rev"]["public"]
        with self.assertRaises(ValueError):
            desk_sign.read_keys(json.dumps(self.raw))
        with override_settings(CHANGE_DESK_KEYS=json.dumps(self.raw)), self.assertLogs("change_requests.desk_api", "ERROR"):
            self.assertIsNone(desk_api._signed_by({"signature": {}})("review", {}))


def tenant(slug, key="k"):
    return Tenant(slug=slug, hosts=(), db="", user="", password="", secret_key=key * 64)


class RefTests(SimpleTestCase):
    def test_a_ref_opens_one_ticket_at_one_client_for_one_role_for_two_days(self):
        tenants = {"alpha": tenant("alpha", "a"), "beta": tenant("beta", "b")}
        ref = desk_api.make_ref(tenants["alpha"], 7, 3, "worker")
        self.assertEqual(desk_api.read_ref(tenants, {"ref": ref}, "worker"), (tenants["alpha"], 7, 3))
        bad = [(ref, "reviewer"), (ref.replace("alpha", "beta"), "worker"), (ref.replace(".7.", ".8."), "worker"), (ref.replace(".3:", ".4:"), "worker"), (None, "worker"), ("x", "worker")]
        for value, role in bad:
            with self.assertRaisesMessage(desk.DeskError, "unknown_ref"):
                desk_api.read_ref(tenants, {"ref": value}, role)
        with mock.patch("django.core.signing.time.time", return_value=time.time() + desk_api.REF_AGE + 5), self.assertRaises(desk.DeskError):
            desk_api.read_ref(tenants, {"ref": ref}, "worker")


class PrivacyTests(SimpleTestCase):
    def test_a_server_with_no_clients_yet_has_no_ticket(self):
        with override_settings(CHANGE_DESK_WORKER_TOKEN="w" * 48, CHANGE_DESK_REVIEWER_TOKEN="r" * 48):
            request = RequestFactory().post("/ops/requests/next/", json.dumps({"run": RUN}), content_type="application/json", headers={"Authorization": "Bearer " + "w" * 48})
            response = desk_api.respond(request, {})
        self.assertEqual((response.status_code, json.loads(response.content)["ticket"]), (200, None))

    def test_the_screen_is_a_name_without_numbers_or_a_search(self):
        self.assertNotIn("PRIVATE", desk_api._area("/customers/?q=PRIVATE"))
        self.assertEqual(desk_api._area("/no/such/PRIVATE/"), "")

    def test_two_different_long_tokens_or_none(self):
        with override_settings(CHANGE_DESK_WORKER_TOKEN="", CHANGE_DESK_REVIEWER_TOKEN=""):
            self.assertEqual(desk_api._tokens({}), {})
        for worker, reviewer in (("w" * 48, ""), ("w" * 48, "w" * 48), ("w" * 39, "r" * 48), ("w" * 48, "n" * 48)):
            with override_settings(CHANGE_DESK_WORKER_TOKEN=worker, CHANGE_DESK_REVIEWER_TOKEN=reviewer, NIGHTLY_TOKEN="n" * 48), self.assertLogs("change_requests.desk_api", "ERROR"):
                self.assertEqual(desk_api._tokens({}), {})


class WakeTests(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(services, "can_send", return_value=True))
        self.enterContext(mock.patch.dict(desk_wake._last, {"at": None}))
        self.start = self.enterContext(mock.patch.object(desk_wake.threading, "Thread"))

    def send(self):
        with self.captureOnCommitCallbacks(execute=True):
            services.send(self.user, "كلام سري", "/")

    def test_off_by_default_and_never_over_plain_http(self):
        self.send()
        with override_settings(CHANGE_DESK_WAKE_URL="http://elsewhere.example/", CHANGE_DESK_WAKE_TOKEN="t"):
            self.send()
        self.start.assert_not_called()

    @override_settings(CHANGE_DESK_WAKE_URL="https://scheduler.example/", CHANGE_DESK_WAKE_TOKEN="t")
    def test_many_requests_are_one_wake_and_it_says_nothing(self):
        # A clock set by hand, on values a float holds exactly: on the real one, (at + QUIET) - at can come out just under QUIET.
        clock = self.enterContext(mock.patch.object(desk_wake, "time")).monotonic
        first = 1000.0
        second = first + desk_wake.QUIET
        self.assertEqual(second - first, desk_wake.QUIET)
        for now, wakes in ((first, 1), (first, 1), (first + 1, 1), (second - 0.5, 1),  # quiet until the very end
                           (second, 2), (second, 2), (second + 0.5, 2), (second + desk_wake.QUIET - 0.5, 2),  # at the limit: one more, once
                           (second + desk_wake.QUIET + 0.5, 3)):  # past it
            clock.return_value = now
            self.send()
            self.assertEqual(self.start.call_count, wakes, now)
        self.assertNotIn("سري", str(self.start.call_args_list))

    def test_a_scheduler_that_fails_costs_nothing(self):
        for extra in ("", "not json"):
            with mock.patch.object(desk_wake.urllib.request, "build_opener", side_effect=OSError("SECRET")), self.assertLogs("change_requests.desk_wake", "WARNING") as log:
                desk_wake._post("https://scheduler.example/", "t", extra)
            self.assertNotIn("SECRET", str(log.output))
