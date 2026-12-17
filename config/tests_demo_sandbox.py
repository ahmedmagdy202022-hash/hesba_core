"""DEMO-SANDBOX: every tester of the public demo works in a private copy."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings

from .demo_sandbox import COOKIE, Sandboxes, _NewCopyLimit, client_address, enabled


def make_template(folder):
    template = Path(folder) / "template.sqlite3"
    with sqlite3.connect(template) as db:
        db.execute("create table note (text)")
        db.execute("insert into note values ('from the template')")
    return template


def rows(path):
    with sqlite3.connect(path) as db:
        return [text for (text,) in db.execute("select text from note order by rowid")]


class SandboxesTests(SimpleTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.template = make_template(folder.name)
        self.boxes = Sandboxes(self.template, Path(folder.name) / "boxes", ttl_days=10, keep=3)

    def test_a_copy_has_the_template_and_writing_to_it_stays_in_it(self):
        sandbox = self.boxes.create()
        self.assertTrue(self.boxes.exists(sandbox))
        with sqlite3.connect(self.boxes.path(sandbox)) as db:
            db.execute("insert into note values ('mine')")
        self.assertEqual(rows(self.boxes.path(sandbox)), ["from the template", "mine"])
        self.assertEqual(rows(self.template), ["from the template"])
        self.assertNotEqual(self.boxes.create(), sandbox)

    def test_the_template_is_opened_read_only(self):
        db = sqlite3.connect(self.boxes.template_read_only(), uri=True)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("select count(*) from note").fetchone(), (1,))
        with self.assertRaises(sqlite3.OperationalError):
            db.execute("insert into note values ('nope')")

    def test_only_well_formed_existing_ids_count(self):
        sandbox = self.boxes.create()
        for bad in (None, "", "short", "../template", "../" + sandbox, sandbox + "/x", "a" * 65, "x" * 30):
            self.assertFalse(self.boxes.exists(bad), bad)

    def test_idle_copies_are_removed(self):
        old, recent = self.boxes.create(), self.boxes.create()
        long_ago = time.time() - 11 * 86400
        os.utime(self.boxes.path(old), (long_ago, long_ago))
        Path(f"{self.boxes.path(old)}-journal").write_text("")
        self.assertEqual(self.boxes.prune(), 1)
        self.assertFalse(self.boxes.exists(old))
        self.assertFalse(Path(f"{self.boxes.path(old)}-journal").exists())
        self.assertTrue(self.boxes.exists(recent))

    def test_at_most_keep_copies_the_least_recently_used_go_first(self):
        made = []
        for age in (50, 40, 30, 20, 10):
            sandbox = self.boxes.create()
            stamp = time.time() - age
            os.utime(self.boxes.path(sandbox), (stamp, stamp))
            made.append(sandbox)
        kept = [sandbox for sandbox in made if self.boxes.exists(sandbox)]
        self.assertEqual(len(kept), 3)
        newest = self.boxes.create()
        self.assertEqual(sorted(path.stem for path in self.boxes.root.glob("*.sqlite3")), sorted([made[3], made[4], newest]))

    def test_an_abandoned_half_copy_is_cleaned_up_a_fresh_one_is_not(self):
        stale, fresh = self.boxes.root / "a.partial", self.boxes.root / "b.partial"
        stale.write_text("")
        fresh.write_text("")
        two_hours_ago = time.time() - 7200
        os.utime(stale, (two_hours_ago, two_hours_ago))
        self.boxes.prune()
        self.assertFalse(stale.exists())
        self.assertTrue(fresh.exists())


    def test_a_copy_that_vanishes_while_pruning_is_skipped(self):
        # Two visitors starting at the same moment: the other's half copy is renamed (or an old
        # copy removed) between listing the folder and reading its time. That is not an error.
        from unittest import mock

        kept = Path(self.boxes.create())
        gone = [self.boxes.root / "gone.partial", self.boxes.root / "gone.sqlite3"]
        listing = list(self.boxes.root.iterdir()) + gone
        with mock.patch.object(Path, "iterdir", return_value=iter(listing)):
            self.assertEqual(self.boxes.prune(), 0)
        self.assertTrue(self.boxes.exists(kept.name))


class FreshTemplateTests(SimpleTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.template = make_template(folder.name)
        self.boxes = Sandboxes(self.template, Path(folder.name) / "boxes")

    def test_starting_over_copies_the_emptied_demo(self):
        from .demo_sandbox import copy_database, fresh_template

        self.assertEqual(fresh_template(self.template).name, "template.fresh.sqlite3")
        self.assertFalse(self.boxes.has_fresh())
        copy_database(self.template, self.boxes.fresh)
        with sqlite3.connect(self.boxes.fresh) as db:
            db.execute("delete from note")
            db.execute("insert into note values ('emptied')")
        self.assertTrue(self.boxes.has_fresh())
        self.assertEqual(rows(self.boxes.path(self.boxes.create(fresh=True))), ["emptied"])
        self.assertEqual(rows(self.boxes.path(self.boxes.create())), ["from the template"])

    def test_remove_only_touches_a_real_copy(self):
        sandbox = self.boxes.create()
        self.boxes.remove("../template")
        self.assertTrue(self.template.exists())
        self.boxes.remove(sandbox)
        self.assertFalse(self.boxes.exists(sandbox))


class NewCopyLimitTests(SimpleTestCase):
    def test_one_address_is_held_back_others_are_not(self):
        limit = _NewCopyLimit(limit=2, window=3600)
        self.assertTrue(limit.allow("1.1.1.1", now=1000))
        self.assertTrue(limit.allow("1.1.1.1", now=1001))
        self.assertFalse(limit.allow("1.1.1.1", now=1002))
        self.assertTrue(limit.allow("2.2.2.2", now=1002))
        self.assertTrue(limit.allow("1.1.1.1", now=1000 + 3601))

    def test_the_address_behind_the_proxy(self):
        from django.test import RequestFactory

        request = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="9.9.9.9, 41.1.2.3", REMOTE_ADDR="10.0.0.1")
        self.assertEqual(client_address(request), "41.1.2.3")
        self.assertEqual(client_address(RequestFactory().get("/", REMOTE_ADDR="10.0.0.1")), "10.0.0.1")

    def test_cloudflare_names_the_visitor_not_renders_proxy(self):
        from django.test import RequestFactory

        # Render: Cloudflare's header is the visitor; X-Forwarded-For ends with the proxy, shared by all.
        first = RequestFactory().get("/", HTTP_CF_CONNECTING_IP="41.33.1.1", HTTP_X_FORWARDED_FOR="41.33.1.1, 10.200.0.7")
        second = RequestFactory().get("/", HTTP_CF_CONNECTING_IP="197.45.2.2", HTTP_X_FORWARDED_FOR="197.45.2.2, 10.200.0.7")
        self.assertEqual(client_address(first), "41.33.1.1")
        self.assertEqual(client_address(second), "197.45.2.2")
        limit = _NewCopyLimit(limit=1, window=3600)
        self.assertTrue(limit.allow(client_address(first), now=1000))
        self.assertTrue(limit.allow(client_address(second), now=1000))


class SwitchTests(TestCase):
    def test_only_a_sqlite_showcase_with_sandboxes_on(self):
        self.assertFalse(enabled())
        with override_settings(DEMO_MODE=True, DEMO_SANDBOXES=False):
            self.assertFalse(enabled())
        with override_settings(DEMO_MODE=False, DEMO_SANDBOXES=True):
            self.assertFalse(enabled())
        if settings.DATABASES["default"]["ENGINE"].endswith("sqlite3"):
            with override_settings(DEMO_MODE=True, DEMO_SANDBOXES=True):
                self.assertTrue(enabled())
        # Only the ENGINE value that enabled() reads is changed, and put back after. Overriding the DATABASES
        # setting itself would close the connections, in the middle of this test's transaction.
        with override_settings(DEMO_MODE=True, DEMO_SANDBOXES=True), \
                mock.patch.dict(settings.DATABASES["default"], {"ENGINE": "django.db.backends.postgresql"}):
            self.assertFalse(enabled())

    def test_a_real_install_never_gets_a_copy(self):
        response = self.client.post("/login/", {"username": "x", "password": "y"})
        self.assertNotIn(COOKIE, response.cookies)


# The whole thing as it runs on the demo server: a real template built by the
# start script's commands, real requests through every middleware, two testers.
DRIVER = r"""
import hashlib, json, os, sqlite3, sys
import django
django.setup()
from django.core.management import call_command
from django.test import Client
from django.test.utils import setup_test_environment

setup_test_environment()
call_command("migrate", verbosity=0, interactive=False)
call_command("prepare_demo", verbosity=0)
call_command("prepare_demo_fresh", verbosity=0)
call_command("migrate", database="feedback", verbosity=0, interactive=False)
template, boxes = os.environ["SQLITE_PATH"], os.environ["DEMO_SANDBOX_DIR"]
digest = lambda: hashlib.sha256(open(template, "rb").read()).hexdigest()
before = digest()
copies = lambda: sorted(name for name in os.listdir(boxes) if name.endswith(".sqlite3"))
def invoices(sandbox):
    with sqlite3.connect(os.path.join(boxes, sandbox + ".sqlite3")) as db:
        return db.execute("select count(*) from sales_salesinvoice").fetchone()[0]
out = {}
a, b, c = Client(), Client(), Client()
out["anon_login_page"] = a.get("/login/").status_code
out["anon_health"] = a.get("/healthz/").status_code
out["copies_after_browsing"] = len(copies())
login = a.post("/login/", {"username": "owner", "password": "Demo-pass-1"})
out["a_login"] = [login.status_code, "hesba_sandbox" in login.cookies]
out["a_dashboard"] = a.get("/dashboard/").status_code
restart = b.post("/demo/restart/", {"lang": "ar"})
out["b_restart"] = [restart.status_code, restart.headers.get("Location", "")]
out["b_activity"] = b.get("/setup/activity/?lang=ar").status_code
out["copies_two_testers"] = len(copies())
out["a_dashboard_after_b"] = a.get("/dashboard/", follow=False).status_code
a_id = a.cookies["hesba_sandbox"].value.split(":")[0].split(".")[0]
b_id = b.cookies["hesba_sandbox"].value.split(":")[0].split(".")[0]
out["invoices"] = [invoices(a_id), invoices(b_id)]
import time
started = time.time()
again = a.post("/demo/restart/", {"lang": "ar"})
seconds = time.time() - started
new_a = a.cookies["hesba_sandbox"].value.split(":")[0].split(".")[0]
out["after_a_restart"] = [again.status_code, new_a != a_id, os.path.exists(os.path.join(boxes, a_id + ".sqlite3")),
                          invoices(new_a), a.get("/setup/activity/?lang=ar").status_code,
                          b.get("/setup/activity/?lang=ar").status_code, len(copies())]
out["restart_seconds"] = seconds
with sqlite3.connect(os.path.join(boxes, new_a + ".sqlite3")) as db:
    out["fresh_owner_and_setup"] = [db.execute("select count(*) from auth_user where username='owner'").fetchone()[0],
                                    db.execute("select setup_completed_at is not null from settings_core_clientprofile where is_active").fetchone()[0]]
c.cookies["hesba_sandbox"] = "forged-value-that-is-not-signed"
out["forged"] = [c.get("/login/").status_code, len(copies())]
note = c.post("/demo/feedback/send/", {"message": "الزرار مش واضح", "lang": "ar", "path": "/login/"})
out["anon_note"] = [note.status_code, len(copies())]
note = b.post("/demo/feedback/send/", {"message": "اختيار النشاط سهل", "lang": "ar", "mood": "great"})
out["b_note"] = note.status_code
from feedback.models import Feedback
out["notes"] = sorted((n.sandbox == b_id, n.message) for n in Feedback.objects.all())
out["template_unchanged"] = digest() == before
print("RESULT" + json.dumps(out, ensure_ascii=False))
"""


class EndToEndTests(SimpleTestCase):
    def test_two_testers_never_touch_each_other_or_the_template(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {key: value for key, value in os.environ.items() if not key.startswith(("DATABASE_", "POSTGRES_", "FEEDBACK_"))}
            env.update({
                "DJANGO_SETTINGS_MODULE": "config.settings",
                "DATABASE_BACKEND": "sqlite",
                "DEMO_MODE": "True",
                "DEMO_SANDBOXES": "True",
                "DEBUG": "True",
                "SQLITE_PATH": str(Path(folder) / "demo.sqlite3"),
                "DEMO_SANDBOX_DIR": str(Path(folder) / "boxes"),
                "FEEDBACK_SQLITE_PATH": str(Path(folder) / "feedback.sqlite3"),
            })
            # A guard against a hang only: the build (migrate + two demo builds) grows with every app and took ~170 s locally
            # and over 300 s on a slow CI runner (#426). How fast a restart is stays pinned below (under 3 s).
            done = subprocess.run([sys.executable, "-c", DRIVER], cwd=settings.BASE_DIR, env=env,
                                  capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        out = json.loads(done.stdout.rsplit("RESULT", 1)[1])
        # Just looking around makes no copy, and the read-only template serves it.
        self.assertEqual((out["anon_login_page"], out["anon_health"], out["copies_after_browsing"]), (200, 200, 0))
        self.assertEqual(out["a_login"], [302, True])
        self.assertEqual(out["a_dashboard"], 200)
        # B starts over in a copy of their own; A's shop and sign-in are untouched.
        self.assertEqual(out["b_restart"], [302, "/setup/activity/?lang=ar"])
        self.assertEqual(out["b_activity"], 200)
        self.assertEqual(out["copies_two_testers"], 2)
        self.assertEqual(out["a_dashboard_after_b"], 200)
        a_invoices, b_invoices = out["invoices"]
        self.assertGreater(a_invoices, 0)
        self.assertEqual(b_invoices, 0)
        # A starting over swaps A onto a copy of the emptied demo, at once; B carries on.
        self.assertEqual(out["after_a_restart"], [302, True, False, 0, 200, 200, 2])
        self.assertLess(out["restart_seconds"], 3)
        self.assertEqual(out["fresh_owner_and_setup"], [1, 0])
        # A forged cookie is ignored, and a note needs no copy of its own.
        self.assertEqual(out["forged"], [200, 2])
        self.assertEqual(out["anon_note"], [200, 2])
        self.assertEqual(out["b_note"], 200)
        self.assertEqual(out["notes"], [[False, "الزرار مش واضح"], [True, "اختيار النشاط سهل"]])
        self.assertTrue(out["template_unchanged"])


class PrepareFreshCommandTests(SimpleTestCase):
    def test_refused_off_a_showcase_and_skipped_on_postgresql(self):
        from io import StringIO

        from django.core.management import CommandError, call_command

        with override_settings(DEMO_MODE=False), self.assertRaisesMessage(CommandError, "DEMO_MODE"):
            call_command("prepare_demo_fresh")
        # A PostgreSQL demo's build must not fail on it (build.sh runs it on every showcase).
        # Only what the command reads is replaced, in its own module: overriding the DATABASES setting
        # would reset the process's connections (under --parallel, the worker's test database with them).
        postgres = SimpleNamespace(DEMO_MODE=True, DATABASES={"default": {"ENGINE": "django.db.backends.postgresql", "NAME": "demo"}})
        out = StringIO()
        with mock.patch("settings_core.management.commands.prepare_demo_fresh.settings", postgres):
            call_command("prepare_demo_fresh", "--force", stdout=out)
        self.assertIn("nothing to build", out.getvalue())
