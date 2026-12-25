"""HG-160 on the demo: the trial of «طلب تعديل», in the visitor's own copy only (config/demo_lab.py)."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from . import client_tenancy, demo_lab

LAB = "/demo/requests-lab/"
RELEASE = "c" * 40


class WhereItExistsTests(TestCase):
    """Anywhere but in a visitor's own copy of the demo: 404, and nothing on any page."""

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser("lab_owner", password="made-up-1")

    def test_a_real_install_and_a_demo_without_private_copies_have_no_such_page(self):
        for signed_in in (False, True):
            if signed_in:
                self.client.force_login(self.user)
            for demo in (False, True):
                with self.subTest(signed_in=signed_in, demo=demo), override_settings(DEMO_MODE=demo, DEMO_SANDBOXES=False):
                    self.assertEqual([self.client.get(LAB).status_code, self.client.post(LAB, {"do": "on"}).status_code], [404, 404])

    def test_it_needs_the_showcase_a_copy_and_no_clients(self):
        mine = SimpleNamespace(demo_sandbox="x" * 32, session={demo_lab.SESSION: True})
        for sandboxes, tenancy, request, here in ((True, False, mine, True), (True, True, mine, False), (False, False, mine, False),
                                                  (True, False, SimpleNamespace(demo_sandbox=None, session=mine.session), False), (True, False, SimpleNamespace(session=mine.session), False)):
            with self.subTest(sandboxes=sandboxes, tenancy=tenancy), mock.patch("config.demo_sandbox.enabled", return_value=sandboxes), override_settings(CLIENT_TENANCY=tenancy):
                self.assertEqual((demo_lab.available(request), demo_lab.is_on(request)), (here, here))
        with mock.patch("config.demo_sandbox.enabled", return_value=True), override_settings(CLIENT_TENANCY=False):
            for session in ({}, {demo_lab.SESSION: False}, {demo_lab.SESSION: "yes"}):
                self.assertFalse(demo_lab.is_on(SimpleNamespace(demo_sandbox="x" * 32, session=session)))

    def test_the_demo_shows_no_button_until_the_visitor_starts_it(self):
        from change_requests.context import change_requests

        request = RequestFactory().get("/")
        request.user, request.session, request.demo_sandbox = self.user, {}, "x" * 32
        with override_settings(DEMO_MODE=True), mock.patch("config.demo_sandbox.enabled", return_value=True):
            self.assertEqual(change_requests(request), {})
            request.session[demo_lab.SESSION] = True
            self.assertTrue(change_requests(request)["cr_can_send"])
        with override_settings(DEMO_MODE=True, DEMO_SANDBOXES=False):
            self.assertEqual(change_requests(request), {})


class KeysTests(SimpleTestCase):
    def test_each_copy_has_its_own_name_and_keys_and_none_can_be_a_clients(self):
        from change_requests import desk_auto, desk_sign

        first, second = "a" * 32, "b" * 32
        self.assertEqual(demo_lab.trust(first), demo_lab.trust(first))  # the same in every process of the server
        publics = [public for sandbox in (first, second) for _, public in demo_lab.trust(sandbox).keys.values()]
        self.assertEqual(len(set(publics)), 4)
        self.assertNotEqual(demo_lab._name(first), demo_lab._name(second))
        self.assertIsNone(client_tenancy.SLUG.match(demo_lab._name(first)))
        with override_settings(SECRET_KEY="another-server-" * 4):
            self.assertFalse(set(publics) & {public for _, public in demo_lab.trust(first).keys.values()})
        facts = {"release": RELEASE}
        signed = demo_lab._sign(first, "tester", "tested", facts)
        now = signed["expires"] - 10
        self.assertEqual(desk_sign.check(demo_lab.trust(first).keys, "tested", signed, facts, now), demo_lab.TESTER)
        self.assertIsNone(desk_sign.check(demo_lab.trust(second).keys, "tested", signed, facts, now))
        self.assertEqual(desk_auto.of_the_server().keys, {})  # the server itself trusts none of them
        self.assertNotIn(repr(publics[0])[2:12], repr(demo_lab.trust(first)))


# The demo as it runs: the start script's commands, every middleware, and two visitors, each on a file of their own.
DRIVER = r"""
import io, json, logging, os, re, sqlite3
import django
django.setup()
from django.conf import settings
from django.core.management import call_command
from django.test import Client
from django.test.utils import setup_test_environment

setup_test_environment()
call_command("migrate", verbosity=0, interactive=False)
call_command("prepare_demo", verbosity=0)
call_command("prepare_demo_fresh", verbosity=0)
call_command("migrate", database="feedback", verbosity=0, interactive=False)
spoken = io.StringIO()
logging.getLogger().addHandler(logging.StreamHandler(spoken))
LAB, SECRET = "/demo/requests-lab/", "نص كتبه الزائر سر"
def sandbox(client): return client.cookies["hesba_sandbox"].value.split(":")[0].split(".")[0]
def sql(client, query):
    with sqlite3.connect(os.path.join(os.environ["DEMO_SANDBOX_DIR"], sandbox(client) + ".sqlite3")) as db:
        return db.execute(query).fetchall()
def seen(client): return sql(client, "select status, reply, (select count(*) from audit_auditlog a where a.module='change_requests' and a.object_id=r.id) from change_requests_changerequest r order by id")
def press(client, do, pk=1):
    page = client.post(LAB, {"do": do, "request": pk, "lang": "ar"}, follow=True)
    return page.context["words"]["title"] and [str(m) for m in page.context["messages"]] if page.status_code == 200 else page.status_code
def button(client): return "data-chreq-open" in client.get("/dashboard/?lang=ar").content.decode()
out = {}
nobody = Client()
out["nobody"] = [nobody.get(LAB).status_code, nobody.get("/").status_code]
# «ابدأ فاضي»: a new company the ordinary way, with nothing set up for this.
a, b = Client(enforce_csrf_checks=False), Client()
a.post("/demo/start/", {"activity": "commercial", "sub_activity": "retail", "mode": "empty", "lang": "ar"})
b.post("/demo/start/", {"activity": "commercial", "sub_activity": "retail", "mode": "sample", "lang": "ar"})
out["before"] = [button(a), press(a, "study"), a.get(LAB).status_code, LAB in a.get("/dashboard/?lang=ar").content.decode()]
strict = Client(enforce_csrf_checks=True); strict.cookies = a.cookies
out["csrf"] = strict.post(LAB, {"do": "on"}).status_code
out["on"] = [press(a, "on"), button(a), button(b)]
r = a.post("/requests/send/", {"message": SECRET, "path": "/expenses/", "title": "المصروفات", "lang": "ar"})
out["sent"] = [r.json(), seen(a), seen(b)]
def mine(client): return client.get("/requests/mine/?lang=ar").content.decode()
out["new"] = "جديد" in mine(a)
def english(client): return [re.findall(r"New|Under review|Done|جديد|قيد المراجعة|اتنفّذ", re.sub(r"<script.*?</script>", "", part, flags=re.S)) for part in (
    client.get("/requests/mine/?lang=en").content.decode().split("data-chreq-waiting")[-1].split("</ul>")[0], client.get(LAB + "?lang=en").content.decode().split("data-lab-status")[1].split("</span>")[0])]
out["english"] = [english(a)]
out["study"] = [press(a, "study"), "قيد المراجعة" in mine(a), seen(a)]
out["english"].append(english(a))
for do in ("no_test", "other_company", "not_running", "stop", "again"):
    out[do] = [press(a, do), seen(a)]
settings.RUNNING_RELEASE, real = "", settings.RUNNING_RELEASE
out["no_version"] = [press(a, "publish"), seen(a), "data-lab-no-version" in a.get(LAB).content.decode()]
settings.RUNNING_RELEASE = real
# B, in a copy of their own, with a request of the same number: A's buttons reach nothing of it, and the other way round.
press(b, "on")
b.post("/requests/send/", {"message": "طلب الزائر التاني", "path": "/expenses/", "lang": "ar"})
# A lost race for the file: tried again by itself, and said plainly when it never gets its turn.
from unittest import mock
from django.db import OperationalError
from config import demo_lab
real_order, lost = demo_lab._order, []
def loses(times):
    def order(*args):
        lost.append(1)
        if len(lost) <= times: raise OperationalError("database is locked")
        return real_order(*args)
    return order
with mock.patch.object(demo_lab, "_order", loses(99)):
    out["busy"] = [press(a, "publish"), len(lost), seen(a)]
lost.clear()
with mock.patch.object(demo_lab, "_order", loses(2)):
    out["publish"] = [press(a, "publish"), seen(a), seen(b), len(lost)]
out["english"].append([re.findall(r"Done|اتنفّذ", a.get("/dashboard/?lang=en").content.decode().split("hs-chreq__decision--done")[1].split("</p>")[0]), english(a)[1]])
page = a.get("/dashboard/?lang=ar").content.decode()
out["popup"] = ["data-chreq-answer " in page, "أكتر من مصروف" in page]
a.post("/requests/seen/1/")
out["popup_again"] = "data-chreq-answer " in a.get("/dashboard/?lang=ar").content.decode()
out["again_after"] = [press(a, "again"), press(a, "again"), seen(a), press(a, "publish"), seen(a)]
out["mine"] = [mine(a).count('data-chreq-row="1"'), SECRET in mine(a), "أكتر من مصروف" in mine(a), "الزائر التاني" in mine(a), SECRET in mine(b), SECRET in b.get(LAB).content.decode()]
out["other_id"] = press(b, "publish", 2)
# Someone else in the same shop is not the one who asked.
a.post("/demo/login-as/", {"username": "cashier", "role": "cashier", "lang": "ar"})
cashier = a.get("/dashboard/?lang=ar")
out["cashier"] = [cashier.context["user"].username, press(a, "publish"), press(a, "on"), press(a, "publish"), SECRET in a.get(LAB).content.decode()]
out["off"] = [press(b, "off"), button(b), press(b, "publish")]
out["template"] = sqlite3.connect(f"file:{os.environ['SQLITE_PATH']}?mode=ro", uri=True).execute("select count(*) from change_requests_changerequest").fetchone()[0]
feedback = open(os.environ["FEEDBACK_SQLITE_PATH"], "rb").read()
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
import base64
raw = [demo_lab._key(sandbox(a), role).private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()) for role in ("tester", "approver")]
copy = open(os.path.join(os.environ["DEMO_SANDBOX_DIR"], sandbox(a) + ".sqlite3"), "rb").read()
out["leaks"] = [SECRET.encode() in feedback, SECRET in spoken.getvalue(), any(form in copy for key in raw for form in (key, key.hex().encode(), base64.b64encode(key))), SECRET.encode() in copy]
print("RESULT" + json.dumps(out, ensure_ascii=False))
"""


class EndToEndTests(SimpleTestCase):
    def test_two_visitors_go_through_the_whole_round_each_in_their_own_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {key: value for key, value in os.environ.items() if not key.startswith(("DATABASE_", "POSTGRES_", "FEEDBACK_", "CHANGE_DESK_", "CLIENT_"))}
            env.update({
                "DJANGO_SETTINGS_MODULE": "config.settings", "DATABASE_BACKEND": "sqlite", "DEMO_MODE": "True", "DEMO_SANDBOXES": "True",
                "DEBUG": "True", "SQLITE_PATH": str(Path(folder) / "demo.sqlite3"), "DEMO_SANDBOX_DIR": str(Path(folder) / "boxes"),
                "FEEDBACK_SQLITE_PATH": str(Path(folder) / "feedback.sqlite3"), "RENDER_GIT_COMMIT": RELEASE,
            })
            done = subprocess.run([sys.executable, "-c", DRIVER], cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, timeout=900)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        out = json.loads(done.stdout.rsplit("RESULT", 1)[1])
        said, fresh = demo_lab.WORDS["ar"]["said"], [["new", "", 0]]
        self.assertEqual(out["nobody"], [404, 200])
        self.assertEqual(out["before"], [False, 404, 200, False])
        self.assertEqual(out["csrf"], 403)
        self.assertEqual(out["on"], [[said["on"]], True, False])
        self.assertEqual(out["sent"], [{"ok": True, "id": 1}, fresh, []])
        self.assertTrue(out["new"])
        self.assertEqual(out["english"], [[["New"], ["New"]], [["Under review"], ["Under review"]], [["Done"], ["Done"]]])  # no Arabic word on an English screen
        self.assertEqual(out["study"], [[said["studied"]], True, fresh])
        for do, answer in (("no_test", "not_tested"), ("other_company", "other_company_refused"), ("not_running", "waits"), ("stop", "stopped"), ("again", "not_published")):
            with self.subTest(do):
                self.assertEqual(out[do], [[said[answer]], fresh])  # nothing the customer sees has moved
        self.assertEqual(out["no_version"], [[said["refused"]], fresh, True])
        from change_requests import released

        done = [["done", released.reply(["expense-lines"], "ar"), 1]]
        self.assertEqual(out["publish"], [[said["published"]], done, fresh, 3])
        self.assertEqual(out["busy"], [[said["busy"]], demo_lab.TRIES, fresh])
        self.assertEqual((out["popup"], out["popup_again"]), ([True, True], False))
        self.assertEqual(out["again_after"], [[said["once"]], [said["once"]], done, [said["request_closed"]], done])
        self.assertEqual(out["mine"], [1, True, True, False, False, False])
        self.assertEqual(out["other_id"], 404)
        self.assertEqual(out["cashier"], ["cashier", 404, [said["on"]], 404, False])
        self.assertEqual(out["off"], [[said["off"]], False, 404])
        self.assertEqual(out["template"], 0)
        self.assertEqual(out["leaks"], [False, False, False, True])
