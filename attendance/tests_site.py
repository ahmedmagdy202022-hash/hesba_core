"""HG-150: clocking in from the site with the phone's own lock (WebAuthn), its location and, if asked, a selfie.

The phone is a small software authenticator (an EC P-256 key, "none" attestation) that signs exactly as a real phone
does, so the real verification runs: nothing about the signature is mocked.
"""

import base64
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from unittest import mock
from decimal import Decimal as D

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from attachments.models import Attachment
from audit.models import AuditLog
from hesba_testing.factories import make_customer
from permissions.models import RoleCode
from projects import payroll_share
from projects import services as projects
from projects.tests_contract import person
from reports.tests_dashboard import prepared_client
from staff.models import Employee

from . import map_link, services, site
from .models import AttendanceDay, DayStatus, PhoneKey, ProjectSite, PunchKind, PunchReview, SitePunch, SiteSettings

MODULES = "customers,suppliers,items_services,sales_operations,purchases,cashboxes,reports,inventory,expenses,projects,employees_technicians"
#: The project's site, and points about 100 m and about 1.1 km from it.
SITE = (D("30.044420"), D("31.235712"))
NEAR = ("30.045300", "31.235712")
FAR = ("30.054420", "31.235712")
#: The smallest real JPEG: what the phone sends after shrinking the selfie.
JPEG = (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xdb\x00C\x00" + bytes(range(1, 65))
        + b"\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x14\x00\x01" + b"\x00" * 15 + b"\x03"
        + b"\xff\xc4\x00\x14\x10\x01" + b"\x00" * 16 + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x37\xff\xd9")


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Phone:
    """A software authenticator: what a phone's platform authenticator signs, byte for byte."""

    def __init__(self, rp_id="testserver", origin="http://testserver"):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(32)
        self.rp_id, self.origin, self.count = rp_id, origin, 0

    def _client_data(self, kind, challenge, origin=None):
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin or self.origin, "crossOrigin": False}).encode()

    def _flags(self, verified=True, attested=False):
        return 0x01 | (0x04 if verified else 0) | (0x40 if attested else 0)

    def register(self, options, verified=True):
        numbers = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")})
        auth = (hashlib.sha256(self.rp_id.encode()).digest() + bytes([self._flags(verified, attested=True)]) + self.count.to_bytes(4, "big")
                + bytes(16) + len(self.credential_id).to_bytes(2, "big") + self.credential_id + cose)
        client = self._client_data("webauthn.create", options["challenge"])
        return json.dumps({"id": b64(self.credential_id), "rawId": b64(self.credential_id), "type": "public-key",
                           "response": {"clientDataJSON": b64(client), "attestationObject": b64(cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth}))},
                           "clientExtensionResults": {}})

    def sign(self, options, verified=True, origin=None, credential_id=None):
        self.count += 1
        auth = hashlib.sha256(self.rp_id.encode()).digest() + bytes([self._flags(verified)]) + self.count.to_bytes(4, "big")
        client = self._client_data("webauthn.get", options["challenge"], origin)
        signature = self.key.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        raw_id = credential_id or self.credential_id
        return json.dumps({"id": b64(raw_id), "rawId": b64(raw_id), "type": "public-key",
                           "response": {"clientDataJSON": b64(client), "authenticatorData": b64(auth), "signature": b64(signature), "userHandle": None},
                           "clientExtensionResults": {}})


class SiteSetup(TestCase):
    def setUp(self):
        prepared_client(activity="contracting", sub_activity="general", modules=MODULES)
        self.owner = person(RoleCode.OWNER, "sa_owner")
        self.engineer = person(RoleCode.SITE_ENGINEER, "sa_engineer")
        self.other_user = person(RoleCode.SITE_ENGINEER, "sa_other")
        customer = make_customer(customer_code="C-SA", name="عميل")
        self.tower = projects.save_project({"name": "البرج", "customer": customer}, self.owner)
        self.ali = Employee.objects.create(code="E1", name="علي المهندس", user=self.engineer)
        self.omar = Employee.objects.create(code="E2", name="عمر المشرف", user=self.other_user)
        today = timezone.localdate()
        for employee in (self.ali, self.omar):
            payroll_share.assign(employee, self.tower, today - timedelta(days=3), self.owner)
        site.save_project_site(self.tower, {"latitude": str(SITE[0]), "longitude": str(SITE[1]), "radius_m": "200"}, self.owner)
        self.phone = Phone()

    def login(self, user):
        self.client.force_login(user)

    def options(self, name):
        response = self.client.post(reverse(f"attendance:{name}"))
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["options"]

    def register(self, phone=None):
        phone = phone or self.phone
        options = self.options("phone_options")
        return self.client.post(reverse("attendance:phone_register"), {"credential": phone.register(options)})

    def punch(self, point=NEAR, accuracy="20", selfie=None, phone=None, **sign):
        phone = phone or self.phone
        options = self.options("punch_options")
        data = {"credential": phone.sign(options, **sign), "latitude": point[0], "longitude": point[1], "accuracy": accuracy}
        if selfie is not None:
            data["selfie"] = selfie
        return self.client.post(reverse("attendance:punch"), data)


class RegistrationTests(SiteSetup):
    def test_a_phone_registers_once_and_its_key_is_kept(self):
        self.login(self.engineer)
        response = self.register()
        self.assertEqual(response.status_code, 200, response.content)
        key = PhoneKey.objects.get(employee=self.ali)
        self.assertEqual(unb64(key.credential_id), self.phone.credential_id)
        self.assertTrue(AuditLog.objects.filter(action="phone_registered", object_id=str(key.pk)).exists())
        # a second phone is refused until the manager removes the first
        response = self.client.post(reverse("attendance:phone_options"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("المدير", response.json()["error"])

    def test_a_phone_that_did_not_verify_its_owner_is_refused(self):
        self.login(self.engineer)
        options = self.options("phone_options")
        response = self.client.post(reverse("attendance:phone_register"), {"credential": self.phone.register(options, verified=False)})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(PhoneKey.objects.exists())

    def test_the_registration_challenge_is_used_once(self):
        self.login(self.engineer)
        options = self.options("phone_options")
        credential = self.phone.register(options)
        PhoneKey.objects.all().delete()
        self.assertEqual(self.client.post(reverse("attendance:phone_register"), {"credential": credential}).status_code, 200)
        PhoneKey.objects.all().delete()
        self.assertEqual(self.client.post(reverse("attendance:phone_register"), {"credential": credential}).status_code, 400)

    def test_a_login_with_no_employee_cannot_register(self):
        self.login(self.owner)
        self.assertEqual(self.client.post(reverse("attendance:phone_options")).status_code, 403)

    def test_the_manager_removes_a_phone_and_a_new_one_can_register(self):
        self.login(self.engineer)
        self.register()
        key = PhoneKey.objects.get()
        self.login(self.owner)
        response = self.client.post(reverse("attendance:site"), {"action": "remove_phone", "phone": key.pk})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(PhoneKey.objects.exists())
        self.login(self.engineer)
        self.assertEqual(self.register(Phone()).status_code, 200)

    def test_an_employee_cannot_remove_a_phone(self):
        self.login(self.engineer)
        self.register()
        with self.assertRaises(PermissionDenied):
            site.remove_phone(PhoneKey.objects.get(), self.engineer)


class PunchTests(SiteSetup):
    def setUp(self):
        super().setUp()
        self.login(self.engineer)
        self.assertEqual(self.register().status_code, 200)

    def test_a_punch_on_site_records_the_day_with_the_servers_time(self):
        response = self.punch()
        self.assertEqual(response.status_code, 200, response.content)
        row = SitePunch.objects.get()
        day = AttendanceDay.objects.get(employee=self.ali, date=timezone.localdate())
        self.assertEqual((row.kind, row.review, row.project, row.day), (PunchKind.IN, PunchReview.OK, self.tower, day))
        self.assertTrue(90 <= row.distance_m <= 110, row.distance_m)
        self.assertEqual((day.status, day.source), (DayStatus.PRESENT, "site"))
        self.assertEqual(day.check_in, timezone.localtime(row.at).time().replace(second=0, microsecond=0))
        self.assertLess(abs((timezone.now() - row.at).total_seconds()), 60)
        # the second punch is the time out
        self.assertEqual(self.punch().status_code, 200)
        self.assertEqual(SitePunch.objects.order_by("at").last().kind, PunchKind.OUT)
        self.assertIsNotNone(AttendanceDay.objects.get(pk=day.pk).check_out)

    def test_a_punch_outside_the_range_is_recorded_counted_and_flagged(self):
        response = self.punch(point=FAR)
        self.assertEqual(response.status_code, 200, response.content)
        row = SitePunch.objects.get()
        self.assertEqual(row.review, PunchReview.FLAGGED)
        self.assertGreater(row.distance_m, 1000)
        self.assertIsNotNone(AttendanceDay.objects.get(employee=self.ali).check_in)  # counted until the manager decides

    def test_a_reading_too_inaccurate_is_refused(self):
        response = self.punch(accuracy="400")
        self.assertEqual(response.status_code, 400)
        self.assertIn("400", response.json()["error"])
        self.assertFalse(SitePunch.objects.exists())
        self.assertFalse(AttendanceDay.objects.exists())

    def test_nonsense_coordinates_are_refused(self):
        for point in (("91", "31"), ("nan", "31"), ("", ""), ("30", "inf")):
            response = self.punch(point=point)
            self.assertEqual(response.status_code, 400, point)
        self.assertFalse(SitePunch.objects.exists())

    def test_an_unverified_signature_is_refused(self):
        self.assertEqual(self.punch(verified=False).status_code, 400)
        self.assertFalse(AttendanceDay.objects.exists())

    def test_a_signature_for_another_origin_is_refused(self):
        self.assertEqual(self.punch(origin="https://evil.example").status_code, 400)
        self.assertFalse(AttendanceDay.objects.exists())

    def test_a_signed_punch_cannot_be_replayed(self):
        options = self.options("punch_options")
        credential = self.phone.sign(options)
        data = {"credential": credential, "latitude": NEAR[0], "longitude": NEAR[1], "accuracy": "20"}
        self.assertEqual(self.client.post(reverse("attendance:punch"), data).status_code, 200)
        self.assertEqual(self.client.post(reverse("attendance:punch"), data).status_code, 400)
        self.assertEqual(SitePunch.objects.count(), 1)

    def test_another_employees_phone_cannot_punch_for_this_one(self):
        # Omar registers his own phone; his signature is refused on Ali's punch.
        omar_phone = Phone()
        self.login(self.other_user)
        self.assertEqual(self.register(omar_phone).status_code, 200)
        self.login(self.engineer)
        self.assertEqual(self.punch(phone=omar_phone).status_code, 400)
        self.assertEqual(self.punch(credential_id=omar_phone.credential_id).status_code, 400)
        self.assertFalse(AttendanceDay.objects.filter(employee=self.ali).exists())

    def test_the_plain_button_is_refused_while_the_project_has_a_location(self):
        response = self.client.post(reverse("attendance:me"), {"action": "check"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "سجّل من الموقع")
        self.assertFalse(AttendanceDay.objects.exists())
        with self.assertRaises(ValidationError):
            services.check(self.ali, self.engineer)
        # clearing the location gives the plain button back
        site.save_project_site(self.tower, {"latitude": "", "longitude": ""}, self.owner)
        record, action = services.check(self.ali, self.engineer)
        self.assertEqual((action, record.source), ("check_in", "self"))

    def test_the_manager_can_still_record_the_day_by_hand(self):
        record, action = services.check(self.ali, self.owner, source="manual")
        self.assertEqual(action, "check_in")

    def test_an_employee_off_the_located_project_cannot_punch_from_the_site(self):
        payroll_share.assign(self.ali, None, timezone.localdate(), self.owner)
        response = self.client.post(reverse("attendance:punch_options"))
        self.assertEqual(response.status_code, 400)
        record, action = services.check(self.ali, self.engineer)  # back at the office: the plain button works
        self.assertEqual(action, "check_in")

    def test_the_page_offers_the_site_button(self):
        # The button is for a working day: on a day off the page says «راحة» and offers none (the template's own rule). The test
        # pinned "today", so it failed every Friday; it now looks at the next Monday (from today on, so the assignment holds).
        monday = timezone.localdate()
        monday += timedelta(days=(7 - monday.weekday()) % 7)
        with mock.patch("django.utils.timezone.localdate", return_value=monday):
            response = self.client.get(reverse("attendance:me"))
        self.assertContains(response, "data-site-check")
        self.assertContains(response, "site_attendance.js")
        self.assertNotContains(response, "data-self-check")

    def test_the_page_carries_the_three_location_messages_and_the_script_falls_back_to_the_network_location(self):
        """A phone with the location permission on can still fail to give a precise fix in 20 s (indoors, a cold GPS start): the script
        now retries with the network's location and says whether the permission, the signal or a timeout stopped it."""
        monday = timezone.localdate()
        monday += timedelta(days=(7 - monday.weekday()) % 7)
        with mock.patch("django.utils.timezone.localdate", return_value=monday):
            response = self.client.get(reverse("attendance:me"))
        for attribute in ("data-no-location=", "data-location-denied=", "data-location-weak="):
            self.assertContains(response, attribute)
        source = (settings.BASE_DIR / "static" / "hesba" / "js" / "site_attendance.js").read_text(encoding="utf-8")
        self.assertIn("enableHighAccuracy: true", source)
        self.assertIn("enableHighAccuracy: false", source)  # the fallback
        self.assertIn("error.code === 1", source)  # denied is not retried

    def test_on_a_day_off_the_page_offers_no_punch_button_but_still_says_where_the_site_is(self):
        friday = timezone.localdate()
        friday += timedelta(days=(4 - friday.weekday()) % 7)
        with mock.patch("django.utils.timezone.localdate", return_value=friday):
            response = self.client.get(reverse("attendance:me"))
        self.assertNotContains(response, "data-site-check")
        self.assertContains(response, "data-site-hint")


class SelfieTests(SiteSetup):
    def setUp(self):
        super().setUp()
        SiteSettings.objects.update_or_create(pk=1, defaults={"selfie_required": True})
        self.login(self.engineer)
        self.register()

    def test_with_the_switch_on_a_punch_without_a_photo_is_refused(self):
        response = self.punch()
        self.assertEqual(response.status_code, 400)
        self.assertFalse(SitePunch.objects.exists())

    def test_the_photo_is_kept_on_the_punch_and_seen_by_the_manager_and_the_employee_only(self):
        response = self.punch(selfie=SimpleUploadedFile("selfie.jpg", JPEG, content_type="image/jpeg"))
        self.assertEqual(response.status_code, 200, response.content)
        attachment = Attachment.objects.get()
        self.assertEqual(attachment.object_id, SitePunch.objects.get().pk)
        url = reverse("attachments:file", args=[attachment.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.login(self.owner)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertContains(self.client.get(reverse("attendance:site")), url)
        self.login(self.other_user)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_a_file_that_is_not_an_image_is_refused_and_nothing_is_recorded(self):
        response = self.punch(selfie=SimpleUploadedFile("selfie.jpg", b"<svg onload=alert(1)>", content_type="image/jpeg"))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(SitePunch.objects.exists())
        self.assertFalse(AttendanceDay.objects.exists())

    def test_with_the_switch_off_no_photo_is_needed(self):
        SiteSettings.objects.filter(pk=1).update(selfie_required=False)
        self.assertEqual(self.punch().status_code, 200)


class ReviewTests(SiteSetup):
    def setUp(self):
        super().setUp()
        self.login(self.engineer)
        self.register()

    def test_rejecting_a_time_in_outside_the_site_makes_the_day_absent(self):
        self.punch(point=FAR)
        row = SitePunch.objects.get()
        self.login(self.owner)
        self.assertContains(self.client.get(reverse("attendance:site")), "data-site-flagged")
        response = self.client.post(reverse("attendance:site"), {"action": "reject", "punch": row.pk})
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        day = AttendanceDay.objects.get(employee=self.ali)
        self.assertEqual((row.review, row.reviewed_by), (PunchReview.REJECTED, self.owner))
        self.assertEqual((day.status, day.check_in, day.check_out), (DayStatus.ABSENT, None, None))
        self.assertTrue(AuditLog.objects.filter(action="site_punch_rejected", object_id=str(row.pk)).exists())
        with self.assertRaises(ValidationError):  # decided once
            site.review(row, True, self.owner)

    @contextmanager
    def at(self, hour, minute=0):
        """Freeze the clock at ``hour:minute`` today, so a test can space punches out without crossing midnight.

        The logged-in session is kept alive across the frozen time: a session idles out after ``SESSION_IDLE_HOURS``, so a run
        late at night (real clock after midnight, frozen clock at 17:00) would otherwise find the user signed out. The expiry is the
        later of the frozen and the real clock plus an hour, so a run in the afternoon (real clock after a frozen 09:00) keeps it too."""

        moment = timezone.make_aware(datetime.combine(timezone.localdate(), time(hour, minute)))
        if self.client.cookies.get(settings.SESSION_COOKIE_NAME):
            session = self.client.session  # read while the real clock still says it is valid
            session.set_expiry(max(moment, timezone.now()) + timedelta(hours=1))  # valid at the frozen moment and at the real one
            session.save()
        with mock.patch("django.utils.timezone.now", return_value=moment):
            yield

    def test_rejecting_a_time_out_falls_back_to_the_earlier_one(self):
        with self.at(9):
            self.punch()
        with self.at(16):
            self.punch()  # out, on site
        with self.at(17, 30):
            self.punch(point=FAR)  # a later out, off site
        site.review(SitePunch.objects.get(review=PunchReview.FLAGGED), False, self.owner)
        day = AttendanceDay.objects.get(employee=self.ali)
        self.assertEqual((day.check_in, day.check_out), (time(9, 0), time(16, 0)))

    def test_a_time_out_from_a_cleared_day_never_comes_back(self):
        self.punch()
        self.punch()  # in and out, on site
        old_out = SitePunch.objects.get(kind=PunchKind.OUT)
        services.set_day(self.ali, timezone.localdate(), {}, self.owner)  # the manager clears the day: its punches keep day=None
        old_out.refresh_from_db()
        self.assertIsNone(old_out.day)
        self.punch()  # a fresh time in
        self.punch(point=FAR)  # and a time out, off site
        site.review(SitePunch.objects.get(review=PunchReview.FLAGGED), False, self.owner)
        day = AttendanceDay.objects.get(employee=self.ali)
        self.assertIsNotNone(day.check_in)
        self.assertIsNone(day.check_out)

    def test_rejecting_a_site_time_out_after_a_manual_time_in_takes_it_off(self):
        with self.at(8):
            services.check(self.ali, self.owner, source="manual")  # the manager records the time in
        with self.at(17):
            self.punch(point=FAR)  # the employee clocks out off site
        site.review(SitePunch.objects.get(), False, self.owner)
        day = AttendanceDay.objects.get(employee=self.ali)
        self.assertEqual((day.source, day.check_in, day.check_out), ("manual", time(8, 0), None))

    def test_a_time_the_manager_typed_over_is_left_alone(self):
        with self.at(9):
            self.punch(point=FAR)
        services.set_day(self.ali, timezone.localdate(), {"check_in": "08:30"}, self.owner)
        site.review(SitePunch.objects.get(), False, self.owner)
        day = AttendanceDay.objects.get(employee=self.ali)
        self.assertEqual((day.status, day.check_in), (DayStatus.PRESENT, time(8, 30)))

    def test_accepting_keeps_the_time(self):
        self.punch(point=FAR)
        row = SitePunch.objects.get()
        site.review(row, True, self.owner)
        self.assertEqual(SitePunch.objects.get().review, PunchReview.ACCEPTED)
        self.assertIsNotNone(AttendanceDay.objects.get(employee=self.ali).check_in)

    def test_an_employee_cannot_decide_or_open_the_site_screen(self):
        self.punch(point=FAR)
        with self.assertRaises(PermissionDenied):
            site.review(SitePunch.objects.get(), True, self.engineer)
        self.assertEqual(self.client.get(reverse("attendance:site")).status_code, 403)


class SettingsTests(SiteSetup):
    def test_the_manager_sets_the_switch_and_a_projects_location(self):
        self.login(self.owner)
        response = self.client.post(reverse("attendance:site"), {"action": "settings", "selfie_required": "1", "default_radius_m": "300",
                                                                 "max_accuracy_m": "80"})
        self.assertEqual(response.status_code, 302)
        row = site.site_settings()
        self.assertEqual((row.selfie_required, row.default_radius_m, row.max_accuracy_m), (True, 300, 80))
        response = self.client.post(reverse("attendance:site"), {"action": "project_site", "project": self.tower.pk,
                                                                 "latitude": "29.9792", "longitude": "31.1342", "radius_m": ""})
        self.assertEqual(response.status_code, 302)
        spot = ProjectSite.objects.get(project=self.tower)
        self.assertEqual((spot.latitude, spot.longitude, spot.radius_m), (D("29.979200"), D("31.134200"), 300))

    def test_bad_values_are_refused(self):
        for data in ({"latitude": "200", "longitude": "31"}, {"latitude": "30", "longitude": "abc"}, {"latitude": "30", "longitude": "31", "radius_m": "5"}):
            with self.assertRaises(ValidationError):
                site.save_project_site(self.tower, data, self.owner)
        with self.assertRaises(ValidationError):
            site.save_settings({"default_radius_m": "200", "max_accuracy_m": "1"}, self.owner)

    def test_a_saved_site_round_trips_through_the_arabic_page(self):
        # Codex on #527: the Arabic locale writes a decimal with a comma, which the save must never meet
        self.login(self.owner)
        page = self.client.get(reverse("attendance:site")).content.decode()
        self.assertIn('value="30.044420" data-lat', page)
        self.assertIn('value="31.235712" data-lng', page)
        self.assertIn("maps?q=30.044420,31.235712", page)
        self.assertNotIn("30,044420", page)
        response = self.client.post(reverse("attendance:site"), {"action": "project_site", "project": self.tower.pk,
                                                                 "latitude": "30.044420", "longitude": "31.235712", "radius_m": "350"})
        self.assertEqual(response.status_code, 302)
        spot = ProjectSite.objects.get(project=self.tower)
        self.assertEqual((spot.latitude, spot.longitude, spot.radius_m), (D("30.044420"), D("31.235712"), 350))

    def test_a_typed_decimal_comma_or_arabic_digits_are_read(self):
        for lat, lng in (("30,044420", "31,235712"), ("٣٠٫٠٤٤٤٢٠", "٣١٫٢٣٥٧١٢"), ("۳۰.۰۴۴۴۲۰", "۳۱.۲۳۵۷۱۲")):
            site.save_project_site(self.tower, {"latitude": lat, "longitude": lng, "radius_m": "200"}, self.owner)
            spot = ProjectSite.objects.get(project=self.tower)
            self.assertEqual((spot.latitude, spot.longitude), (D("30.044420"), D("31.235712")), lat)
        for lat in ("1,000,5", "30,1.5"):
            with self.assertRaises(ValidationError):
                site.save_project_site(self.tower, {"latitude": lat, "longitude": "31"}, self.owner)

    def test_only_the_manager_changes_settings(self):
        with self.assertRaises(PermissionDenied):
            site.save_settings({"default_radius_m": "200", "max_accuracy_m": "100"}, self.engineer)
        with self.assertRaises(PermissionDenied):
            site.save_project_site(self.tower, {"latitude": "30", "longitude": "31"}, self.engineer)


class OutsidePolicyTests(SiteSetup):
    """HG-161: the owner chooses what a punch from outside the range does. «flag» (the default) is the behaviour of 14 Dec 2026; «block» refuses it."""

    def test_the_default_keeps_recording_and_flagging_a_punch_more_than_a_kilometre_away(self):
        self.assertEqual(site.site_settings().outside_policy, "flag")
        self.login(self.engineer)
        self.register()
        response = self.punch(point=FAR)
        self.assertEqual(response.status_code, 200, response.content)
        row = SitePunch.objects.get()
        self.assertEqual(row.review, PunchReview.FLAGGED)
        self.assertGreater(row.distance_m, 1000)
        self.assertIsNotNone(AttendanceDay.objects.get(employee=self.ali).check_in)

    def test_the_owner_chooses_block_and_it_is_audited(self):
        self.login(self.owner)
        response = self.client.post(reverse("attendance:site"), {"action": "settings", "default_radius_m": "200", "max_accuracy_m": "150",
                                                                 "outside_policy": "block"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(site.site_settings().outside_policy, "block")
        log = AuditLog.objects.filter(action="site_settings").latest("pk")
        self.assertEqual(log.after_data["outside_policy"], "block")
        self.assertContains(self.client.get(reverse("attendance:site")), '<option value="block" selected>')

    def test_a_punch_outside_the_range_is_refused_and_nothing_is_recorded(self):
        site.save_settings({"default_radius_m": "200", "max_accuracy_m": "150", "outside_policy": "block"}, self.owner)
        self.login(self.engineer)
        self.register()
        response = self.punch(point=FAR)
        self.assertEqual(response.status_code, 400)
        self.assertIn("مقفول", response.json()["error"])
        self.assertFalse(SitePunch.objects.exists())
        self.assertFalse(AttendanceDay.objects.filter(employee=self.ali, check_in__isnull=False).exists())

    def test_a_punch_inside_the_range_still_works_under_block(self):
        site.save_settings({"default_radius_m": "200", "max_accuracy_m": "150", "outside_policy": "block"}, self.owner)
        self.login(self.engineer)
        self.register()
        self.assertEqual(self.punch(point=NEAR).status_code, 200)
        self.assertEqual(SitePunch.objects.get().review, PunchReview.OK)

    def test_a_refused_punch_can_be_tried_again_from_the_site(self):
        site.save_settings({"default_radius_m": "200", "max_accuracy_m": "150", "outside_policy": "block"}, self.owner)
        self.login(self.engineer)
        self.register()
        self.assertEqual(self.punch(point=FAR).status_code, 400)
        self.assertEqual(self.punch(point=NEAR).status_code, 200)
        self.assertEqual(SitePunch.objects.get().kind, PunchKind.IN)

    def test_a_settings_save_that_does_not_send_the_choice_keeps_it(self):
        site.save_settings({"default_radius_m": "200", "max_accuracy_m": "150", "outside_policy": "block"}, self.owner)
        site.save_settings({"default_radius_m": "250", "max_accuracy_m": "150"}, self.owner)
        self.assertEqual(site.site_settings().outside_policy, "block")

    def test_a_value_other_than_the_two_is_refused(self):
        with self.assertRaises(ValidationError):
            site.save_settings({"default_radius_m": "200", "max_accuracy_m": "150", "outside_policy": "ignore"}, self.owner)
        self.assertEqual(site.site_settings().outside_policy, "flag")

    def test_only_the_manager_can_change_it(self):
        with self.assertRaises(PermissionDenied):
            site.save_settings({"default_radius_m": "200", "max_accuracy_m": "100", "outside_policy": "block"}, self.engineer)
        self.assertEqual(site.site_settings().outside_policy, "flag")


class DistanceTests(TestCase):
    def test_the_distance_is_right_to_a_few_metres(self):
        self.assertEqual(round(site.distance_m(30, 31, 30, 31)), 0)
        self.assertAlmostEqual(site.distance_m(30.0, 31.0, 30.001, 31.0), 111.2, delta=0.5)  # one thousandth of a degree north

    def test_the_phone_gets_a_short_readable_name(self):
        self.assertEqual(site._label("Mozilla/5.0 (Linux; Android 14; SM-A546E) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"),
                         "Android · Chrome")
        self.assertEqual(site._label("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"),
                         "iPhone · Safari")

    def test_behind_a_proxy_the_origin_is_https(self):
        from django.test import RequestFactory, override_settings

        with override_settings(ALLOWED_HOSTS=["client.example.com"]):
            request = RequestFactory().get("/", HTTP_HOST="client.example.com")
            self.assertEqual(site.relying_party(request), ("client.example.com", "https://client.example.com"))
        request = RequestFactory().get("/", HTTP_HOST="evil.example.com")
        with self.assertRaises(Exception):  # a host Django does not accept never becomes the relying party
            site.relying_party(request)
        request = RequestFactory().get("/")
        self.assertEqual(site.relying_party(request), ("testserver", "http://testserver"))


class MapLinkTests(SiteSetup):
    """The manager pastes the link an engineer sent from the site, or one from Google Maps' share, instead of two numbers."""

    def test_the_point_is_read_from_every_kind_of_full_link(self):
        for text in (
            "https://www.google.com/maps/place/Cairo+Tower/@30.04,31.22,17z/data=!3m1!4b1!4m6!3m5!1s0x1:0x2!8m2!3d30.04442!4d31.235712!16s",
            "https://maps.google.com/maps?q=30.04442%2C31.235712&z=17&hl=en",
            "📍 الموقع: https://maps.google.com/?q=30.04442,31.235712 تعالى بكرة",
            "https://www.google.com/maps/search/30.04442,+31.235712?entry=tts",
            "https://www.google.com/maps/@30.04442,31.235712,15z",
            "geo:30.04442,31.235712?z=17",
            "30.04442, 31.235712",
            "٣٠٫٠٤٤٤٢، ٣١٫٢٣٥٧١٢",
            "https://consent.google.com/m?continue=https://www.google.com/maps/search/30.04442,%2B31.235712%3Fentry%3Dtts",
        ):
            self.assertEqual(map_link.point_in(text), ("30.04442", "31.235712"), text)
        self.assertIsNone(map_link.point_in("https://www.google.com/maps?q=Building+2,+5th+street"))
        self.assertIsNone(map_link.point_in("https://www.google.com/maps?q=2,5th+street"))
        # a whole degree is still a point, and the place's pin wins over the map's centre (Codex on #531)
        self.assertEqual(map_link.point_in("https://www.google.com/maps/place/x/@30.04,31.22,17z/data=!3d30!4d31.235712"), ("30", "31.235712"))
        self.assertEqual(map_link.point_in("geo:30,31.235712"), ("30", "31.235712"))
        for text in ("https://maps.google.com/maps?sll=30.04,31.22&q=29.9792,31.1342", "https://maps.google.com/maps?q=29.9792,31.1342&sll=30.04,31.22",
                     "https://www.google.com/maps/@30.04,31.22,15z?q=29.9792,31.1342"):
            self.assertEqual(map_link.point_in(text), ("29.9792", "31.1342"), text)
        self.assertEqual(map_link.point_in("https://maps.google.com/maps?sll=30.04,31.22&z=15"), ("30.04", "31.22"))
        self.assertEqual(map_link.point_in("https://maps.google.com/?q=30,31.235712"), ("30", "31.235712"))
        # what Google's short link to a named place really redirects to (15 Dec 2026): the name, no point
        self.assertIsNone(map_link.point_in("https://maps.google.com?q=Seattle%E2%80%93Tacoma+Int'l+Airport+(SEA),+17801+International+Blvd"
                                            "&ftid=0x5490435542eafefd:0x99d3d9c4c7dc37b7&entry=gps&lucs=,94224825,94227247"))

    def test_a_full_link_needs_no_request_and_is_saved(self):
        with mock.patch.object(map_link, "_next_hop") as hop:
            row = site.save_project_site(self.tower, {"map_link": "https://maps.google.com/maps?q=29.9792,31.1342", "latitude": "1",
                                                      "longitude": "2", "radius_m": "250"}, self.owner)
        hop.assert_not_called()
        self.assertEqual((row.latitude, row.longitude, row.radius_m), (D("29.979200"), D("31.134200"), 250))
        self.assertEqual(AuditLog.objects.filter(action="site_set").latest("pk").after_data["from_link"], "maps.google.com")

    def test_a_short_link_is_followed_through_google_only(self):
        hops = {"https://maps.app.goo.gl/AbC123": "https://www.google.com/maps/place/x/data=!3d29.9792!4d31.1342"}
        with mock.patch.object(map_link, "_next_hop", side_effect=lambda url: hops[url]) as hop:
            row = site.save_project_site(self.tower, {"map_link": "https://maps.app.goo.gl/AbC123", "radius_m": ""}, self.owner)
        hop.assert_called_once_with("https://maps.app.goo.gl/AbC123")
        self.assertEqual((row.latitude, row.longitude), (D("29.979200"), D("31.134200")))

    def test_no_request_goes_anywhere_but_google(self):
        asked = []
        hops = {"https://maps.app.goo.gl/x": "https://evil.example/next", "https://maps.app.goo.gl/y": "http://www.google.com/maps",
                "https://maps.app.goo.gl/z": "https://www.google.com:8443/maps", "https://maps.app.goo.gl/w": "https://127.0.0.1/maps", "https://maps.app.goo.gl/bad": "https://[www.google.com/maps"}
        with mock.patch.object(map_link, "_next_hop", side_effect=lambda url: asked.append(url) or hops.get(url, "")):
            for text in ("https://evil.example/maps", "http://maps.app.goo.gl/x", "https://maps.app.goo.gl:444/x",
                         "https://user@maps.app.goo.gl/x", "https://goo.gl/other", "https://169.254.169.254/latest",
                         "https://maps.app.goo.gl.evil.example/x", "https://maps.app.goo.gl/x", "https://maps.app.goo.gl/y",
                         "https://maps.app.goo.gl/z", "https://maps.app.goo.gl/w", "file:///etc/passwd", "https://[maps.app.goo.gl/AbC123",
                         "https://maps.app.goo.gl/bad"):
                with self.assertRaises(ValidationError, msg=text):
                    site.save_project_site(self.tower, {"map_link": text}, self.owner)
        self.assertEqual(asked, ["https://maps.app.goo.gl/x", "https://maps.app.goo.gl/y", "https://maps.app.goo.gl/z",
                                 "https://maps.app.goo.gl/w", "https://maps.app.goo.gl/bad"])
        self.assertFalse(ProjectSite.objects.filter(project=self.tower, latitude=D("29.979200")).exists())

    def test_a_short_link_stops_after_a_few_hops_and_on_a_network_error(self):
        with mock.patch.object(map_link, "_next_hop", return_value="https://www.google.com/maps/again") as hop:
            with self.assertRaises(ValidationError):
                site.save_project_site(self.tower, {"map_link": "https://maps.app.goo.gl/loop"}, self.owner)
        self.assertEqual(hop.call_count, map_link.MAX_HOPS)
        with mock.patch.object(map_link, "_next_hop", side_effect=OSError("down")):
            with self.assertRaises(ValidationError) as caught:
                site.save_project_site(self.tower, {"map_link": "https://maps.app.goo.gl/down"}, self.owner)
        self.assertIn("اكتب خط العرض والطول بإيدك", caught.exception.messages[0])
        named = "https://maps.google.com?q=Some+Tower&ftid=0x1:0x2"
        with mock.patch.object(map_link, "_next_hop", side_effect=lambda url: named if "goo.gl" in url else ""):
            with self.assertRaises(ValidationError) as caught:
                site.save_project_site(self.tower, {"map_link": "https://maps.app.goo.gl/named"}, self.owner)
        self.assertIn("لاسم مكان مش لنقطة", caught.exception.messages[0])

    def test_only_the_manager_can_make_the_server_ask(self):
        with mock.patch.object(map_link, "_next_hop") as hop, self.assertRaises(PermissionDenied):
            site.save_project_site(self.tower, {"map_link": "https://maps.app.goo.gl/AbC123"}, self.engineer)
        hop.assert_not_called()

    def test_the_page_offers_the_field_and_saves_from_it(self):
        self.login(self.owner)
        page = self.client.get(reverse("attendance:site")).content.decode()
        self.assertIn('name="map_link"', page)
        response = self.client.post(reverse("attendance:site"), {"action": "project_site", "project": self.tower.pk, "latitude": "",
                                                                 "longitude": "", "radius_m": "300",
                                                                 "map_link": "https://www.google.com/maps/@29.9792,31.1342,17z"})
        self.assertEqual(response.status_code, 302)
        spot = ProjectSite.objects.get(project=self.tower)
        self.assertEqual((spot.latitude, spot.longitude, spot.radius_m), (D("29.979200"), D("31.134200"), 300))
        response = self.client.post(reverse("attendance:site"), {"action": "project_site", "project": self.tower.pk,
                                                                 "map_link": "https://[maps.app.goo.gl/AbC123"})
        self.assertEqual(response.status_code, 200)
        response = self.client.post(reverse("attendance:site"), {"action": "project_site", "project": self.tower.pk,
                                                                 "map_link": "https://www.google.com/maps?q=Cairo+Tower"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("مش قادرين نطلّع المكان من الرابط ده", response.content.decode())
