"""R-CALLER-001 (HG-143): «مين بيتصل؟», the incoming-call card for restaurants.

The set-up of ``tests_callcentre`` (the main entity and the Maadi branch, the clock on Wednesday 11 Nov 2026 at noon in Cairo, Sara's card with the
number 01001234567 and her saved address, the burger at 120.00): a call is reported by the shop's phone to a branch's secret address, shows as a card, and
the cashier chooses. These tests pin:

* the receiver: the token's hash only is stored; a wrong, changed or switched-off address, a showcase and a closed module are a 404; fewer than seven
  digits a 400; thirty requests a minute; the same number within 60 seconds is one call; form, JSON and raw-text bodies; the answer is ``{"ok": true}``;
* the feed: the working branch's ``new`` calls of the last 15 minutes, with what the cashier already sees on the call screen and nothing more;
* the choice: each button sets the status and who chose; the second cashier gets a 409 naming the first; another branch's call is a 404;
* the list, the board and counter links, and the set-up (the address shown once, only its hash kept, a rotated address kills the old one, a test call).
"""

import re
from datetime import timedelta
from decimal import Decimal as D
from unittest import mock

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from permissions.models import RoleCode

from . import callcentre, caller, services
from .models import CallerLine, CallStatus, IncomingCall, Order
from .tests import person
from .tests_callcentre import CallSetup

SARA = "01001234567"
LIVE = ("id", "phone", "name", "last_order", "address", "received_at", "act_url", "go")


class CallerSetup(CallSetup):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        self.line, self.token = caller.issue(self.main, self.owner)
        self.b_line, self.b_token = caller.issue(self.branch, self.owner)
        self.cashier2 = person(RoleCode.CASHIER, "caller_cashier2")
        self.accountant = person(RoleCode.ACCOUNTANT, "caller_accountant")
        self.phone = Client()  # the shop's phone: no session, no login

    def hit(self, token=None, data=None, **extra):
        return self.phone.post(reverse("restaurant:call_in", args=[token or self.token]), data if data is not None else {"number": SARA}, **extra)

    def call(self, phone=SARA, entity=None, minutes=0, status=CallStatus.NEW, **extra):
        """A call as the receiver leaves it, ``minutes`` old."""

        found = callcentre.find_caller(phone)
        return IncomingCall.objects.create(entity=entity or self.main, phone=phone, customer=found, status=status,
                                           received_at=timezone.now() - timedelta(minutes=minutes), **extra)

    def feed(self, user=None, entity=None, lang="ar"):
        self.work_in(entity or self.main, user or self.cashier)
        return self.client.get(reverse("restaurant:call_feed"), {"lang": lang})

    def choose(self, call, action, user=None, entity=None, ajax=True, **extra):
        self.work_in(entity or self.main, user or self.cashier)
        return self.client.post(reverse("restaurant:call_act", args=[call.pk]), {"lang": "ar", "action": action, **extra},
                                **({"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"} if ajax else {}))

    def paid_order(self):
        """Sara's paid delivery of one burger: her last paid order, for the card."""

        order = callcentre.open_delivery(self.owner, customer=self.sara, address=self.home)
        services.add_item(order, self.burger, self.owner, 1, options=[self.medium.pk])
        services.send_to_kitchen(order, self.owner)
        return order, self.pay(order)


# --- the receiver ---------------------------------------------------------------------------------------------------------------

class ReceiverTests(CallerSetup):
    def test_a_valid_token_makes_a_call_with_a_latin_number_and_the_customer(self):
        response = self.hit(data={"number": "+٢٠ ١٠٠ ١٢٣ ٤٥٦٧"})
        self.assertEqual((response.status_code, response.json()), (200, {"ok": True}))
        call = IncomingCall.objects.get()
        self.assertEqual((call.phone, call.entity, call.status, call.customer), ("+201001234567", self.main, CallStatus.NEW, self.sara))
        self.assertIsNone(call.handled_by)
        self.assertLess(abs(call.received_at - timezone.now()), timedelta(seconds=5))

    def test_every_spelling_of_the_number_finds_sara(self):
        from .tests_callcentre import SPELLINGS

        for spelling in SPELLINGS:
            with self.subTest(spelling=spelling):
                self.assertEqual(callcentre.find_caller(caller.extract_phone(spelling)), self.sara)

    def test_an_unknown_number_is_a_call_with_no_customer_and_the_walk_in_is_never_one(self):
        self.hit(data={"number": "01555555555"})
        self.assertIsNone(IncomingCall.objects.get().customer)

    def test_the_answer_says_nothing_about_the_customer(self):
        response = self.hit()
        self.assertEqual(response.content, b'{"ok": true}')
        for word in ("سارة", "C-SARA", "customer", SARA, "شارع"):
            self.assertNotContains(response, word)

    def test_a_branchs_token_makes_the_call_in_that_branch(self):
        self.hit(self.b_token)
        self.assertEqual(IncomingCall.objects.get().entity, self.branch)

    def test_a_wrong_token_is_a_404_and_makes_nothing(self):
        self.assertEqual(self.hit("not-a-token").status_code, 404)
        self.assertEqual(self.hit(self.token[:-1] + ("A" if self.token[-1] != "A" else "B")).status_code, 404)
        self.assertFalse(IncomingCall.objects.exists())

    def test_a_rotated_token_kills_the_old_address_and_the_new_one_works(self):
        _, fresh = caller.issue(self.main, self.owner)
        self.assertEqual(self.hit(self.token).status_code, 404)
        self.assertEqual(self.hit(fresh).status_code, 200)
        self.assertEqual(CallerLine.objects.filter(entity=self.main).count(), 1)

    def test_a_switched_off_line_is_a_404_until_it_is_made_again(self):
        caller.switch_off(self.main, self.owner)
        self.assertEqual(self.hit().status_code, 404)
        self.assertFalse(IncomingCall.objects.exists())
        _, fresh = caller.issue(self.main, self.owner)
        self.assertEqual(self.hit(fresh).status_code, 200)

    def test_a_number_under_seven_digits_or_no_number_is_a_400(self):
        for body in ({"number": "12345"}, {"number": "abc"}, {"number": ""}, {}, {"other": SARA}):
            with self.subTest(body=body):
                self.assertEqual(self.hit(data=body).status_code, 400)
        self.assertEqual(self.hit(data="", content_type="text/plain").status_code, 400)
        self.assertFalse(IncomingCall.objects.exists())

    def test_a_get_is_refused(self):
        self.assertEqual(self.phone.get(reverse("restaurant:call_in", args=[self.token])).status_code, 405)

    def test_the_same_number_within_sixty_seconds_is_one_call(self):
        self.assertEqual(self.hit().status_code, 200)
        self.assertEqual(IncomingCall.objects.count(), 1)
        self.assertEqual(self.hit(data={"number": "+20 100 123 4567"}).json(), {"ok": True})  # another spelling is another string: two rows by design
        self.assertEqual(IncomingCall.objects.count(), 2)
        IncomingCall.objects.all().delete()
        for _ in range(3):
            self.assertEqual(self.hit().json(), {"ok": True})
        self.assertEqual(IncomingCall.objects.count(), 1)

    def test_the_same_number_after_sixty_seconds_is_a_new_call_and_another_number_is_another_call(self):
        self.hit()
        IncomingCall.objects.update(received_at=timezone.now() - timedelta(seconds=61))
        self.hit()
        self.assertEqual(IncomingCall.objects.count(), 2)
        self.hit(data={"number": "01099999999"})
        self.assertEqual(IncomingCall.objects.count(), 3)

    def test_the_same_number_in_another_branch_is_its_own_call(self):
        self.hit()
        self.hit(self.b_token)
        self.assertEqual(IncomingCall.objects.count(), 2)

    def test_a_line_takes_thirty_requests_a_minute(self):
        with mock.patch("restaurant.caller.time") as clock:
            clock.time.return_value = 1_000_000
            codes = [self.hit(data={"number": f"0100{index:07d}"}).status_code for index in range(1, 32)]
            self.assertEqual(codes[:30], [200] * 30)
            self.assertEqual(codes[30], 429)
            self.assertEqual(IncomingCall.objects.count(), 30)
            self.assertEqual(self.hit(self.b_token).status_code, 200)  # another line has its own count
            clock.time.return_value = 1_000_060
            self.assertEqual(self.hit(data={"number": "01000000099"}).status_code, 200)  # the next minute

    def test_json_form_and_raw_text_bodies(self):
        self.assertEqual(self.hit(data='{"number": "01001234567"}', content_type="application/json").status_code, 200)
        IncomingCall.objects.all().delete()
        self.assertEqual(self.hit(data={"number": "01001234567"}).status_code, 200)
        IncomingCall.objects.all().delete()
        self.assertEqual(self.hit(data="Incoming call from +20 100 123 4567", content_type="text/plain").status_code, 200)
        self.assertEqual(IncomingCall.objects.get().phone, "+201001234567")
        IncomingCall.objects.all().delete()
        self.assertEqual(self.hit(data='{"number": 201001234567}', content_type="application/json").status_code, 200)
        self.assertEqual(IncomingCall.objects.get().customer, self.sara)
        IncomingCall.objects.all().delete()
        self.assertEqual(self.hit(data="[call_number]", content_type="text/plain").status_code, 400)  # the macro's text was not filled in

    def test_a_huge_body_is_refused_not_read(self):
        self.assertEqual(self.hit(data="1" * 5000, content_type="text/plain").status_code, 400)

    @override_settings(DEMO_MODE=True)
    def test_a_showcase_answers_404(self):
        self.assertEqual(self.hit().status_code, 404)
        self.assertFalse(IncomingCall.objects.exists())

    def test_a_closed_module_answers_404(self):
        with mock.patch("restaurant.views_caller.closed_module", return_value="tables_orders"):
            self.assertEqual(self.hit().status_code, 404)

    def test_the_receiver_needs_no_csrf_token_and_no_login(self):
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(strict.post(reverse("restaurant:call_in", args=[self.token]), {"number": SARA}).status_code, 200)
        self.assertEqual(IncomingCall.objects.count(), 1)


class TokenStorageTests(CallerSetup):
    def test_only_the_hash_is_kept_and_it_matches_the_token(self):
        self.assertEqual(self.line.token_hash, caller.hash_token(self.token))
        self.assertEqual(len(self.line.token_hash), 64)
        self.assertNotIn(self.token, self.line.token_hash)
        self.assertGreaterEqual(len(self.token), 32)
        self.assertNotEqual(self.token, self.b_token)

    def test_the_token_is_in_no_audit_row(self):
        rows = " ".join(str(row.after_data) + str(row.before_data) for row in AuditLog.objects.filter(action__startswith="caller_line"))
        self.assertIn("caller_line_issue", AuditLog.objects.values_list("action", flat=True))
        self.assertNotIn(self.token, rows)
        self.assertNotIn(self.line.token_hash, rows)

    def test_one_line_per_branch_in_the_database_and_the_entity_is_never_empty(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            CallerLine.objects.create(entity=self.main, token_hash="x" * 64)
        CallerLine.objects.filter(entity=self.main).delete()
        self.assertEqual(CallerLine.objects.create(token_hash="z" * 64).entity, self.main)

    def test_a_call_keeps_its_customer(self):
        call = self.call()
        with self.assertRaises(ProtectedError), transaction.atomic():
            self.sara.delete()
        self.assertEqual(IncomingCall.objects.get(pk=call.pk).customer, self.sara)


# --- who may reach what ---------------------------------------------------------------------------------------------------------------

class AccessTests(CallerSetup):
    def test_anonymous_can_post_the_receiver_and_cannot_reach_anything_else(self):
        call = self.call()
        self.assertEqual(self.hit().status_code, 200)
        login = reverse("login")
        for name, args in (("restaurant:call_feed", []), ("restaurant:calls", []), ("restaurant:calls_setup", [])):
            with self.subTest(route=name):
                response = self.phone.get(reverse(name, args=args))
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response["Location"].startswith(login))
        for name, args in (("restaurant:call_act", [call.pk]), ("restaurant:calls_setup", [])):
            with self.subTest(post=name):
                response = self.phone.post(reverse(name, args=args), {"action": "dismiss"})
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response["Location"].startswith(login))
        self.assertEqual(IncomingCall.objects.get(pk=call.pk).status, CallStatus.NEW)

    def test_someone_who_does_not_take_orders_is_refused_everywhere(self):
        call = self.call()
        self.work_in(self.main, self.keeper)
        self.assertEqual(self.client.get(reverse("restaurant:call_feed")).status_code, 403)
        self.assertEqual(self.client.get(reverse("restaurant:calls")).status_code, 403)
        self.assertEqual(self.choose(call, "dismiss", user=self.keeper).status_code, 403)
        self.assertEqual(IncomingCall.objects.get(pk=call.pk).status, CallStatus.NEW)

    def test_a_waiter_who_takes_orders_may_use_the_feed_and_the_choice(self):
        call = self.call()
        self.assertEqual(self.feed(self.waiter_user).status_code, 200)
        self.assertEqual(self.choose(call, "inquiry", user=self.waiter_user).status_code, 200)

    def test_the_choice_is_csrf_protected(self):
        call = self.call()
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.cashier)
        response = strict.post(reverse("restaurant:call_act", args=[call.pk]), {"action": "dismiss"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(IncomingCall.objects.get(pk=call.pk).status, CallStatus.NEW)
        token = strict.get(reverse("restaurant:calls")).cookies["csrftoken"].value
        ok = strict.post(reverse("restaurant:call_act", args=[call.pk]), {"action": "dismiss", "csrfmiddlewaretoken": token})
        self.assertEqual(ok.status_code, 302)
        call.refresh_from_db()
        self.assertEqual(call.status, CallStatus.DISMISSED)


# --- the feed ----------------------------------------------------------------------------------------------------------------------

class FeedTests(CallerSetup):
    def test_only_new_calls_of_the_last_fifteen_minutes_of_the_working_branch(self):
        live = self.call(minutes=2)
        self.call(minutes=20)  # missed: in the list, not a live card
        self.call(minutes=1, status=CallStatus.DISMISSED, handled_by=self.cashier)
        self.call(minutes=1, entity=self.branch)
        rows = self.feed().json()["calls"]
        self.assertEqual([row["id"] for row in rows], [live.pk])
        self.assertEqual([row["id"] for row in self.feed(entity=self.branch).json()["calls"]], [IncomingCall.objects.get(entity=self.branch).pk])

    def test_a_known_caller_shows_the_name_the_last_paid_order_and_the_default_address_and_nothing_else(self):
        order, invoice = self.paid_order()
        call = self.call()
        row = self.feed().json()["calls"][0]
        self.assertEqual(set(row), set(LIVE))
        self.assertEqual((row["id"], row["phone"], row["name"]), (call.pk, SARA, "سارة أحمد"))
        self.assertEqual(row["last_order"], {"number": order.number, "date": timezone.localtime(order.opened_at).strftime("%Y-%m-%d"), "total": f"{invoice.total_amount:,.2f}"})
        self.assertEqual(row["address"], "12 شارع النصر, المعادي, جنب الصيدلية")
        self.assertEqual(row["act_url"], reverse("restaurant:call_act", args=[call.pk]))
        self.assertEqual(set(row["go"]), {"delivery", "repeat", "takeaway", "reservation"})
        self.assertIn(f"phone={SARA}", row["go"]["delivery"])
        self.assertEqual(row["go"]["delivery"], row["go"]["repeat"])
        self.assertEqual(row["go"]["takeaway"], f"{reverse('restaurant:counter')}?lang=ar&call={call.pk}")
        self.assertTrue(row["go"]["reservation"].startswith(reverse("restaurant:reservations")))
        text = self.feed().content.decode()
        for word in ("balance", "رصيد", "ledger"):
            self.assertNotIn(word, text)

    def test_an_unknown_caller_has_no_name_order_or_address(self):
        self.call(phone="01555555555")
        row = self.feed().json()["calls"][0]
        self.assertEqual((row["name"], row["last_order"], row["address"]), (None, None, None))

    def test_a_plus_in_the_number_survives_the_call_screen_address(self):
        self.call(phone="+201001234567")
        go = self.feed().json()["calls"][0]["go"]["delivery"]
        self.assertIn("phone=%2B201001234567", go)
        self.work_in(self.main, self.cashier)
        page = self.client.get(go)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "سارة أحمد")

    def test_the_oldest_call_comes_first_and_the_feed_is_not_cached(self):
        newer, older = self.call(minutes=1), self.call(phone="01066666666", minutes=5)
        response = self.feed()
        self.assertEqual([row["id"] for row in response.json()["calls"]], [older.pk, newer.pk])
        self.assertIn("no-store", response["Cache-Control"])


# --- the choice -----------------------------------------------------------------------------------------------------------------------

class ChoiceTests(CallerSetup):
    def test_each_button_sets_the_status_and_who_chose(self):
        expected = {"delivery": CallStatus.DELIVERY, "repeat": CallStatus.DELIVERY, "takeaway": CallStatus.TAKEAWAY, "reservation": CallStatus.RESERVATION,
                    "inquiry": CallStatus.INQUIRY, "dismiss": CallStatus.DISMISSED}
        for action, status in expected.items():
            with self.subTest(action=action):
                call = self.call()
                response = self.choose(call, action)
                self.assertEqual((response.status_code, response.json()["ok"], response.json()["status"]), (200, True, status))
                call.refresh_from_db()
                self.assertEqual((call.status, call.handled_by), (status, self.cashier))
                self.assertLess(abs(call.handled_at - timezone.now()), timedelta(seconds=5))
                self.assertEqual(call.order_id, None)

    def test_where_each_choice_leads(self):
        urls = {}
        for action in ("delivery", "takeaway", "reservation", "inquiry", "dismiss"):
            urls[action] = self.choose(self.call(), action).json()["go"]
        self.assertTrue(urls["delivery"].startswith(reverse("restaurant:call")) and f"phone={SARA}" in urls["delivery"])
        self.assertTrue(urls["takeaway"].startswith(reverse("restaurant:counter")) and "call=" in urls["takeaway"])
        self.assertTrue(urls["reservation"].startswith(reverse("restaurant:reservations")))
        self.assertEqual((urls["inquiry"], urls["dismiss"]), ("", ""))
        for action in ("delivery", "takeaway", "reservation"):
            self.assertEqual(self.client.get(urls[action]).status_code, 200)

    def test_the_second_cashier_gets_a_409_naming_the_first(self):
        call = self.call()
        self.choose(call, "delivery", user=self.cashier)
        response = self.choose(call, "takeaway", user=self.cashier2)
        self.assertEqual(response.status_code, 409)
        body = response.json()
        self.assertFalse(body["ok"])
        self.assertEqual((body["status"], body["handled_by"]), (CallStatus.DELIVERY, self.cashier.get_username()))
        self.assertIn(self.cashier.get_username(), body["message"])
        call.refresh_from_db()
        self.assertEqual((call.status, call.handled_by), (CallStatus.DELIVERY, self.cashier))

    def test_the_409_message_is_in_english_on_request(self):
        call = self.call()
        self.choose(call, "dismiss")
        self.work_in(self.main, self.cashier2)
        response = self.client.post(reverse("restaurant:call_act", args=[call.pk]), {"lang": "en", "action": "delivery"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 409)
        self.assertIn("already took this call", response.json()["message"])

    def test_a_double_tap_by_the_same_cashier_is_the_same_answer_but_another_choice_is_refused(self):
        call = self.call()
        first = self.choose(call, "delivery").json()
        again = self.choose(call, "delivery")
        self.assertEqual((again.status_code, again.json()["go"]), (200, first["go"]))
        self.assertEqual(self.choose(call, "takeaway").status_code, 409)

    def test_another_branchs_call_is_a_404(self):
        other = self.call(entity=self.branch)
        self.assertEqual(self.choose(other, "dismiss").status_code, 404)
        other.refresh_from_db()
        self.assertEqual((other.status, other.handled_by), (CallStatus.NEW, None))

    def test_a_bad_action_is_a_400_and_a_get_is_refused(self):
        call = self.call()
        self.assertEqual(self.choose(call, "pay").status_code, 400)
        self.work_in(self.main, self.cashier)
        self.assertEqual(self.client.get(reverse("restaurant:call_act", args=[call.pk])).status_code, 405)
        self.assertEqual(IncomingCall.objects.get(pk=call.pk).status, CallStatus.NEW)

    def test_a_plain_post_redirects_with_a_message_and_a_taken_call_says_who(self):
        call = self.call()
        response = self.choose(call, "reservation", ajax=False, next=reverse("restaurant:calls"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("restaurant:reservations")))
        taken = self.choose(call, "dismiss", user=self.cashier2, ajax=False, next=f"{reverse('restaurant:calls')}?lang=ar&show=open")
        self.assertEqual(taken.status_code, 302)
        self.assertTrue(taken["Location"].startswith(reverse("restaurant:calls")))
        page = self.client.get(taken["Location"])
        self.assertContains(page, self.cashier.get_username())
        outside = self.choose(self.call(phone="01044444444"), "inquiry", ajax=False, next="https://evil.example/")
        self.assertTrue(outside["Location"].startswith(reverse("restaurant:calls")))

    def test_a_choice_is_audited_and_posts_nothing(self):
        before = self.money()
        call = self.call()
        self.choose(call, "delivery")
        self.assertEqual(self.money(), before)
        row = AuditLog.objects.get(action="call_choice")
        self.assertEqual((row.actor, row.object_id, row.after_data["status"]), (self.cashier, str(call.pk), CallStatus.DELIVERY))
        self.assertFalse(Order.objects.filter(incoming_calls__isnull=False).exists())


# --- the list and the links ------------------------------------------------------------------------------------------------------------

class ListTests(CallerSetup):
    def page(self, user=None, entity=None, **query):
        self.work_in(entity or self.main, user or self.cashier)
        return self.client.get(reverse("restaurant:calls"), {"lang": "ar", **query})

    def test_the_default_filter_is_the_unhandled_ones_and_the_old_ones_are_missed(self):
        waiting, missed = self.call(minutes=3), self.call(phone="01077777777", minutes=40)
        handled = self.call(phone="01088888888", minutes=2, status=CallStatus.DISMISSED, handled_by=self.cashier)
        self.call(phone="01099999999", entity=self.branch)
        page = self.page()
        self.assertContains(page, f'data-call-row="{waiting.pk}"')
        self.assertContains(page, f'data-call-row="{missed.pk}"')
        self.assertNotContains(page, f'data-call-row="{handled.pk}"')
        self.assertNotContains(page, "01099999999")
        self.assertEqual(len(re.findall(r"data-call-missed", page.content.decode())), 1)
        self.assertContains(page, "متردش عليها")
        self.assertContains(page, "مستنية")

    def test_all_shows_the_handled_ones_with_who_and_no_buttons_but_not_older_than_three_days(self):
        handled = self.call(minutes=2, status=CallStatus.INQUIRY, handled_by=self.cashier)
        self.call(phone="01011111111", minutes=60 * 24 * 4)
        page = self.page(show="all")
        self.assertContains(page, f'data-call-row="{handled.pk}"')
        self.assertContains(page, self.cashier.get_username())
        self.assertNotContains(page, "01011111111")
        row = re.search(rf'<tr data-call-row="{handled.pk}".*?</tr>', page.content.decode(), re.S).group(0)
        self.assertNotIn("data-call-choice", row)

    def test_a_row_has_the_same_buttons_and_they_work_without_javascript(self):
        call = self.call()
        page = self.page()
        for action in ("delivery", "takeaway", "reservation", "inquiry", "dismiss"):
            self.assertContains(page, f'data-call-choice="{action}"')
        self.assertContains(page, reverse("restaurant:call_act", args=[call.pk]))
        response = self.choose(call, "dismiss", ajax=False, next=reverse("restaurant:calls"))
        self.assertEqual(response.status_code, 302)
        self.assertNotContains(self.page(), f'data-call-row="{call.pk}"')

    def test_english_and_the_empty_list(self):
        page = self.page(lang="en")
        self.assertContains(page, "No calls here.")
        self.assertContains(page, 'dir="ltr"')

    def test_the_board_and_the_counter_link_to_it_and_carry_the_cards(self):
        self.work_in(self.main, self.cashier)
        for name in ("restaurant:board", "restaurant:counter", "restaurant:call"):
            with self.subTest(screen=name):
                page = self.client.get(reverse(name), {"lang": "ar"})
                self.assertContains(page, "data-call-stack")
                self.assertContains(page, "hesba/js/restaurant_calls.js?v=caller-1")
                self.assertContains(page, 'role="alert"')
        board = self.client.get(reverse("restaurant:board"))
        self.assertContains(board, f'href="{reverse("restaurant:calls")}?lang=ar" data-calls-link')
        self.assertContains(self.client.get(reverse("restaurant:counter")), "data-calls-link")

    def test_someone_who_only_reads_the_board_gets_no_cards_and_no_polling(self):
        self.work_in(self.main, self.accountant)
        board = self.client.get(reverse("restaurant:board"))
        self.assertEqual(board.status_code, 200)
        self.assertNotContains(board, "data-call-stack")
        self.assertNotContains(board, "restaurant_calls.js")
        self.assertNotContains(board, "data-calls-link")

    def test_the_card_template_is_arabic_and_english_and_every_button_is_there(self):
        self.work_in(self.main, self.cashier)
        ar = self.client.get(reverse("restaurant:counter"), {"lang": "ar"}).content.decode()
        for word in ("دليفري", "تيك أواي", "حجز", "استفسار", "تجاهل", "كرر آخر طلب", "مكالمة داخلة"):
            self.assertIn(word, ar)
        en = self.client.get(reverse("restaurant:counter"), {"lang": "en"}).content.decode()
        for word in ("Delivery", "Takeaway", "Reservation", "Inquiry", "Dismiss", "Repeat last order", "Incoming call"):
            self.assertIn(word, en)
        for action in ("delivery", "takeaway", "reservation", "inquiry", "repeat", "dismiss"):
            self.assertIn(f'data-call-choice="{action}"', ar)

    def test_the_counter_shows_the_caller_and_changes_nothing_else(self):
        call = self.call()
        self.work_in(self.main, self.cashier)
        page = self.client.get(reverse("restaurant:counter"), {"lang": "ar", "call": call.pk})
        self.assertContains(page, "data-counter-caller")
        self.assertContains(page, "سارة أحمد")
        self.assertContains(page, SARA)
        other = self.call(entity=self.branch)
        self.assertNotContains(self.client.get(reverse("restaurant:counter"), {"call": other.pk}), "data-counter-caller")
        self.assertNotContains(self.client.get(reverse("restaurant:counter"), {"call": "x"}), "data-counter-caller")
        self.assertNotContains(self.client.get(reverse("restaurant:counter")), "data-counter-caller")


# --- the set-up ---------------------------------------------------------------------------------------------------------------------

class SetupTests(CallerSetup):
    url = property(lambda self: reverse("restaurant:calls_setup"))

    def make(self, user=None, lang="ar"):
        self.work_in(self.main, user or self.owner)
        return self.client.post(self.url, {"lang": lang, "action": "issue"}, follow=True)

    def shown(self, page):
        found = re.search(r'data-caller-url[^>]*value="([^"]+)"|value="([^"]+)"[^>]*data-caller-url', page.content.decode())
        return (found.group(1) or found.group(2)) if found else None

    def test_who_may_see_and_who_may_change(self):
        self.work_in(self.main, self.keeper)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.work_in(self.main, self.cashier)
        seen = self.client.get(self.url)
        self.assertEqual(seen.status_code, 200)
        self.assertContains(seen, "data-calls-view-only")
        self.assertNotContains(seen, "data-caller-issue")
        for action in ("issue", "off", "test"):
            with self.subTest(action=action):
                self.assertEqual(self.client.post(self.url, {"action": action, "number": SARA}).status_code, 403)
        self.assertEqual(IncomingCall.objects.count(), 0)
        self.work_in(self.main, self.owner)
        self.assertContains(self.client.get(self.url), "data-caller-issue")

    def test_the_address_is_shown_once_and_only_its_hash_is_kept(self):
        CallerLine.objects.all().delete()
        page = self.make()
        self.assertContains(page, "data-caller-url-box")
        full = self.shown(page)
        self.assertRegex(full, r"^http://testserver/restaurant/calls/in/[A-Za-z0-9_-]{32,}/$")
        token = full.rstrip("/").rsplit("/", 1)[1]
        line = CallerLine.objects.get(entity=self.main)
        self.assertEqual((line.token_hash, line.active), (caller.hash_token(token), True))
        self.assertNotIn(token, str(vars(line)))
        self.assertEqual(self.phone.post(full, {"number": SARA}).status_code, 200)
        again = self.client.get(self.url)
        self.assertNotContains(again, "data-caller-url-box")
        self.assertNotContains(again, token)
        self.assertNotIn(token, str(dict(self.client.session)))
        self.assertContains(again, 'data-line-state="on"')

    def test_rotating_kills_the_old_address(self):
        old = self.shown(self.make())
        new = self.shown(self.make())
        self.assertNotEqual(old, new)
        self.assertEqual(self.phone.post(old, {"number": SARA}).status_code, 404)
        self.assertEqual(self.phone.post(new, {"number": SARA}).status_code, 200)
        self.assertEqual(CallerLine.objects.filter(entity=self.main).count(), 1)

    def test_switching_off_stops_the_phone_and_says_so(self):
        full = self.shown(self.make())
        self.work_in(self.main, self.owner)
        page = self.client.post(self.url, {"lang": "ar", "action": "off"}, follow=True)
        self.assertContains(page, 'data-line-state="off"')
        self.assertEqual(self.phone.post(full, {"number": SARA}).status_code, 404)
        self.assertNotContains(page, "data-caller-off")

    def test_the_steps_for_macrodroid_in_both_languages_and_the_copy_button(self):
        ar = self.make()
        text = ar.content.decode()
        for word in ("MacroDroid", "Incoming Call", "HTTP Request", "POST", "number", "Call number", "[call_number]", "Play", "الرابط"):
            self.assertIn(word, text)
        self.assertEqual(len(re.findall(r"<li>", re.search(r"data-caller-steps.*?</ol>", text, re.S).group(0))), 8)
        self.assertContains(ar, "data-copy-target")
        self.work_in(self.main, self.owner)
        en = self.client.get(self.url, {"lang": "en"})
        for word in ("MacroDroid", "Add Macro", "Any Number", "Connectivity", "the address above"):
            self.assertContains(en, word)

    def test_the_qr_and_its_script_are_on_the_page_that_shows_the_address_and_never_again(self):
        CallerLine.objects.all().delete()
        page = self.make()
        full = self.shown(page)
        text = page.content.decode()
        self.assertContains(page, "data-caller-qr")
        self.assertRegex(text, r'data-qr-text="' + re.escape(full) + r'"[^>]*role="img"[^>]*aria-label="[^"]+"')
        self.assertContains(page, "hesba/vendor/qrcode/qrcode-1.4.4.js")
        self.assertContains(page, "createSvgTag")
        again = self.client.get(self.url)
        for marker in ("data-caller-qr", "data-qr-text", "qrcode-1.4.4.js", "createSvgTag"):
            with self.subTest(marker=marker):
                self.assertNotContains(again, marker)
        self.assertNotContains(again, full.rstrip("/").rsplit("/", 1)[1])

    def test_the_hesba_app_comes_first_and_macrodroid_stays_as_the_other_way(self):
        ar = self.make()
        text = ar.content.decode()
        for word in ("تطبيق حسبة للمكالمات", "اطلب التطبيق من فريق حسبة", "اعمل مسح للكود", "طريقة تانية: MacroDroid"):
            self.assertIn(word, text)
        self.assertLess(text.index("data-caller-app-steps"), text.index("data-caller-steps"))
        self.assertEqual(len(re.findall(r"<li>", re.search(r"data-caller-app-steps.*?</ol>", text, re.S).group(0))), 4)
        self.work_in(self.main, self.owner)
        en = self.client.get(self.url, {"lang": "en"})
        for word in ("Hesba Calls app", "Ask the Hesba team for the app", "scan the code", "The other way: MacroDroid"):
            self.assertContains(en, word)

    def test_the_test_call_makes_a_card_for_the_branch_and_works_on_a_showcase_too(self):
        self.work_in(self.main, self.owner)
        response = self.client.post(self.url, {"lang": "ar", "action": "test", "number": "٠١٠٠١٢٣٤٥٦٧"}, follow=True)
        self.assertContains(response, SARA)
        call = IncomingCall.objects.get()
        self.assertEqual((call.entity, call.phone, call.status, call.customer), (self.main, SARA, CallStatus.NEW, self.sara))
        self.assertEqual([row["phone"] for row in self.feed(self.owner).json()["calls"]], [SARA])
        self.client.post(self.url, {"lang": "ar", "action": "test", "number": SARA})
        self.assertEqual(IncomingCall.objects.count(), 2)  # a test is never collapsed
        with override_settings(DEMO_MODE=True):
            self.assertEqual(self.hit().status_code, 404)  # the real receiver stays shut on a showcase...
            self.work_in(self.main, self.owner)
            self.client.post(self.url, {"lang": "ar", "action": "test", "number": "01234567890"})
        self.assertEqual(IncomingCall.objects.filter(phone="01234567890").count(), 1)  # ...and the button still works

    def test_a_short_test_number_makes_nothing(self):
        self.work_in(self.main, self.owner)
        page = self.client.post(self.url, {"lang": "ar", "action": "test", "number": "123"}, follow=True)
        self.assertContains(page, "اكتب رقم موبايل")
        self.assertFalse(IncomingCall.objects.exists())

    def test_across_the_group_each_branch_has_its_own_line(self):
        self.work_in(None, self.owner)
        page = self.client.get(self.url)
        self.assertContains(page, f'data-caller-line="{self.main.code}"')
        self.assertContains(page, f'data-caller-line="{self.branch.code}"')
        self.assertEqual(self.client.post(self.url, {"action": "issue"}, follow=True).status_code, 200)  # no branch named: nothing is made
        old = self.b_token
        self.client.post(self.url, {"lang": "ar", "action": "issue", "entity": self.branch.pk})
        self.assertEqual(self.hit(old).status_code, 404)
        self.assertEqual(self.hit(self.token).status_code, 200)  # the main branch's address is untouched
