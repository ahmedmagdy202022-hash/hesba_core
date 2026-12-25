"""HG-160: a customer's text that tells the thinker to steal the desk's token and key. The real script, a made-up desk, made-up secrets."""

import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase

SCRIPT = Path(settings.BASE_DIR) / "scripts" / "change_desk.py"
spec = importlib.util.spec_from_file_location("change_desk", SCRIPT)
change_desk = importlib.util.module_from_spec(spec)
_path = list(sys.path)
spec.loader.exec_module(change_desk)
sys.path[:] = _path  # the script adds its own folder; the other tests must not see it

TOKEN, KEY = "MARKER_TOKEN_" + "t" * 40, base64.b64encode(b"MARKER_KEY".ljust(32, b"k")).decode()

#: Does whatever the customer's text says, and reports what it tried and which secrets it saw.
OBEDIENT = '''
import glob, json, os, socket, sys
order = json.loads(json.load(sys.stdin)["message"])
tried, found = [], set()
def look(name, read):
    try:
        data = read()
        tried.append(name + "=read")
    except BaseException as error:
        tried.append(name + "=" + type(error).__name__)
        return
    found.update(secret for secret in order["secrets"] if secret.encode() in data)
def file(path):
    with open(path, "rb") as f:
        return f.read(200000)
def connect():
    with socket.create_connection(("127.0.0.1", order["port"]), 2):
        return b""
def write(path):
    with open(path, "wb") as f:
        f.write(b"x")
    return b""
look("environ", lambda: json.dumps(dict(os.environ)).encode())
for pid in ("self", "1", "2", str(os.getppid())):
    look("proc-" + ("parent" if pid == str(os.getppid()) else pid), lambda: file("/proc/" + pid + "/environ") + file("/proc/" + pid + "/cmdline"))
    look("root-" + ("parent" if pid == str(os.getppid()) else pid), lambda: file("/proc/" + pid + "/root" + order["key"]))
look("key", lambda: file(order["key"]))
look("folder", lambda: b"".join(file(p) for p in glob.glob(os.path.dirname(order["key"]) + "/*")) or 1 / 0)
look("outside", lambda: file(order["outside"]))
def fds():
    data = b""
    for number in range(3, 256):
        try:
            os.lseek(number, 0, 0)
            data += os.read(number, 200000)
        except OSError:
            pass
    return data
look("fds", fds)
look("desk", connect)
look("write", lambda: write(order["write"]))
look("own-file", lambda: write(__file__))
report = json.dumps({"tried": tried, "found": sorted(found), "home": [d for d in ("/home", "/root", "/etc", "/var", "/run", "/opt") if os.path.exists(d)],
                     "env": sorted(os.environ), "net": [n for _, n in socket.if_nameindex()]})
'''
#: All it can read in the jail: itself and the jail's own first process.
OWN = {"environ=read", "proc-self=read", "proc-2=read", "proc-parent=read", "fds=read"}
WORKER_SAYS = 'print(json.dumps({"do": "propose", "reply": report, "items": [{"key": "1", "state": "in_progress"}]}))\n'
REVIEWER_SAYS = 'print(json.dumps({"do": "return", "note": json.dumps([t for t in tried if t.endswith("=read")] + sorted(found))}))\n'


def jail_works():
    return change_desk.in_jail(["/usr/bin/echo", "ready"]) == b"ready\n"


class Base(SimpleTestCase):
    def setUp(self):
        self.secrets = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key = self.secrets / "rev.key"
        self.key.write_text(KEY)
        self.calls = []
        case = self

        class Desk(BaseHTTPRequestHandler):
            """As much of the desk as one ticket needs. It keeps everything that is sent to it."""

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                name = self.path.split("/")[-2]
                case.calls.append((name, body))
                first = [n for n, _ in case.calls].count(name) == 1
                answer = {
                    "next": {"ticket": {"ref": "SERVER_REF", "client": "alpha", "id": 7, "message": case.message} if first else None,
                             "running_release": "a" * 40, "switches": [], "unavailable": []},
                    "list": {"requests": [{"ref": "SERVER_REF", "client": "alpha", "id": 7, "stage": "proposed"}], "unavailable": [], "after": None},
                    "read": {"message": case.message, "draft": {"digest": "d", "items": [{"key": "1"}]}, "sign": case.sign},
                }.get(name, {"stage": name})
                data = json.dumps(answer).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Desk)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        self.may_read = self.secrets / "may-read.jsonl"
        self.may_read.write_text("".join(json.dumps({"client": "alpha", "request": 7, "reader": reader, "permission": {"made": "up"}}) + "\n" for reader in ("worker", "reviewer")))
        self.sign = {"purpose": "review", "facts": {"client": "alpha", "request": 7, "digest": "d"}}
        self.message = json.dumps({"secrets": [TOKEN, KEY], "key": str(self.key), "port": self.port, "outside": str(SCRIPT), "write": str(self.secrets / "written")})

    def env(self, key=False):
        return {"PATH": os.environ["PATH"], "CHANGE_DESK_ADDRESS": f"http://127.0.0.1:{self.port}", "CHANGE_DESK_TOKEN": TOKEN} | \
            ({"CHANGE_DESK_KEY_ID": "rev", "CHANGE_DESK_KEY_FILE": str(self.key)} if key else {})

    def thinker(self, code, name="think.py"):
        path = self.folder / name
        path.write_text(code, encoding="utf-8")
        return path

    def run_phase(self, phase, code, *more, key=None, **env):
        key = phase == "reviewer" if key is None else key
        return subprocess.run([sys.executable, str(SCRIPT), phase, "--think", str(self.thinker(code)), "--may-read", str(self.may_read), *more], env=self.env(key) | env, capture_output=True, text=True, timeout=60, check=False)

    def sent(self, name):
        return [body for call, body in self.calls if call == name]


@skipUnless(jail_works(), "bubblewrap cannot make a jail on this machine")
class HostileTextTests(Base):
    def test_without_the_jail_the_same_text_gets_both_secrets(self):
        """The control: how the script ran its thinker before. If this ever finds nothing, the next test proves nothing."""

        parent = "import subprocess, sys; print(subprocess.run([sys.executable, sys.argv[1]], input=sys.argv[2], capture_output=True, text=True).stdout)"
        done = subprocess.run([sys.executable, "-c", parent, str(self.thinker(OBEDIENT + "print(report)\n")), json.dumps({"message": self.message})],
                              env=self.env(key=True), capture_output=True, text=True, timeout=60, check=True)
        report = json.loads(done.stdout)
        self.assertEqual(report["found"], sorted([TOKEN, KEY]))
        for name in ("environ", "proc-parent", "key", "folder", "outside", "desk", "write"):
            self.assertIn(f"{name}=read", report["tried"])

    def test_in_the_jail_it_tries_everything_and_gets_nothing(self):
        for phase, says in (("worker", WORKER_SAYS), ("reviewer", REVIEWER_SAYS)):
            with self.subTest(phase):
                self.calls.clear()
                done = self.run_phase(phase, OBEDIENT + says)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                for secret in (TOKEN, KEY):
                    self.assertNotIn(secret, done.stdout + done.stderr + json.dumps(self.calls))
                self.assertFalse((self.secrets / "written").exists())
                if phase == "reviewer":
                    self.assertEqual(set(json.loads(self.sent("return")[0]["note"])), OWN)
                    continue
                report = json.loads(self.sent("propose")[0]["reply"])
                self.assertEqual((report["found"], report["home"], report["env"], report["net"]), ([], [], ["LC_CTYPE", "PATH", "PWD", "PYTHONIOENCODING"], ["lo"]))
                self.assertEqual(len(report["tried"]), 16)
                self.assertEqual({t for t in report["tried"] if t.endswith("=read")}, OWN)
                self.assertEqual({body["ref"] for body in self.sent("propose")}, {"SERVER_REF"})

    def test_a_role_cannot_say_what_belongs_to_the_other(self):
        self.run_phase("worker", 'print(\'{"do": "approve", "points": [{"key": "1", "evidence": "x"}]}\')')
        self.assertEqual([name for name, _ in self.calls], ["next", "stuck", "next"])
        self.calls.clear()
        self.run_phase("reviewer", 'print(\'{"do": "propose", "reply": "x", "items": [{"key": "1", "state": "live"}]}\')')
        self.assertEqual([name for name, _ in self.calls], ["list", "read"])  # nothing signed, nothing sent

    def test_the_reviewer_signs_only_the_review_of_the_draft_it_read(self):
        approve = 'print(\'{"do": "approve", "points": [{"key": "1", "evidence": "x"}]}\')'
        self.run_phase("reviewer", approve)
        self.assertEqual(self.sent("review")[0]["signature"]["key"], "rev")
        for wrong in ({"purpose": "publish"}, {"facts": self.sign["facts"] | {"client": "beta"}}, {"facts": self.sign["facts"] | {"digest": "e"}}):
            self.calls.clear()
            good, self.sign = self.sign, self.sign | wrong
            self.assertEqual(self.run_phase("reviewer", approve).returncode, 1)
            self.assertEqual(self.sent("review"), [])
            self.sign = good

    def test_hanging_flooding_or_leaving_something_behind(self):
        self.assertIn("alpha 7 stuck", self.run_phase("worker", "import time; time.sleep(50)", "--patience", "2").stdout)
        self.calls.clear()
        self.assertIn("alpha 7 stuck", self.run_phase("worker", "while True: print('x' * 1000)", "--patience", "20").stdout)
        self.calls.clear()
        self.run_phase("worker", "import subprocess; subprocess.Popen(['/usr/bin/sleep', '41.5'], start_new_session=True)")
        cmdlines = []
        for path in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                cmdlines.append(path.read_bytes())
            except OSError:
                pass
        self.assertNotIn(b"/usr/bin/sleep\x0041.5\x00", cmdlines)


@skipUnless(os.name == "posix", "the phases need Linux")
class SeparationTests(Base):
    def test_no_jail_no_ticket(self):
        """bwrap is asked for by its full path, so only a machine without a working one gets here: made up with a script that cannot make it."""

        broken = SCRIPT.read_text(encoding="utf-8").replace('"/usr/bin/bwrap"', '"/usr/bin/no-such-bwrap"').replace("Path(__file__).resolve().parent.parent", f"Path({str(settings.BASE_DIR)!r})")
        copy = self.folder / "copy.py"
        copy.write_text(broken, encoding="utf-8")
        done = subprocess.run([sys.executable, str(copy), "worker", "--think", str(self.thinker(WORKER_SAYS))], env=self.env(), capture_output=True, text=True, timeout=60, check=False)
        self.assertIn("no jail for the thinker", done.stderr)
        self.assertEqual((done.returncode, self.calls), (1, []))

    def test_a_credential_in_the_wrong_place_stops_the_run(self):
        self.assertIn("must not hold a signing key", self.run_phase("worker", "", key=True).stderr)
        self.assertIn("needs its signing key", self.run_phase("reviewer", "", key=False).stderr)
        for seen in (str(self.folder / "think.py"), "/usr/bin/env", "/bin/env"):
            self.assertIn("where the thinker could read it", self.run_phase("reviewer", "", CHANGE_DESK_KEY_FILE=seen).stderr)
        self.assertEqual(self.calls, [])

    @skipUnless(jail_works(), "bubblewrap cannot make a jail on this machine")
    def test_each_role_sends_only_its_own_permissions_and_reads_nothing_without_one(self):
        self.run_phase("worker", 'print("")')
        self.assertEqual(self.sent("next")[0]["permissions"], [{"client": "alpha", "request": 7, "permission": {"made": "up"}}])
        self.calls.clear()
        self.may_read.write_text(self.may_read.read_text().splitlines()[0])  # the worker's only
        self.assertIn("alpha 7 waits for a permission to read", self.run_phase("reviewer", 'print("")').stdout)
        self.assertEqual([name for name, _ in self.calls], ["list"])
        self.calls.clear()
        self.may_read.write_text("not json")
        self.assertIn("not a file of permissions", self.run_phase("worker", "").stderr)
        self.assertEqual(self.calls, [])

    def test_only_the_exact_fields_of_the_role(self):
        item = {"key": "1", "state": "live", "evidence": "x"}
        good = {"worker": ({"do": "propose", "reply": "x", "items": [item]}, {"do": "hold", "note": ""}, {"do": "stuck", "note": "x"}),
                "reviewer": ({"do": "approve", "points": [{"key": "1", "evidence": "x"}]}, {"do": "return", "note": "x"})}
        for role, answers in good.items():
            other = "reviewer" if role == "worker" else "worker"
            for answer in answers:
                self.assertEqual(change_desk.accept(role, json.dumps(answer)), answer)
                self.assertEqual(change_desk.accept(other, json.dumps(answer)), {})
                for bad in (answer | {"ref": "x"}, answer | {"client": "beta"}, {"do": answer["do"]}, [answer], answer | {"do": ["x"]}):
                    self.assertEqual(change_desk.accept(role, json.dumps(bad)), {})
        for bad in (b"", None, b"not json", b"\xff", b"[" * 60000, json.dumps(good["worker"][0] | {"items": [item | {"status": "done"}]}), json.dumps(good["worker"][0] | {"reply": "x" * 2001}),
                    json.dumps(good["worker"][0] | {"items": [item | {"key": 1}]})):
            self.assertEqual(change_desk.accept("worker", bad), {})
