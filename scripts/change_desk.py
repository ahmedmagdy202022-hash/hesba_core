#!/usr/bin/env python3
"""HG-160: one phase of the round on «طلب تعديل», ready for any scheduler (on arrival, and every hour as the safety net).

    change_desk.py worker    --think <file.py> --may-read FILE     take tickets, write drafts
    change_desk.py reviewer  --think <file.py> --may-read FILE     check drafts, sign the good ones, send the others back
    change_desk.py publisher                       publish what the policy leaves to the review, and prove it was saved

No token reads a customer's words. For each request the approver lets one role read, for an hour at most, and --may-read is a file of
those lines, one for each request; a request with no line in it is not taken, not read and not answered:

    change_desk.py let-read --client C --request N --for worker|reviewer >> FILE

and, never from a scheduler, the approver's own decision on one answer, by the digest of the very text they agreed to:

    change_desk.py show    --client C --request N
    change_desk.py approve --client C --request N --digest D

and, for an answer the program gives by itself when a version goes live (change_requests/desk_auto.py: fixed words, no thinker):

    change_desk.py tested   --label T [--label T]              run these tests on this checkout, and sign that its commit passed them
    change_desk.py complete --client C --request N --tested FILE --point 1=FEATURE [--point 2=FEATURE] [--digest D]
                                                               without --digest: show the request and the fixed words; with it: approve

Each phase is its own run with its own credentials. All the state is in the clients' databases, so a phase may be repeated, overlap
with itself, stop half way or miss its turn: the next run goes on from there.

Environment (never on the command line, never printed):
    CHANGE_DESK_ADDRESS           https://<shared address>
    CHANGE_DESK_TOKEN             the worker's token, or the reviewer's for everything else
    CHANGE_DESK_KEY_ID / _FILE    reviewer: its Ed25519 private key (base64, 32 bytes). let-read, show, approve, complete: the approver's. tested: the tester's.
                                  The publisher has none: it signs nothing, and leaves whatever needs an approval waiting

This script is the trusted half: it alone holds the token and the key, talks to the desk and signs. ``--think`` is the other half, one
Python file that reads whatever a customer wrote, so nothing it says or does is trusted:
  * It always runs in a jail (``jail``): no network, an empty environment, its own processes, and no files but the system's programs and
    itself. Where the jail cannot be made, this script stops before it takes a ticket. There is no way to run without it.
  * It reads one JSON object on its input and writes one on its output, and only what its role may say is accepted, field by field:
        worker    a ticket -> {"do": "propose", "reply", "items"} or {"do": "hold" or "stuck", "note"}
        reviewer  a draft  -> {"do": "approve", "points": [{"key", "evidence"}]} or {"do": "return", "note"}
    Which client, request, ticket and digest it is about never comes from it.
  * It has ``--patience`` seconds; one that hangs or fails costs only its own ticket.
Having no network, it cannot be a model behind an API as it stands: that link is not built or proven yet (docs/CUSTOMER_SERVER.md).
Customers' text goes to it and to ``show``, nowhere else: everything else printed is client, number and stage.
"""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent / "change_requests"))
import desk_sign  # noqa: E402 - the same few lines the server checks with; no Django
import released  # noqa: E402 - the fixed words of this checkout; no Django

SIGNED_FOR = 3600  # seconds
READ_FOR = 3000  # an hour is the most the server takes, and two clocks never agree exactly
WAITS_FOR = 6 * 24 * 3600  # what is signed before a deploy has to last until it


class Refused(Exception):
    """The server said no (a short code), and nothing changed."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # the token goes to the configured address only


def call(name, **body):
    """One call. A lost answer or a server error is sent again: every call is safe to repeat."""

    address = os.environ["CHANGE_DESK_ADDRESS"].rstrip("/")
    if not address.startswith(("https://", "http://127.0.0.1:")):
        sys.exit("CHANGE_DESK_ADDRESS must start with https://")
    headers = {"Authorization": f"Bearer {os.environ['CHANGE_DESK_TOKEN']}", "Content-Type": "application/json"}
    if os.environ.get("CHANGE_DESK_HOST"):  # the local dry run, where the address is not the server's name
        headers["Host"] = os.environ["CHANGE_DESK_HOST"]
    for wait in (1, 3, None):
        try:
            request = urllib.request.Request(f"{address}/ops/requests/{name}/", json.dumps(body).encode(), headers)
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=120) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as error:
            code = error.code
            reason = json.load(error).get("error", "") if "json" in (error.headers.get("Content-Type") or "") else ""
            if code < 500 and reason != "busy":
                raise Refused(reason or f"http_{code}") from None
        except (OSError, ValueError):
            reason = "no_answer"
        if wait is None:
            raise Refused(reason or "no_answer")
        time.sleep(wait)


SYSTEM = "/usr"  # the only host folder the jail can see
MOST_OUTPUT = 64 * 1024


def jail(command, thinker=None):
    """bubblewrap: new user, process, network, IPC and mount namespaces, no capabilities, a read-only root and a small private /tmp."""

    line = ["/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--uid", "65534", "--gid", "65534", "--cap-drop", "ALL", "--die-with-parent", "--new-session", "--clearenv",
            "--setenv", "PATH", "/usr/bin", "--setenv", "PYTHONIOENCODING", "utf-8", "--ro-bind", SYSTEM, SYSTEM,
            *(part for name in ("bin", "lib", "lib64") for part in ("--symlink", f"usr/{name}", f"/{name}")),
            "--proc", "/proc", "--dev", "/dev", "--size", "16777216", "--tmpfs", "/tmp", "--chdir", "/tmp"]
    if thinker:
        line += ["--ro-bind", str(thinker), "/thinker.py"]
    return [*line, "--remount-ro", "/", "--", *command]


def _limits():
    import resource  # not on Windows, where there is no jail either

    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def in_jail(command, text="", patience=30, thinker=None):
    """What it wrote, or None if it failed. bwrap itself starts with an empty environment too: it is process 1 in there."""

    if os.name != "posix":
        return None
    with tempfile.TemporaryFile() as out:
        try:
            done = subprocess.run(jail(command, thinker), input=text.encode(), stdout=out, stderr=subprocess.DEVNULL, env={}, timeout=patience, preexec_fn=_limits, check=False)
        except (subprocess.TimeoutExpired, OSError):
            return None
        out.seek(0)
        said = out.read(MOST_OUTPUT + 1)
    return said if done.returncode == 0 and len(said) <= MOST_OUTPUT else None


def check_separation(options):
    """Before any ticket: the right credentials for this phase, none where the thinker could see them, and a jail that works."""

    key = os.environ.get("CHANGE_DESK_KEY_FILE")
    if options.phase in ("worker", "publisher") and key:
        sys.exit(f"the {options.phase} must not hold a signing key")
    if options.phase in ("reviewer", "let-read", "show", "approve", "complete", "tested") and not key:
        sys.exit(f"the {options.phase} needs its signing key")
    if options.phase not in ("worker", "reviewer"):
        return
    thinker = Path(options.think).resolve()
    if not thinker.is_file():
        sys.exit("--think must be one Python file")
    if key and (Path(key).resolve() == thinker or Path(key).resolve().is_relative_to(SYSTEM)):
        sys.exit("the signing key is where the thinker could read it")
    options.think = thinker
    if in_jail(["/usr/bin/echo", "ready"]) != b"ready\n":
        sys.exit("no jail for the thinker on this machine (bubblewrap): nothing was taken")


def _text(value, most):
    return isinstance(value, str) and len(value) <= most


def _rows(value, needed, allowed):
    return isinstance(value, list) and 1 <= len(value) <= 20 and all(
        isinstance(row, dict) and needed <= set(row) <= allowed and all(_text(v, 500) for v in row.values()) for row in value)


#: What each role may say: {role: {what: its fields and a check for each}}. Anything else is no answer.
MAY_SAY = {
    "worker": {"propose": {"reply": lambda v: _text(v, 2000), "items": lambda v: _rows(v, {"key", "state"}, {"key", "state", "evidence", "switch"})},
               "hold": {"note": lambda v: _text(v, 500)}, "stuck": {"note": lambda v: _text(v, 500)}},
    "reviewer": {"approve": {"points": lambda v: _rows(v, {"key", "evidence"}, {"key", "evidence"})}, "return": {"note": lambda v: _text(v, 500)}},
}


def accept(role, said):
    """The thinker's answer if it is exactly one its role may give, else {}."""

    try:
        answer = json.loads(said) if said else None
    except (ValueError, RecursionError):
        return {}
    fields = MAY_SAY[role].get(answer["do"]) if isinstance(answer, dict) and isinstance(answer.get("do"), str) else None
    if fields is None or set(answer) != {"do", *fields} or not all(check(answer[name]) for name, check in fields.items()):
        return {}
    return answer


def think(options, subject):
    python = os.path.realpath("/usr/bin/python3")
    return accept(options.phase, in_jail([python, "-I", "/thinker.py"], json.dumps(subject), options.patience, options.think))


def signature(purpose, facts, lasts=SIGNED_FOR):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    raw = base64.b64decode(Path(os.environ["CHANGE_DESK_KEY_FILE"]).read_text().strip(), validate=True)
    return desk_sign.sign(Ed25519PrivateKey.from_private_bytes(raw), purpose, os.environ["CHANGE_DESK_KEY_ID"], int(time.time()) + lasts, facts)


def permission(client, request, reader):
    """The approver's permission for one role to read one request's text. The server takes none that lasts more than an hour."""

    return {"client": client, "request": request, "reader": reader, "permission": signature("read", desk_sign.reading(client, request, reader), READ_FOR)}


def permissions(options):
    """{(client, request): permission} for this phase, from the approver's file. Whether each is good is the server's to say."""

    try:
        lines = [json.loads(line) for line in Path(options.may_read).read_text().splitlines() if line.strip()] if options.may_read else []
        return {(line["client"], line["request"]): line["permission"] for line in lines if line["reader"] == options.phase}
    except (OSError, ValueError, KeyError, TypeError):
        sys.exit("--may-read is not a file of permissions")


def let_read(options, log):
    print(json.dumps(permission(options.client, options.request, options.reader)))


class Log:
    def __init__(self):
        self.troubles = 0

    def __call__(self, where, what, trouble=False):
        self.troubles += trouble
        print(f"{where['client']} {where['id']} {what}", flush=True)

    def missing(self, slugs):
        for slug in slugs:
            self.troubles += 1
            print(f"{slug} - unavailable", flush=True)


def worker(options, log):
    run = uuid.uuid4().hex
    may_read = [{"client": client, "request": number, "permission": given} for (client, number), given in permissions(options).items()]
    for _ in range(options.most):
        answer = call("next", run=run, permissions=may_read)
        ticket = answer["ticket"]
        if ticket is None:
            log.missing(answer["unavailable"])
            return
        name = {"ref": ticket["ref"], "run": run}
        plan = think(options, {k: v for k, v in ticket.items() if k != "ref"} | {"running_release": answer["running_release"], "switches": answer["switches"]})
        try:
            if plan.get("do") == "propose":
                log(ticket, call("propose", **name, reply=plan.get("reply"), items=plan.get("items"), release=answer["running_release"])["stage"])
            elif plan.get("do") == "hold":
                log(ticket, call("hold", **name, note=plan.get("note", ""))["stage"])
            else:  # asked for help, or gave nothing usable: a person looks, and the client's next request goes on
                log(ticket, call("stuck", **name, note=plan.get("note") or "no_usable_answer")["stage"], trouble=True)
        except Refused as error:
            log(ticket, f"refused {error}", trouble=True)
            if str(error) != "request_changed":  # do not take the same ticket round and round in this run
                try:
                    call("stuck", **name, note=f"refused: {error}")
                except Refused:
                    return


def drafts(stage, log, **what):
    """Every draft at this stage (None: whatever is listed), page by page. The position is a number, so publishing on the way neither hides nor repeats one."""

    after = None
    while True:
        page = call("list", **what, **({"after": after} if after else {}))
        log.missing(page["unavailable"])
        yield from (r for r in page["requests"] if stage in (None, r["stage"]))
        if page["after"] in (None, after):
            return
        after = page["after"]


def reviewer(options, log):
    may_read = permissions(options)
    for line in drafts("proposed", log):
        if (line["client"], line["id"]) not in may_read:
            log(line, "waits for a permission to read")
            continue
        try:
            seen = call("read", ref=line["ref"], permission=may_read[line["client"], line["id"]])
            verdict = think(options, {k: v for k, v in seen.items() if k != "sign"})
            if verdict.get("do") == "approve":
                facts, digest = seen["sign"]["facts"], seen["draft"]["digest"]
                if (seen["sign"]["purpose"], facts["client"], facts["request"], facts["digest"]) != ("review", line["client"], line["id"], digest):
                    raise Refused("asked to sign something else")
                log(line, call("review", ref=line["ref"], digest=digest, points=verdict["points"], signature=signature("review", facts | {"points": verdict["points"]}))["stage"])
            elif verdict.get("do") == "return":
                log(line, call("return", ref=line["ref"], note=verdict.get("note"))["stage"])
            else:
                log(line, "no usable review", trouble=True)
        except Refused as error:
            log(line, f"refused {error}", trouble=True)


def publish(line, digest, log, **signed):
    done = call("publish", ref=line["ref"], digest=digest, **signed)
    proof = call("receipt", ref=line["ref"])["receipt"]  # asked again, on its own: read from the customer's database
    log(line, f"{done['stage']} {done['status']} saved={str(proof['saved']).lower()}", trouble=not (proof["saved"] or proof["superseded"]))


def publisher(options, log):
    for line in drafts("reviewed", log):
        try:
            seen = call("read", ref=line["ref"])
            if seen["approver_needed"]:
                log(line, "waits for an approval")
            else:
                publish(line, seen["draft"]["digest"], log)
        except Refused as error:
            log(line, f"refused {error}", trouble=True)


def one(options, log):
    line = next((r for r in drafts("reviewed", log) if (r["client"], r["id"]) == (options.client, options.request)), None)
    if line is None:
        raise Refused("nothing reviewed is waiting there")
    return line, call("read", ref=line["ref"], permission=permission(options.client, options.request, "reviewer")["permission"])


def show(options, log):
    _, seen = one(options, log)
    print(json.dumps({k: seen.get(k) for k in ("client", "id", "message", "persons_reply", "draft", "review")}, ensure_ascii=False, indent=2))


def approve(options, log):
    """Signs one answer: the one whose digest the approver names. A text that changed since they read it has another digest."""

    line, seen = one(options, log)
    if not options.digest or seen["draft"]["digest"] != options.digest:
        raise Refused("that is not the text waiting there now")
    publish(line, options.digest, log, signature=signature("publish", seen["sign"]["facts"]))


ROOT = Path(__file__).resolve().parent.parent


def commit():
    """The commit this checkout is, or a stop: a changed file would be tested, or read, under another version's name."""

    def git(*command):
        return subprocess.run(["git", "-C", str(ROOT), *command], capture_output=True, text=True, check=True).stdout.strip()

    if git("status", "--porcelain"):
        sys.exit("this checkout has changes of its own: use a clean one")
    return git("rev-parse", "HEAD")


def tested(options, log):
    release = commit()
    env = {k: v for k, v in os.environ.items() if not k.startswith("CHANGE_DESK_")}  # the tests never see the key
    for label in options.label:
        done = subprocess.run([sys.executable, "manage.py", "test", label, "--noinput"], cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        ran = re.search(r"^Ran (\d+) tests? in .*\n+OK$", done.stderr, re.M)  # exactly OK: a skipped test proves nothing
        if done.returncode or not ran or ran[1] == "0":
            raise Refused(f"{label} did not pass")
    if commit() != release:
        raise Refused("the checkout moved while it was tested")
    tests = sorted(set(options.label))
    print(json.dumps({"release": release, "tests": tests, "tested": signature("tested", {"release": release, "tests": tests}, WAITS_FOR)}))


def complete(options, log):
    """The approver sees the request and the very words, then names them by their digest."""

    proof = json.loads(Path(options.tested).read_text())
    points = dict(p.split("=", 1) for p in options.point)
    if proof["release"] != commit():
        raise Refused("this checkout is not the version that was tested")
    unknown = sorted(set(points.values()) - set(released.FEATURES))
    if unknown:
        raise Refused(f"not in this version: {', '.join(unknown)}")
    line = next((r for r in drafts(None, log, show="open") if (r["client"], r["id"]) == (options.client, options.request)), None)
    if line is None:
        raise Refused("no such open request")
    seen = call("complete", ref=line["ref"], permission=permission(options.client, options.request, "reviewer")["permission"])
    names = [points[k] for k in sorted(points)]
    text = released.text_id(names, seen["lang"])
    facts = {"client": options.client, "request": options.request, "state": seen["state"], "release": proof["release"], "text": text, "points": points}
    digest = desk_sign.digest(facts)
    if not options.digest:
        print(json.dumps({"message": seen["message"], "points_before": seen["points_before"], "points": points, "answer": released.reply(names, seen["lang"]),
                          "release": proof["release"], "digest": digest}, ensure_ascii=False, indent=2))
        return
    if digest != options.digest:
        raise Refused("that is not what is there now")
    done = call("complete", ref=line["ref"], **proof, state=seen["state"], text=text, points=points, signature=signature("complete", facts, WAITS_FOR))
    log(line, f"{done['stage']} saved={str(done['receipt']['saved']).lower()}")


def main():
    parser = argparse.ArgumentParser(description="One phase of the change request desk.")
    parser.add_argument("phase", choices=["worker", "reviewer", "publisher", "let-read", "show", "approve", "tested", "complete"])
    parser.add_argument("--think", help="the Python file that does the thinking (worker, reviewer)")
    parser.add_argument("--most", type=int, default=10, help="tickets in one worker run")
    parser.add_argument("--patience", type=int, default=900, help="seconds for one ticket")
    parser.add_argument("--may-read", help="the approver's permissions, one JSON line for each request (worker, reviewer)")
    parser.add_argument("--for", dest="reader", choices=["worker", "reviewer"], help="who may read (let-read)")
    parser.add_argument("--client")
    parser.add_argument("--request", type=int)
    parser.add_argument("--digest")
    parser.add_argument("--label", action="append", help="a test label (tested)")
    parser.add_argument("--tested", help="what the tested phase printed")
    parser.add_argument("--point", action="append", help="<point>=<feature> (complete)")
    options = parser.parse_args()
    if options.phase in ("worker", "reviewer") and not options.think:
        parser.error("--think is needed")
    if options.phase == "let-read" and not (options.client and options.request and options.reader):
        parser.error("--client, --request and --for are needed")
    if options.phase == "tested" and not options.label:
        parser.error("--label is needed")
    if options.phase == "complete" and not (options.client and options.request and options.tested and options.point and all("=" in p for p in options.point)):
        parser.error("--client, --request, --tested and --point are needed")
    check_separation(options)
    log = Log()
    try:
        {"worker": worker, "reviewer": reviewer, "publisher": publisher, "let-read": let_read, "show": show, "approve": approve, "tested": tested, "complete": complete}[options.phase](options, log)
    except Refused as error:
        print(f"stopped: {error}")
        return 1
    if options.phase in ("tested", "let-read"):
        return 0  # their output is JSON
    print(f"{options.phase}: finished, {log.troubles} to look at")
    return 1 if log.troubles else 0


if __name__ == "__main__":
    sys.exit(main())
