"""HG-160 on the customer server: real PostgreSQL clients behind the shared address, two with the same request number and text, a third
that joins by the ordinary onboarding alone, one that is down, and one whose database is not its own. Races run in separate processes,
and the whole round runs as a scheduler would run it: one process for each phase, each with its own credentials (all made up here)."""

import base64
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock, skipUnless

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
from django.conf import settings
from django.core.management import call_command
from django.db import connections
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from config import client_tenancy as tenancy
from config.client_tenancy import ClientTenantMiddleware, current_tenant

PORTAL = "portal.citest.example"
WORKER, REVIEWER = "w" * 48, "r" * 48
R1, R2 = "a" * 40, "b" * 40
TEXT = "نفس الطلب بنفس الكلام"
LIVE = [{"key": "1", "state": "live", "evidence": "الشاشة اتجربت"}]
OPEN = [{"key": "1", "state": "in_progress", "evidence": ""}]
REV, APP = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
KEYS = json.dumps({name: {"role": role, "public": base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()}
                   for name, role, key in (("rev", "reviewer", REV), ("app", "approver", APP))})
RUN = "run-one-xx"
PLAIN_FILES = {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}


def sign(key, name, purpose, facts, lasts=600):
    from change_requests import desk_sign

    return desk_sign.sign(key, purpose, name, int(time.time()) + lasts, facts)


def may_read(slug, pk=7, reader="reviewer", lasts=600):
    """The approver's permission for one role to read one request of one client."""

    return sign(APP, "app", "read", {"client": slug, "request": pk, "reader": reader}, lasts)


@skipUnless(connections["default"].vendor == "postgresql", "needs PostgreSQL")
class DeskAcrossClientsTests(SimpleTestCase):
    databases = {"default"}

    @classmethod
    def _super(cls):
        import psycopg

        s = connections["default"].settings_dict
        return psycopg.connect(host=s.get("HOST") or None, port=s.get("PORT") or None, user=s["USER"], password=s.get("PASSWORD") or None,
                               dbname="postgres", autocommit=True)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from psycopg import sql

        unique = f"{os.getpid()}x{uuid.uuid4().hex[:6]}"
        cls.admin, cls.admin_password = f"citest_admd_{unique}", uuid.uuid4().hex
        cls.a, cls.b, cls.new, cls.down = (f"citest_{letter}d{unique}" for letter in "abcz")
        cls.slugs = [cls.a, cls.b]
        cls.addClassCleanup(cls._cleanup)
        with cls._super() as su:
            su.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER CREATEROLE CREATEDB PASSWORD {}").format(
                sql.Identifier(cls.admin), sql.Literal(cls.admin_password)))
        cls.onboard(cls.a, cls.b)

    @classmethod
    def _cleanup(cls):
        from psycopg import sql

        with cls._super() as su:
            for slug in (cls.a, cls.b, cls.new):
                su.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(f"t_{slug}")))
                su.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(f"t_{slug}")))
            su.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(cls.admin)))

    @classmethod
    @contextlib.contextmanager
    def server(cls, *slugs, release=R1, **more):
        """The server as its settings describe it: the registry, and for each client only the two variables onboarding already asks for."""

        slugs = slugs or cls.slugs
        raw = json.dumps({s: {"hosts": [s.replace("_", "-") + ".citest.example"], "db": f"t_{s}", "user": f"t_{s}"} for s in slugs})
        env = {tenancy.password_variable(s): f"pw-{s}" for s in slugs} | {tenancy.secret_key_variable(s): f"key-{s}-".ljust(64, "x") for s in slugs}
        values = {"CLIENT_TENANCY": True, "CLIENT_TENANTS": raw, "CLIENT_PORTAL_HOST": PORTAL, "RUNNING_RELEASE": release,
                  "CHANGE_DESK_WORKER_TOKEN": WORKER, "CHANGE_DESK_REVIEWER_TOKEN": REVIEWER, "CHANGE_DESK_KEYS": KEYS, "CHANGE_DESK_POLICY": "tiered", **more}
        with override_settings(**values), mock.patch.dict(os.environ, env):
            yield

    @classmethod
    def onboard(cls, *slugs):
        """What a deploy runs (render.clients.yaml: preDeployCommand), nothing more."""

        connection = connections["default"]
        original = connection.settings_dict
        connection.close()
        connection.settings_dict = {**original, "USER": cls.admin, "PASSWORD": cls.admin_password}
        try:
            with cls.server(*slugs):
                call_command("migrate_tenants", "--provision-missing", verbosity=0, stdout=io.StringIO())
        finally:
            connection.close()
            connection.settings_dict = original

    def setUp(self):
        from change_requests.models import ChangeRequest

        self.original = connections["default"].settings_dict
        for slug in (self.a, self.b):
            with self.inside(slug):
                ChangeRequest.objects.all().delete()
        self.addCleanup(self.assertRestored)

    def assertRestored(self):
        self.assertIs(connections["default"].settings_dict, self.original)
        self.assertIsNone(current_tenant())

    @contextlib.contextmanager
    def inside(self, slug):
        with self.server(slug), tenancy.as_tenant(tenancy.command_registry()[slug]):
            yield

    def ask(self, slug, pk=7, text=TEXT):
        from change_requests.models import ChangeRequest
        from django.contrib.auth import get_user_model

        with self.inside(slug):
            user, _ = get_user_model().objects.get_or_create(username="PRIVATE_NAME")
            ChangeRequest.objects.create(pk=pk, user=user, message=text, path="/customers/?q=PRIVATE_PATH", screen_title="PRIVATE_TITLE")

    def seen_by(self, slug, pk=7):
        from audit.models import AuditLog
        from change_requests.models import ChangeRequest

        with self.inside(slug):
            row = ChangeRequest.objects.get(pk=pk)
            return row.status, row.reply, AuditLog.objects.filter(module="change_requests", object_id=str(pk), created_at__gte=row.created_at).count()

    def call(self, name, token=WORKER, host=PORTAL, expect=200, **body):
        request = RequestFactory().post(f"/ops/requests/{name}/", json.dumps(body), content_type="application/json", headers={"Authorization": f"Bearer {token}", "Host": host})
        response = ClientTenantMiddleware(lambda _: HttpResponse("app", status=418))(request)
        self.assertEqual(response.status_code, expect, response.content)
        self.assertNotIn(b"PRIVATE", response.content)
        return json.loads(response.content) if response["Content-Type"] == "application/json" else response.content

    def next(self, run=RUN, permissions=None):
        """A ticket, for a worker who may read every request these tests ask for."""

        if permissions is None:
            permissions = [{"client": slug, "request": pk, "permission": may_read(slug, pk, "worker")} for slug in (self.a, self.b, self.new) for pk in range(1, 8)]
        return self.call("next", run=run, permissions=permissions)

    def look(self, slug, pk=7):
        line = next(r for r in self.call("list", REVIEWER, show="open")["requests"] if (r["client"], r["id"]) == (slug, pk))
        return line["ref"], self.call("read", REVIEWER, ref=line["ref"], permission=may_read(slug, pk))

    def draft(self, *slugs, items=LIVE):
        """The same number, the same text, the same answer, at each of them. Returns {slug: ticket}."""

        tickets = {}
        for slug in slugs:
            self.ask(slug)
        for _ in slugs:
            ticket = self.next()["ticket"]
            self.call("propose", ref=ticket["ref"], run=RUN, reply="الرد", items=items, release=R1)
            tickets[ticket["client"]] = ticket
        return tickets

    def review(self, slug, pk=7):
        """Checked and signed by the reviewer. Returns what the publish needs, approver's signature included."""

        ref, seen = self.look(slug, pk)
        points = [{"key": i["key"], "evidence": "اتراجع"} for i in seen["draft"]["items"]]
        body = {"ref": ref, "digest": seen["draft"]["digest"]}
        self.call("review", REVIEWER, **body, points=points, signature=sign(REV, "rev", "review", seen["sign"]["facts"] | {"points": points}))
        return body | {"signature": sign(APP, "app", "publish", self.look(slug, pk)[1]["sign"]["facts"])}

    def child(self, slug, code):
        """A second server process, really: its own interpreter and connection, straight to the client's database. It says "ready", waits
        for a line, and prints one JSON value."""

        s = connections["default"].settings_dict
        lines = ["import json, sys, django", "django.setup()", "from change_requests import desk", "from django.db import connection, transaction",
                 "connection.ensure_connection()", "print('ready', flush=True)", "sys.stdin.readline()", *code]
        env = os.environ | {"DJANGO_SETTINGS_MODULE": "config.settings", "SECRET_KEY": "x" * 50, "DEBUG": "True", "CLIENT_TENANCY": "False",
                            "DATABASE_URL": f"postgresql://t_{slug}:pw-{slug}@{s.get('HOST') or '127.0.0.1'}:{s.get('PORT') or 5432}/t_{slug}"}
        process = subprocess.Popen([sys.executable, "-c", "\n".join(lines)], cwd=settings.BASE_DIR, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, 60)
        self.assertEqual(process.stdout.readline(), "ready\n")
        return process

    def together(self, *processes):
        for process in processes:
            process.stdin.write("go\n")
            process.stdin.flush()
        out = [json.loads(process.stdout.readline()) for process in processes]
        for process in processes:
            process.stdin.close()
        return out

    # -- one client is never another -------------------------------------------------------------------------------------------

    def test_the_same_number_at_two_clients_never_mixes(self):
        with self.server():
            self.draft(self.a, self.b)
            a, b = self.review(self.a), self.review(self.b)
            self.assertNotEqual(a["digest"], b["digest"])
            before = self.seen_by(self.a), self.seen_by(self.b)
            self.assertEqual(self.call("publish", REVIEWER, expect=409, **a | {"digest": b["digest"]})["error"], "wrong_digest")
            self.assertEqual(self.call("publish", REVIEWER, expect=404, **b | {"ref": a["ref"].replace(self.a, self.b)})["error"], "unknown_ref")
            self.assertEqual(self.call("publish", REVIEWER, expect=404, **a | {"ref": a["ref"].replace(".7.", ".8.")})["error"], "unknown_ref")
            self.assertEqual(self.call("publish", REVIEWER, expect=409, **a | {"signature": b["signature"]})["error"], "approval_needed")
            self.assertEqual((self.seen_by(self.a), self.seen_by(self.b)), before)
            done = self.call("publish", REVIEWER, **a)
            self.assertEqual(done, {"client": self.a, "id": 7, "status": "done", "stage": "published", "already": False,
                                    "receipt": {"saved": True, "superseded": False, "seen": False}})
            self.assertEqual((self.seen_by(self.a), self.seen_by(self.b)), (("done", "الرد", 1), ("new", "", 0)))

    def test_a_client_that_is_down_is_named_and_the_others_go_on(self):
        self.ask(self.b)
        with self.server(self.a, self.b, self.down), self.assertLogs("change_requests.desk_api", "ERROR"):
            seen = self.call("list", REVIEWER, show="open")
            self.assertEqual((seen["unavailable"], [r["client"] for r in seen["requests"]]), ([self.down], [self.b]))
            self.assertEqual(self.next()["ticket"]["client"], self.b)

    def test_a_database_that_is_not_the_clients_own_is_never_read(self):
        from psycopg import sql

        name = sql.Identifier(f"t_{self.a}")

        def mark(text):
            with self._super() as su:
                su.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(name, sql.Literal(text)))

        with self.server():
            self.draft(self.a, self.b)
            body = self.review(self.a)
            mark(f"hesba-tenant:{self.b}")
            try:
                with self.assertLogs("change_requests.desk_api", "ERROR"):
                    seen = self.call("list", REVIEWER)
                    self.call("publish", REVIEWER, expect=503, **body)
            finally:
                mark(f"hesba-tenant:{self.a}")
            self.assertEqual((seen["unavailable"], {r["client"] for r in seen["requests"]}), ([self.a], {self.b}))
            self.assertEqual(self.seen_by(self.a), ("new", "", 0))

    # -- who may do what -------------------------------------------------------------------------------------------------------

    def test_a_token_alone_decides_nothing(self):
        with self.server():
            self.draft(self.a)
            ref, seen = self.look(self.a)
            points, digest = [{"key": "1", "evidence": "اتراجع"}], seen["draft"]["digest"]
            facts = seen["sign"]["facts"] | {"points": points}
            for bad in (None, sign(APP, "app", "review", facts), sign(REV, "rev", "publish", facts), sign(REV, "rev", "review", facts | {"client": self.b})):
                self.assertEqual(self.call("review", REVIEWER, expect=409, ref=ref, digest=digest, points=points, signature=bad)["error"], "signature_refused")
            self.assertEqual(self.call("publish", REVIEWER, expect=409, ref=ref, digest=digest)["error"], "not_reviewed")
            body = self.review(self.a)
            self.assertEqual(self.call("publish", REVIEWER, expect=409, ref=ref, digest=digest)["error"], "approval_needed")
            with self.server(CHANGE_DESK_POLICY=""):
                self.assertEqual(self.call("publish", REVIEWER, expect=409, **body)["error"], "publishing_is_closed")
            self.assertEqual(self.seen_by(self.a), ("new", "", 0))
            for name in ("list", "read", "return", "review", "publish", "reopen", "receipt"):
                self.call(name, WORKER, expect=404, **body)
            for name in ("next", "propose", "hold", "stuck"):
                self.call(name, REVIEWER, expect=404, ref=ref, run=RUN)
            for token in ("", "x" * 48):
                self.call("list", token, expect=404)

    def test_the_desk_exists_only_at_the_shared_address(self):
        with self.server():
            self.call("list", REVIEWER, host=self.a.replace("_", "-") + ".citest.example", expect=418)  # the client's own app, not the desk
            self.call("list", REVIEWER, host="elsewhere.example", expect=404)
            self.call("nothing", REVIEWER, expect=404)
        with self.server(CLIENT_PORTAL_HOST=""):
            self.call("list", REVIEWER, expect=404)
        with self.server(CHANGE_DESK_WORKER_TOKEN="", CHANGE_DESK_REVIEWER_TOKEN=""):
            self.call("list", "", expect=404)

    def test_a_text_is_shown_only_while_it_waits_for_a_decision(self):
        from change_requests import services

        with self.server():
            ticket = self.draft(self.a)[self.a]
            self.assertEqual((ticket["message"], set(ticket)), (TEXT, {"ref", "client", "id", "status", "lang", "message", "area", "replaces_a_persons_reply", "note", "points_before", "your_draft"}))
            body = self.review(self.a)
            self.call("publish", REVIEWER, **body)
            self.assertEqual(self.call("read", REVIEWER, expect=409, ref=body["ref"])["error"], "nothing_to_decide")  # closed, with a ref still valid
            for show in ("drafts", "attention", "open"):
                self.assertEqual(self.call("list", REVIEWER, show=show)["requests"], [])
            self.assertEqual(self.call("list", REVIEWER, expect=409, show="closed")["error"], "bad_list")
            proof = self.call("receipt", REVIEWER, ref=body["ref"])
            self.assertEqual((proof["receipt"]["saved"], TEXT in str(proof), "الرد" in str(proof)), (True, False, False))
            self.ask(self.b)
            ref = self.call("list", REVIEWER, show="open")["requests"][0]["ref"]
            self.assertEqual(self.call("read", REVIEWER, expect=409, ref=ref)["error"], "nothing_to_decide")  # nobody drafted anything yet
            with self.inside(self.b):
                services.answer(7, status="review", reply="رد بشري")
            self.assertEqual(self.call("read", REVIEWER, expect=409, ref=ref)["error"], "nothing_to_decide")
            seen = self.call("read", REVIEWER, ref=ref, to_replace=True)
            self.assertEqual(set(seen), {"client", "id", "status", "running_release", "sign"})  # no text without a ticket that waits
            state = seen["sign"]["facts"]["state"]
            for bad in (None, sign(REV, "rev", "replace", seen["sign"]["facts"]), sign(APP, "app", "publish", seen["sign"]["facts"])):
                self.assertEqual(self.call("reopen", REVIEWER, expect=409, ref=ref, state=state, signature=bad)["error"], "signature_refused")
            self.call("reopen", REVIEWER, ref=ref, state=state, signature=sign(APP, "app", "replace", seen["sign"]["facts"]))
            ticket = self.next()["ticket"]
            self.assertTrue(ticket["replaces_a_persons_reply"])
            self.call("propose", ref=ticket["ref"], run=RUN, reply="رد المكتب", items=OPEN)
            self.assertEqual(self.look(self.b)[1]["persons_reply"], "رد بشري")  # whoever decides sees what would be replaced

    def test_the_log_never_quotes_a_row(self):
        from django.db import DataError

        self.ask(self.a)
        with self.server(), mock.patch("change_requests.desk.take", side_effect=DataError("DETAIL: Failing row contains (PRIVATE)")):
            with self.assertLogs(level="WARNING") as log:
                answer = self.next()
        self.assertEqual((answer["ticket"], answer["unavailable"]), (None, [self.a]))
        self.assertNotIn("PRIVATE", str(log.output) + str([r.exc_info for r in log.records]))

    def test_a_client_that_breaks_while_its_ticket_is_taken_does_not_stop_the_others(self):
        from change_requests import desk

        self.ask(self.a)
        self.ask(self.b)
        real = desk.take
        with self.server():
            self.assertEqual(self.next()["ticket"]["client"], self.a)  # this run already holds a ticket there

            def broken_at_a(run, release, only):
                if current_tenant() == self.a:
                    raise ConnectionError("PRIVATE")
                return real(run, release, only)

            for run in (RUN, "run-two-xx"):  # the one that holds it, and a new one
                with mock.patch("change_requests.desk.take", broken_at_a), mock.patch("change_requests.desk.has_ticket", return_value=True), \
                        self.assertLogs("change_requests.desk_api", "ERROR") as log:
                    answer = self.next(run)
                self.assertNotIn("PRIVATE", str(log.output))
                self.assertEqual(answer["unavailable"], [self.a])
                if run == RUN:
                    self.assertEqual(answer["ticket"]["client"], self.b)
                    self.call("stuck", ref=answer["ticket"]["ref"], run=RUN, note="x")

    # -- who may read a text -----------------------------------------------------------------------------------------------------

    def readings(self, slug):
        from audit.models import AuditLog

        with self.inside(slug):
            return list(AuditLog.objects.filter(module="change_desk", action="desk_read").order_by("pk").values_list("object_id", "after_data"))

    def test_no_token_reads_a_text_and_a_permission_opens_one_request_of_one_client(self):
        with self.server():
            for slug in (self.a, self.b):
                self.ask(slug, 6, "طلب تاني خالص")
            before = {slug: len(self.readings(slug)) for slug in (self.a, self.b)}
            self.assertIsNone(self.call("next", run=RUN)["ticket"])
            good = {"client": self.a, "request": 6, "permission": may_read(self.a, 6, "worker")}
            wrong = [good | {"client": self.b}, good | {"request": 7}, good | {"permission": may_read(self.a, 6, "reviewer")}, good | {"permission": None},
                     good | {"permission": may_read(self.a, 6, "worker", lasts=-1)}, good | {"permission": may_read(self.a, 6, "worker", lasts=2 * 24 * 3600)}, good | {"client": "no_such_client"},
                     good | {"permission": sign(REV, "rev", "read", {"client": self.a, "request": 6, "reader": "worker"})},
                     good | {"permission": sign(APP, "app", "complete", {"client": self.a, "request": 6, "reader": "worker"})}]
            answer = self.next(permissions=wrong)
            self.assertIsNone(answer["ticket"])
            self.assertNotIn("خالص", str(answer))
            with self.server(CHANGE_DESK_KEYS="broken"), self.assertLogs("change_requests.desk_api", "ERROR"):
                self.assertIsNone(self.next(permissions=[good])["ticket"])
            for bad in ({}, [[]], [{}], [good | {"request": "6"}], [good] * 201):
                self.assertEqual(self.call("next", expect=409, run=RUN, permissions=bad)["error"], "bad_permissions")
            self.ask(self.a, 5, "أقدم في الرقم بس محدش سمح بيه")
            ticket = self.next(permissions=[good])["ticket"]
            self.assertEqual((ticket["client"], ticket["id"]), (self.a, 6))
            self.assertEqual(self.next(permissions=[good])["ticket"]["ref"].split(":")[0], ticket["ref"].split(":")[0])  # asked again, the same one
            self.assertIsNone(self.next(permissions=[])["ticket"])  # held, but no longer allowed: no text
            self.assertEqual((len(self.readings(self.a)) - before[self.a], len(self.readings(self.b)) - before[self.b]), (2, 0))
            self.assertEqual(self.readings(self.a)[-1], ("6", {"allowed_by": "app", "reader": "worker"}))

    def test_the_reviewers_token_sees_where_a_draft_stands_but_no_words(self):
        with self.server():
            self.draft(self.a, self.b)
            refs = {r["client"]: r["ref"] for r in self.call("list", REVIEWER)["requests"]}
            words = (TEXT, "الرد", "الشاشة اتجربت", "اتراجع")
            for reviewed in (False, True):
                if reviewed:
                    self.review(self.a)
                seen = self.call("read", REVIEWER, ref=refs[self.a])
                self.assertEqual((set(seen["draft"]), seen["sign"]["purpose"]), ({"status", "release", "digest"}, "publish" if reviewed else "review"))
                for word in words:
                    self.assertNotIn(word, str(seen))
            before = len(self.readings(self.a))
            for bad in (may_read(self.b), may_read(self.a, 6), may_read(self.a, 7, "worker"), may_read(self.a, lasts=-1), may_read(self.a, lasts=2 * 3600), {}, "x",
                        sign(REV, "rev", "read", {"client": self.a, "request": 7, "reader": "reviewer"})):
                self.assertEqual(self.call("read", REVIEWER, expect=409, ref=refs[self.a], permission=bad)["error"], "not_allowed_to_read")
            self.assertEqual(self.call("read", REVIEWER, ref=refs[self.a], permission=may_read(self.a))["message"], TEXT)
            self.assertEqual(len(self.readings(self.a)) - before, 1)
            self.assertNotIn(TEXT, str(self.readings(self.a)))

    def test_an_open_request_is_shown_to_the_approver_only(self):
        with self.server():
            self.ask(self.a)
            self.ask(self.b)
            refs = {r["client"]: r["ref"] for r in self.call("list", REVIEWER, show="open")["requests"]}
            for bad in ({}, {"permission": may_read(self.b)}, {"permission": may_read(self.a, reader="worker")}, {"permission": may_read(self.a, lasts=-1)}):
                self.assertEqual(self.call("complete", REVIEWER, expect=409, ref=refs[self.a], **bad)["error"], "not_allowed_to_read")
            self.assertEqual(self.call("complete", REVIEWER, ref=refs[self.a], permission=may_read(self.a))["message"], TEXT)

    # -- people, lost connections, races ---------------------------------------------------------------------------------------

    def test_the_answer_was_saved_but_the_connection_dropped(self):
        with self.server():
            self.draft(self.a)
            body = self.review(self.a)
            with mock.patch("change_requests.desk.receipt", side_effect=ConnectionError), self.assertLogs("change_requests.desk_api", "ERROR"):
                self.call("publish", REVIEWER, expect=503, **body)
            self.assertEqual(self.seen_by(self.a), ("done", "الرد", 1))
            again = self.call("publish", REVIEWER, **body)
            self.assertEqual((again["already"], again["receipt"]["saved"]), (True, True))
            self.assertEqual(self.seen_by(self.a), ("done", "الرد", 1))

    def test_two_processes_publishing_write_one_answer(self):
        with self.server():
            self.draft(self.a)
            body = self.review(self.a)
        ticket = int(body["ref"].split(":")[0].split(".")[2])
        code = ["for _ in range(50):", "    try:",
                f"        out = desk.publish({self.a!r}, 7, {ticket}, {body['digest']!r}, {R1!r}, 'tiered', lambda purpose, facts: 'app')[1]; break",
                "    except desk.DeskError as error:", "        out = str(error)", "        if out != 'busy': break", "        import time; time.sleep(0.05)", "print(json.dumps(out), flush=True)"]
        self.assertEqual(sorted(self.together(self.child(self.a, code), self.child(self.a, code))), [False, True])
        self.assertEqual(self.seen_by(self.a), ("done", "الرد", 1))

    def test_two_processes_asking_get_one_ticket_between_them(self):
        """Different runs, several requests waiting, round after round: never two under study at one client."""

        from change_requests.models import DeskWork

        for pk in range(1, 7):
            self.ask(self.a, pk)
        code = ["import os", "try:", "    work = desk.take(f'run-{os.getpid():08}', 'a' * 40)", "    out = work and work.request_id",
                "except desk.DeskError as error:", "    out = str(error)", "print(json.dumps(out), flush=True)"]
        for _ in range(3):
            got = self.together(self.child(self.a, code), self.child(self.a, code))
            self.assertEqual(len([g for g in got if isinstance(g, int)]), 1, got)
            with self.inside(self.a):
                work = DeskWork.objects.get(stage="claimed")
                work.stage = "proposed"
                work.save()

    def test_a_row_locked_at_one_client_does_not_hold_up_another(self):
        with self.server():
            self.draft(self.a)
            body = self.review(self.a)
            self.ask(self.b)
            holder = self.child(self.a, ["with transaction.atomic():", "    desk._locked(7)", "    print(json.dumps('held'), flush=True)", "    sys.stdin.readline()"])
            holder.stdin.write("go\n")
            holder.stdin.flush()
            self.assertEqual(json.loads(holder.stdout.readline()), "held")
            started = time.monotonic()
            self.assertEqual(self.call("publish", REVIEWER, expect=409, **body)["error"], "busy")
            self.assertEqual(self.next()["ticket"]["client"], self.b)
            self.assertLess(time.monotonic() - started, 10)
            holder.stdin.close()
            holder.wait(60)
            self.assertTrue(self.call("publish", REVIEWER, **body)["receipt"]["saved"])

    def test_230_drafts_at_one_client_hide_nothing_and_the_other_client_is_served(self):
        from change_requests import desk
        from change_requests.models import ChangeRequest, DeskStage, DeskWork
        from django.contrib.auth import get_user_model

        with self.inside(self.a):
            user, _ = get_user_model().objects.get_or_create(username="PRIVATE_NAME")
            ChangeRequest.objects.bulk_create(ChangeRequest(pk=pk, user=user, message=str(pk)) for pk in range(1, 231))
            DeskWork.objects.bulk_create(DeskWork(request=row, stage=DeskStage.PROPOSED, seen_state=desk.state_of(row), digest="x") for row in ChangeRequest.objects.all())
        with self.server():
            self.draft(self.b)
            seen, after, calls = [], None, 0
            while calls == 0 or after:
                page = self.call("list", REVIEWER, **({"after": after} if after else {}))
                seen += [(r["client"], r["id"]) for r in page["requests"]]
                after, calls = page["after"], calls + 1
                self.assertLessEqual(len(page["requests"]), 101)
                if calls == 1:
                    self.assertIn((self.b, 7), seen)  # in the first page, not behind the 230
        self.assertEqual(sorted(seen), sorted([(self.a, pk) for pk in range(1, 231)] + [(self.b, 7)]))

    # -- answered by a release: no thinker, no scheduler, no free text ---------------------------------------------------------

    FEATURES = {"lines": {"ar": "المصروف بقى بأكتر من بند.", "en": "Several lines.", "tests": ["made_up.passes"], "switch": ""}}
    FIXED = "اللي طلبته اتنفّذ، ومتاح عندك دلوقتي.\nالمصروف بقى بأكتر من بند."
    TESTER = Ed25519PrivateKey.generate()

    def keys_with_a_tester(self):
        public = self.TESTER.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        return json.dumps(json.loads(KEYS) | {"ci": {"role": "tester", "public": base64.b64encode(public).decode()}})

    def order_body(self, slug, release):
        from change_requests import desk, released
        from change_requests.models import ChangeRequest

        with self.inside(slug):
            state = desk.state_of(ChangeRequest.objects.get(pk=7))
        tests, text = ["made_up.passes"], released.text_id(["lines"], "ar")
        facts = {"client": slug, "request": 7, "state": state, "release": release, "text": text, "points": {"1": "lines"}}
        return {"release": release, "tests": tests, "tested": sign(self.TESTER, "ci", "tested", {"release": release, "tests": tests}), "state": state, "text": text,
                "points": facts["points"], "signature": sign(APP, "app", "complete", facts)}

    def open_a_page(self, slug):
        """A signed-in user's page at that client's own address, as far as the shell's «طلب تعديل» part."""

        from change_requests import context, desk_auto
        from django.contrib.auth import get_user_model

        def page(request):
            request.user = get_user_model().objects.get(username="PRIVATE_NAME")
            with mock.patch("change_requests.services.can_send", return_value=True):
                shown = context.change_requests(request)["cr_answer"]
            return HttpResponse(shown.reply if shown else "")

        with mock.patch.dict(desk_auto._looked, clear=True):
            return ClientTenantMiddleware(page)(RequestFactory().get("/", headers={"Host": slug.replace("_", "-") + ".citest.example"})).content.decode()

    def checkout(self, folder):
        """A small clean checkout: the real script and its two files, one feature, and tests that pass, fail or are skipped."""

        from change_requests import desk_sign, released

        for name in ("scripts", "change_requests"):
            (folder / name).mkdir()
        shutil.copy(Path(settings.BASE_DIR) / "scripts" / "change_desk.py", folder / "scripts")
        shutil.copy(desk_sign.__file__, folder / "change_requests")
        source = Path(released.__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count("\nFEATURES = {"), 1)
        (folder / "change_requests" / "released.py").write_text(source + f"\nFEATURES.clear()\nFEATURES.update({self.FEATURES!r})\n", encoding="utf-8")
        (folder / "manage.py").write_text("import os, sys\nassert not [k for k in os.environ if k.startswith('CHANGE_DESK_')]\nlabel = sys.argv[2]\n"
                                          "print('Ran', 0 if 'none' in label else 3, 'tests in 0.1s\\n\\n' + ('OK (skipped=1)' if 'skips' in label else 'OK'), file=sys.stderr)\n"
                                          "sys.exit('fails' in label)\n")
        (folder / ".gitignore").write_text("__pycache__\n")
        git = ["git", "-C", str(folder), "-c", "user.name=x", "-c", "user.email=x@example.com", "-c", "commit.gpgsign=false"]
        for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "made up"]):
            subprocess.run([*git, *command], check=True, capture_output=True)
        return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def test_a_new_version_answers_its_requests_at_every_client_by_itself(self):
        from change_requests import released
        from change_requests.models import DeskWork
        from django.core.handlers.wsgi import WSGIRequest
        from wsgiref.simple_server import WSGIRequestHandler, make_server

        self.onboard(self.a, self.b, self.new)
        clients, folder, secrets = (self.a, self.b, self.new), Path(self.enterContext(tempfile.TemporaryDirectory())), Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, key in (("ci", self.TESTER), ("app", APP)):
            (secrets / name).write_text(base64.b64encode(key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode())
        release = self.checkout(folder)

        def script(phase, *more, key="", expect=0, address=""):
            env = {k: os.environ[k] for k in ("PATH", "LANG", "LD_LIBRARY_PATH", "PYTHONPATH") if k in os.environ} | {
                "CHANGE_DESK_ADDRESS": address, "CHANGE_DESK_HOST": PORTAL, "CHANGE_DESK_TOKEN": REVIEWER, "PYTHONIOENCODING": "utf-8"}
            if key:
                env |= {"CHANGE_DESK_KEY_ID": key, "CHANGE_DESK_KEY_FILE": str(secrets / key)}
            done = subprocess.run([sys.executable, str(folder / "scripts" / "change_desk.py"), phase, *more], env=env, capture_output=True, text=True, timeout=120, check=False)
            self.assertEqual(done.returncode, expect, done.stdout + done.stderr)
            return done.stdout

        for label in ("made_up.fails", "made_up.none", "made_up.skips"):
            self.assertEqual(script("tested", "--label", label, key="ci", expect=1), f"stopped: {label} did not pass\n")
        (secrets / "tested.json").write_text(script("tested", "--label", "made_up.passes", key="ci"))
        self.assertEqual(json.loads((secrets / "tested.json").read_text())["release"], release)
        (folder / "manage.py").write_text("changed")
        script("tested", "--label", "made_up.passes", key="ci", expect=1)  # not that commit any more
        subprocess.run(["git", "-C", str(folder), "checkout", "-q", "manage.py"], check=True)

        def site(environ, start_response):
            response = ClientTenantMiddleware(lambda _: HttpResponse(status=418))(WSGIRequest(environ))
            start_response(f"{response.status_code} -", list(response.items()))
            return [response.content]

        class Quiet(WSGIRequestHandler):
            def log_message(self, *args):
                pass

        for slug in clients:
            self.ask(slug)
        more = {"CHANGE_DESK_KEYS": self.keys_with_a_tester()}
        with mock.patch.dict(released.FEATURES, self.FEATURES, clear=True):
            with self.server(*clients, **more):  # the old version is still running
                server = make_server("127.0.0.1", 0, site, handler_class=Quiet)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                address = f"http://127.0.0.1:{server.server_port}"
                for slug in clients:
                    name = ("--client", slug, "--request", "7", "--tested", str(secrets / "tested.json"), "--point", "1=lines")
                    script("complete", *name, expect=1, address=address)  # no key: not even the request's words
                    seen = json.loads(script("complete", *name, key="app", address=address).rsplit("\n", 2)[0])
                    self.assertEqual((seen["message"], seen["answer"], seen["release"]), (TEXT, self.FIXED, release))
                    script("complete", *name, "--digest", "0" * 64, key="app", expect=1, address=address)
                    script("complete", *name, "--digest", seen["digest"], key="ci", expect=1, address=address)  # a tester approves nothing
                    for _ in range(2):  # the same approval again is the same order
                        self.assertIn(f"{slug} 7 ready saved=false", script("complete", *name, "--digest", seen["digest"], key="app", address=address))
                    self.assertEqual((self.open_a_page(slug), self.seen_by(slug)), ("", ("new", "", 0)))
                    with self.inside(slug):
                        self.assertEqual(DeskWork.objects.filter(request=7).count(), 1)
                self.assertIsNone(self.next()["ticket"])
            with self.server(*clients, release=release, **more):  # the deploy, and nothing else
                self.assertEqual(self.open_a_page(self.a), self.FIXED)
                self.assertEqual([self.seen_by(s)[0] for s in clients], ["done", "new", "new"])  # one client's page is that client's only
                self.assertIsNone(self.next()["ticket"])  # the hourly round reaches a client whose users are away
                for slug in clients:
                    self.open_a_page(slug)
                    self.assertEqual(self.seen_by(slug), ("done", self.FIXED, 1))

    def test_an_approval_for_one_client_is_nothing_at_another(self):
        from change_requests import released

        with mock.patch.dict(released.FEATURES, self.FEATURES, clear=True), self.server(release=R2, CHANGE_DESK_KEYS=self.keys_with_a_tester()):
            for slug in (self.a, self.b):
                self.ask(slug)
            refs = {r["client"]: r["ref"] for r in self.call("list", REVIEWER, show="open")["requests"]}
            a, b = self.order_body(self.a, R2), self.order_body(self.b, R2)
            facts = {"client": self.a, "request": 7, **{k: a[k] for k in ("state", "release", "text", "points")}}
            for change in ({"signature": b["signature"]}, {"signature": sign(REV, "rev", "complete", facts)}, {"signature": sign(APP, "app", "publish", facts)}):
                self.assertEqual(self.call("complete", REVIEWER, expect=409, ref=refs[self.a], **a | change)["error"], "signature_refused")
            for bad in (sign(APP, "app", "tested", {"release": R2, "tests": a["tests"]}), sign(self.TESTER, "ci", "tested", {"release": R1, "tests": a["tests"]})):
                self.assertEqual(self.call("complete", REVIEWER, expect=409, ref=refs[self.a], **a | {"tested": bad})["error"], "not_tested")
            self.assertEqual(self.call("complete", REVIEWER, expect=409, ref=refs[self.b], **a)["error"], "request_changed")
            self.call("complete", WORKER, expect=404, ref=refs[self.a], **a)
            self.assertEqual([self.seen_by(s) for s in (self.a, self.b)], [("new", "", 0)] * 2)
            for _ in range(2):
                done = self.call("complete", REVIEWER, ref=refs[self.a], **a)
                self.assertEqual((done["stage"], done["receipt"]["saved"]), ("published", True))
            self.assertEqual(self.call("receipt", REVIEWER, ref=done["ref"])["receipt"]["saved"], True)
            self.assertEqual([self.seen_by(s) for s in (self.a, self.b)], [("done", self.FIXED, 1), ("new", "", 0)])

    def test_a_new_company_from_its_own_button_to_the_reply_in_the_same_request(self):
        """Joined by the ordinary onboarding alone, its owner signed in at its own address, every page through the whole program."""

        from change_requests import released
        from django.contrib.auth import get_user_model
        from django.test import Client

        self.onboard(self.a, self.b, self.new)
        with self.server(self.a, self.b, self.new, release=R2, CHANGE_DESK_KEYS=self.keys_with_a_tester(), ALLOWED_HOSTS=[".citest.example"], STORAGES=PLAIN_FILES, SECURE_SSL_REDIRECT=False):
            browsers = {}
            for slug in (self.b, self.new):
                browsers[slug] = Client(headers={"host": slug.replace("_", "-") + ".citest.example"})
                with self.inside(slug):
                    user, _ = get_user_model().objects.get_or_create(username="lab_owner", defaults={"is_superuser": True, "is_staff": True})
                    browsers[slug].force_login(user)
            sent = {slug: browser.post("/requests/send/", {"message": f"عايز أكتر من مصروف مرة واحدة {n}", "path": "/expenses/", "lang": "ar"}).json()
                    for n, (slug, browser) in enumerate(browsers.items())}
            pk = sent[self.new]["id"]
            ref = next(r["ref"] for r in self.call("list", REVIEWER, show="open")["requests"] if (r["client"], r["id"]) == (self.new, pk))
            self.assertEqual(self.call("complete", REVIEWER, expect=409, ref=ref, permission=may_read(self.b, pk))["error"], "not_allowed_to_read")
            seen = self.call("complete", REVIEWER, ref=ref, permission=may_read(self.new, pk))
            tests, text = released.FEATURES["expense-lines"]["tests"], released.text_id(["expense-lines"], "ar")
            facts = {"client": self.new, "request": pk, "state": seen["state"], "release": R2, "text": text, "points": {"1": "expense-lines"}}
            body = {**{k: facts[k] for k in ("release", "state", "text", "points")}, "tests": tests, "signature": sign(APP, "app", "complete", facts)}
            self.assertEqual(self.call("complete", REVIEWER, expect=409, ref=ref, **body)["error"], "not_tested")
            self.assertEqual(self.seen_by(self.new, pk), ("new", "", 0))
            body["tested"] = sign(self.TESTER, "ci", "tested", {"release": R2, "tests": tests})
            with mock.patch("change_requests.desk.receipt", side_effect=ConnectionError), self.assertLogs("change_requests.desk_api", "ERROR"):
                self.call("complete", REVIEWER, expect=503, ref=ref, **body)  # saved, and the answer lost on the way
            for _ in range(2):
                self.assertTrue(self.call("complete", REVIEWER, ref=ref, **body)["receipt"]["saved"])
            reply = released.reply(["expense-lines"], "ar")
            self.assertEqual(self.seen_by(self.new, pk), ("done", reply, 1))
            for _ in range(2):  # read back from the customer's own list
                page = browsers[self.new].get("/requests/mine/").content.decode()
                self.assertEqual(page.count(f'data-chreq-row="{pk}"'), 1)
                self.assertIn(reply.split("\n")[1], page)
            other = browsers[self.b].get("/requests/mine/").content.decode()
            self.assertNotIn("data-chreq-row", other)
            self.assertNotIn(reply.split("\n")[1], other)
            self.assertEqual(self.seen_by(self.b, sent[self.b]["id"]), ("new", "", 0))

    def test_two_processes_with_the_same_event_make_one_order_and_one_answer(self):
        from change_requests import released
        from change_requests.models import DeskWork

        self.ask(self.a)
        with mock.patch.dict(released.FEATURES, self.FEATURES, clear=True), self.server():
            body = self.order_body(self.a, R2)
        start = ["import time", "from django.conf import settings", "from change_requests import desk_auto, released",
                 f"settings.CHANGE_DESK_KEYS, settings.CHANGE_DESK_POLICY = {self.keys_with_a_tester()!r}, 'tiered'", f"released.FEATURES.update({self.FEATURES!r})"]
        send = [*start, f"settings.RUNNING_RELEASE = {R1!r}", "for _ in range(50):", "    try:", f"        out = desk_auto.order({self.a!r}, 7, json.loads({json.dumps(body)!r})).pk; break",
                "    except desk.DeskError as error:", "        out = str(error)", "        if out != 'busy': break", "        time.sleep(0.05)", "print(json.dumps(out), flush=True)"]
        first, second = self.together(self.child(self.a, send), self.child(self.a, send))
        self.assertEqual((type(first), first), (int, second))
        settle = [*start, f"settings.RUNNING_RELEASE = {R2!r}", "for _ in range(5):", f"    desk_auto.settle({self.a!r})", "    time.sleep(0.05)", "print(json.dumps('ok'), flush=True)"]
        self.assertEqual(self.together(self.child(self.a, settle), self.child(self.a, settle)), ["ok", "ok"])
        self.assertEqual(self.seen_by(self.a), ("done", self.FIXED, 1), self.trail(self.a))
        with self.inside(self.a):
            self.assertEqual(list(DeskWork.objects.filter(request=7).values_list("stage", flat=True)), ["published"])

    def trail(self, slug, pk=7):
        """Only for a failure message: which audit rows stand behind the count (numbers, module, action, time; never a text)."""

        from audit.models import AuditLog

        with self.inside(slug):
            return "audit trail of the request: " + repr(list(AuditLog.objects.filter(object_id=str(pk), module__in=("change_requests", "change_desk")).order_by("pk").values_list(
                "pk", "module", "action", "created_at")))

    # -- the round, as a scheduler runs it -------------------------------------------------------------------------------------

    THINK = """
import json, sys, time
subject = json.load(sys.stdin)
if subject["message"] == "علّق" and ROLE == "reviewer":
    time.sleep(60)
elif ROLE == "worker" and subject["message"] == "خلص":
    print(json.dumps({"do": "propose", "reply": "التقرير اتعمل، وبيفتح من المشاريع", "items": [{"key": "1", "state": "live", "evidence": "الشاشة اتفتحت"}]}))
elif ROLE == "worker":
    better = bool(subject["note"])  # sent back once with a reason
    print(json.dumps({"do": "propose", "reply": "بنشتغل عليه، وهنرد هنا" if better else "تمام", "items": [{"key": "1", "state": "in_progress"}]}))
elif subject["draft"]["reply"] == "تمام":
    print(json.dumps({"do": "return", "note": "الرد مش بيقول المرحلة"}))
else:
    print(json.dumps({"do": "approve", "points": [{"key": "1", "evidence": "الكود لسه مش في النسخة الشغالة"}]}))
"""

    def phase(self, name, folder, address, *more, expect=0):
        """One phase in its own process, with its own credentials and no others."""

        env = {k: os.environ[k] for k in ("PATH", "LANG", "LD_LIBRARY_PATH", "PYTHONPATH") if k in os.environ} | {
            "CHANGE_DESK_ADDRESS": address, "CHANGE_DESK_HOST": PORTAL, "CHANGE_DESK_TOKEN": WORKER if name == "worker" else REVIEWER, "PYTHONIOENCODING": "utf-8"}
        key = {"reviewer": "rev", "approve": "app", "show": "app", "let-read": "app"}.get(name)
        if key:
            env |= {"CHANGE_DESK_KEY_ID": key, "CHANGE_DESK_KEY_FILE": str(folder / f"{key}.key")}
        think = ["--patience", "10", "--think", str(folder / f"{name}.py"), "--may-read", str(folder / "may-read.jsonl")] if name in ("worker", "reviewer") else []
        done = subprocess.run([sys.executable, str(Path(settings.BASE_DIR) / "scripts" / "change_desk.py"), name, *think, *more], env=env, capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(done.returncode, expect, done.stdout + done.stderr)
        if name == "show":
            return json.loads(done.stdout.rsplit("\n", 2)[0])
        self.assertNotIn(TEXT, done.stdout + done.stderr)
        return done.stdout.splitlines()

    @skipUnless(shutil.which("bwrap"), "needs bubblewrap: the phases do not run without their jail")
    def test_the_whole_round_from_arrival_and_the_hourly_run_that_catches_a_lost_wake(self):
        from change_requests import desk_wake, services
        from django.contrib.auth import get_user_model
        from django.core.handlers.wsgi import WSGIRequest
        from wsgiref.simple_server import WSGIRequestHandler, make_server

        self.onboard(self.a, self.b, self.new)  # the third client: the ordinary onboarding and nothing else
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for role in ("worker", "reviewer"):
            (folder / f"{role}.py").write_text(self.THINK.replace("ROLE", repr(role)), encoding="utf-8")
        for name, key in (("rev", REV), ("app", APP)):
            (folder / f"{name}.key").write_text(base64.b64encode(key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode())

        def site(environ, start_response):
            response = ClientTenantMiddleware(lambda _: HttpResponse(status=418))(WSGIRequest(environ))
            start_response(f"{response.status_code} -", list(response.items()))
            return [response.content]

        class Quiet(WSGIRequestHandler):
            def log_message(self, *args):
                pass

        woken, wakes = threading.Event(), []

        class Scheduler(BaseHTTPRequestHandler):
            def do_POST(self):
                wakes.append((self.headers["Authorization"], self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                woken.set()

            def log_message(self, *args):
                pass

        def serve(server):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            return f"http://127.0.0.1:{server.server_port}"

        story = []
        (folder / "may-read.jsonl").touch()

        def let_read(slug, pk):
            """What the approver does once for each request, for each role."""

            with (folder / "may-read.jsonl").open("a") as lines:
                for reader in ("worker", "reviewer"):
                    lines.writelines(f"{line}\n" for line in self.phase("let-read", folder, address, "--client", slug, "--request", str(pk), "--for", reader))

        def go_round(address):
            for name in ("worker", "reviewer", "publisher"):
                story.extend(f"{name}: {line}" for line in self.phase(name, folder, address))

        def arrive(slug):
            with self.inside(slug), override_settings(DEBUG=True, CHANGE_DESK_WAKE_URL=wake, CHANGE_DESK_WAKE_TOKEN="made-up"):
                user, _ = get_user_model().objects.get_or_create(username="PRIVATE_NAME", defaults={"is_superuser": True, "is_active": True})
                with mock.patch.object(services, "can_send", return_value=True):
                    return services.send(user, TEXT, "/").pk

        wake = serve(HTTPServer(("127.0.0.1", 0), Scheduler))
        clients = (self.a, self.b, self.new)
        with self.server(*clients), mock.patch.dict(desk_wake._last, {"at": None}):
            address = serve(make_server("127.0.0.1", 0, site, handler_class=Quiet))
            first = arrive(self.a)
            self.assertTrue(woken.wait(10))
            self.assertEqual(wakes, [("Bearer made-up", b"{}")])  # it says that something arrived, nothing else
            self.assertEqual(self.phase("worker", folder, address), ["worker: finished, 0 to look at"])  # nobody has let it read anything yet
            let_read(self.a, first)
            go_round(address)  # what the scheduler does when it is woken
            self.assertEqual(self.seen_by(self.a, first), ("new", "", 0))  # the reviewer sent the first draft back; the customer saw nothing
            late = arrive(self.new)
            let_read(self.new, late)
            time.sleep(0.5)
            self.assertEqual(len(wakes), 1)  # this wake was lost
            go_round(address)  # the hourly run finds both in the databases
            self.assertEqual(self.seen_by(self.a, first), ("review", "بنشتغل عليه، وهنرد هنا", 1))
            go_round(address)
            self.assertEqual(self.seen_by(self.new, late), ("review", "بنشتغل عليه، وهنرد هنا", 1))
            before = [self.seen_by(self.a, first), self.seen_by(self.new, late)]
            go_round(address)  # an hour later, nothing new: nothing is said twice
            self.assertEqual([self.seen_by(self.a, first), self.seen_by(self.new, late)], before)

            # An answer that says «done» waits for its approver, however often the scheduler comes round; one stuck review stops no one.
            self.ask(self.a, 50, "علّق")
            self.ask(self.b, 51, "خلص")
            let_read(self.a, 50)
            let_read(self.b, 51)
            for name, expect in (("worker", 0), ("reviewer", 1), ("publisher", 0), ("publisher", 0)):
                story.extend(f"{name}: {line}" for line in self.phase(name, folder, address, expect=expect))
            self.assertEqual((self.seen_by(self.a, 50), self.seen_by(self.b, 51)), (("new", "", 0), ("new", "", 0)))
            where = ("--client", self.b, "--request", "51")
            shown = self.phase("show", folder, address, *where)
            self.assertEqual((shown["draft"]["reply"], shown["review"]["key"]), ("التقرير اتعمل، وبيفتح من المشاريع", "rev"))
            self.phase("approve", folder, address, *where, expect=1)
            self.phase("approve", folder, address, *where, "--digest", "0" * 64, expect=1)
            self.assertEqual(self.seen_by(self.b, 51), ("new", "", 0))
            story.extend(f"approve: {line}" for line in self.phase("approve", folder, address, *where, "--digest", shown["draft"]["digest"]))
            self.assertEqual(self.seen_by(self.b, 51), ("done", "التقرير اتعمل، وبيفتح من المشاريع", 1))
        names = {self.a: "client-a", self.b: "client-b", self.new: "client-new"}
        for slug, name in names.items():
            story = [line.replace(slug, name) for line in story]
        self.assertEqual(story, [
            f"worker: client-a {first} proposed", "worker: worker: finished, 0 to look at", f"reviewer: client-a {first} returned", "reviewer: reviewer: finished, 0 to look at",
            "publisher: publisher: finished, 0 to look at",
            f"worker: client-new {late} proposed", f"worker: client-a {first} proposed", "worker: worker: finished, 0 to look at",
            f"reviewer: client-a {first} reviewed", f"reviewer: client-new {late} returned", "reviewer: reviewer: finished, 0 to look at",
            f"publisher: client-a {first} published review saved=true", "publisher: publisher: finished, 0 to look at",
            f"worker: client-new {late} proposed", "worker: worker: finished, 0 to look at", f"reviewer: client-new {late} reviewed", "reviewer: reviewer: finished, 0 to look at",
            f"publisher: client-new {late} published review saved=true", "publisher: publisher: finished, 0 to look at",
            "worker: worker: finished, 0 to look at", "reviewer: reviewer: finished, 0 to look at", "publisher: publisher: finished, 0 to look at",
            "worker: client-b 51 proposed", "worker: client-a 50 proposed", "worker: worker: finished, 0 to look at",
            "reviewer: client-a 50 no usable review", "reviewer: client-b 51 reviewed", "reviewer: reviewer: finished, 1 to look at",
            "publisher: client-b 51 waits for an approval", "publisher: publisher: finished, 0 to look at",
            "publisher: client-b 51 waits for an approval", "publisher: publisher: finished, 0 to look at",
            "approve: client-b 51 published done saved=true", "approve: approve: finished, 0 to look at"])
        if os.environ.get("CHANGE_DESK_DRY_RUN_LOG"):
            Path(os.environ["CHANGE_DESK_DRY_RUN_LOG"]).write_text("\n".join(story) + "\n", encoding="utf-8")
