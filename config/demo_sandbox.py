"""DEMO-SANDBOX: a private copy of the demo for every visitor.

On a showcase install (DEMO_MODE and DEMO_SANDBOXES, SQLite only) the start
script builds one demo database, the template. Each visitor who signs in or
starts over gets their own copy of it, named by a signed cookie, and every
request of theirs runs against that copy: what one tester chooses, types or
wipes never reaches anyone else. Visitors without a copy only read the
template, opened read-only, so nothing can change it.

Copies idle for DEMO_SANDBOX_TTL_DAYS are deleted, and at most
DEMO_SANDBOX_MAX are kept (the least recently used go first). One address may
start at most NEW_PER_HOUR copies an hour, so a script hammering the login
form cannot push real testers' copies out. A client's real install never sets
DEMO_SANDBOXES, and then this middleware does nothing.

DEMO-TRIAL: a visitor's trial lasts DEMO_TRIAL_DAYS from their first copy
(0 = no limit). The start is signed twice: in a cookie of its own (which still
shows «التجربة خلصت» once no copy is left) and inside the copy's own cookie
("<id>.<start>"), and it is carried across every copy swap (changing the
activity, starting over), so those stay inside the one trial. A copy is kept
only while both starts agree, so clearing or swapping the trial cookie can start
a new trial only by losing the data. When the trial is over the copy is removed
and every page shows «التجربة خلصت» with the contact number
(DEMO_CONTACT_WHATSAPP).

Starting over (DEMO-FAST) swaps the visitor onto a copy of a second template,
the demo already emptied back to choosing the activity (``prepare_demo_fresh``
builds it once). Copying a file takes a moment; emptying a database on the
showcase's small server took minutes and timed out.
"""

import os
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from django.conf import settings
from django.db import connections
from django.http import HttpResponse
from django.template.loader import render_to_string

COOKIE = "hesba_sandbox"
SALT = "hesba.demo-sandbox"
_ID = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
_SAFE = {"GET", "HEAD", "OPTIONS"}
# A note can be sent without a copy of one's own; it is stored elsewhere.
_NO_COPY_NEEDED = ("/demo/feedback/",)
NEW_PER_HOUR = 20
RESTART_PATH = "/demo/restart/"
# DEMO-FIRST-RUN: the view itself swaps the visitor onto a copy of the chosen ready shop (request.demo_switch),
# after CSRF and validation, so a forged or malformed POST never costs a copy.
START_PATH = "/demo/start/"


# DEMO-TRIAL
TRIAL_COOKIE = "hesba_trial"
TRIAL_SALT = "hesba.demo-trial"
TRIAL_COOKIE_AGE = 400 * 86400
# Still open once a trial is over: notes and the visits board, the health check, files.
_TRIAL_OPEN = ("/demo/feedback/", "/healthz/", "/static/", "/sw.js", "/favicon.ico", "/robots.txt")


class TooManyFreshStarts(Exception):
    """This address started more copies this hour than NEW_PER_HOUR allows."""


def enabled():
    return bool(
        getattr(settings, "DEMO_MODE", False)
        and getattr(settings, "DEMO_SANDBOXES", False)
        and settings.DATABASES["default"]["ENGINE"].endswith("sqlite3")
    )


class Sandboxes:
    """Where the copies live and how they are made, kept and pruned."""

    def __init__(self, template, root=None, ttl_days=10, keep=200):
        self.template = Path(template)
        self.root = Path(root) if root else self.template.parent / "hesba_sandboxes"
        self.ttl = max(ttl_days, 1) * 86400
        self.keep = max(keep, 1)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, sandbox_id):
        return self.root / f"{sandbox_id}.sqlite3"

    def exists(self, sandbox_id):
        return bool(sandbox_id) and _ID.match(sandbox_id) is not None and self.path(sandbox_id).is_file()

    def template_read_only(self):
        return f"file:{self.template}?mode=ro"

    @property
    def fresh(self):
        return fresh_template(self.template)

    def has_fresh(self):
        return self.fresh.is_file()

    def create(self, fresh=False, source=None):
        """A new copy of the template (or of the emptied one, to start over; or of ``source``, a ready shop)."""

        self.prune()
        sandbox_id = secrets.token_urlsafe(24)
        copy_database(source or (self.fresh if fresh else self.template), self.path(sandbox_id))
        return sandbox_id

    def remove(self, sandbox_id):
        if self.exists(sandbox_id):
            self.path(sandbox_id).unlink(missing_ok=True)
            Path(f"{self.path(sandbox_id)}-journal").unlink(missing_ok=True)

    def prune(self, now=None):
        now = now or time.time()
        copies = []
        for entry in self.root.iterdir():
            # Another visitor's copy can appear (a half copy renamed) or go (pruned) while we look:
            # a file that is gone is simply not counted.
            try:
                mtime = entry.stat().st_mtime
            except FileNotFoundError:
                continue
            if entry.suffix == ".partial" and now - mtime > 3600:
                entry.unlink(missing_ok=True)
            elif entry.suffix == ".sqlite3":
                copies.append((mtime, entry))
        copies.sort()
        stale = [entry for mtime, entry in copies if now - mtime > self.ttl]
        fresh = [entry for mtime, entry in copies if now - mtime <= self.ttl]
        # Room for the copy about to be made.
        stale += fresh[: max(len(fresh) - (self.keep - 1), 0)]
        for entry in stale:
            entry.unlink(missing_ok=True)
            Path(f"{entry}-journal").unlink(missing_ok=True)
        return len(stale)


def fresh_template(template):
    """Where the emptied demo lives, next to the template."""

    template = Path(template)
    return template.with_name(f"{template.stem}.fresh{template.suffix}")


def copy_database(source, target):
    """Copy a SQLite database consistently (backup API), appearing all at once."""

    target = Path(target)
    partial = target.with_suffix(".partial")
    reader = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        writer = sqlite3.connect(partial)
        try:
            reader.backup(writer)
        finally:
            writer.close()
    finally:
        reader.close()
    os.replace(partial, target)


class _NewCopyLimit:
    """At most ``limit`` new copies an hour per address (per process: a soft guard)."""

    def __init__(self, limit=NEW_PER_HOUR, window=3600):
        self.limit, self.window = limit, window
        self.seen = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, address, now=None):
        now = now or time.time()
        with self.lock:
            stamps = self.seen[address]
            while stamps and now - stamps[0] > self.window:
                stamps.popleft()
            if len(stamps) >= self.limit:
                return False
            stamps.append(now)
            if len(self.seen) > 5000:  # forget idle addresses
                for key in [key for key, value in self.seen.items() if not value]:
                    del self.seen[key]
            return True


def client_address(request):
    """The visitor's address.

    Render serves through Cloudflare, which names the visitor in CF-Connecting-IP (and sets it
    itself, whatever the browser sent). Render's own proxy only appends to X-Forwarded-For, so
    its last hop can be the proxy, the same for every visitor; there the limit on new copies
    would be shared by everyone at once. Without Cloudflare's header the last hop is kept."""

    cloudflare = request.META.get("HTTP_CF_CONNECTING_IP", "").strip()
    if cloudflare:
        return cloudflare
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.META.get("REMOTE_ADDR", "")


DEFAULT_TRIAL_DAYS = 7


def trial_days():
    """DEMO-TRIAL: how long one visitor's trial lasts, in days (0: no limit; a negative typo keeps the default)."""

    try:
        days = int(getattr(settings, "DEMO_TRIAL_DAYS", 0) or 0)
    except (TypeError, ValueError):
        return DEFAULT_TRIAL_DAYS
    return DEFAULT_TRIAL_DAYS if days < 0 else days


def split_copy_cookie(value):
    """The copy's cookie is "<id>" or, with a trial, "<id>.<start>": (id, start or None)."""

    if not value:
        return None, None
    sandbox_id, _, start = str(value).partition(".")
    return sandbox_id, (int(start) if start.isdigit() else None)


def trial_start(request):
    """When this browser's trial began (seconds since the epoch), or None."""

    value = request.get_signed_cookie(TRIAL_COOKIE, default=None, salt=TRIAL_SALT, max_age=TRIAL_COOKIE_AGE)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def trial_over(start, now, days):
    return bool(days and start is not None and now - start >= days * 86400)


def _days_words(days):
    ar = {1: "يوم واحد", 2: "يومين"}.get(days) or (f"{days} أيام" if days <= 10 else f"{days} يوم")
    en = "one-day" if days == 1 else f"{days}-day"
    return ar, en


def trial_ended_response(request, days):
    lang = "en" if (request.GET.get("lang") or "").lower() == "en" else "ar"
    days_ar, days_en = _days_words(days)
    whatsapp = "".join(ch for ch in str(getattr(settings, "DEMO_CONTACT_WHATSAPP", "") or "") if ch.isdigit())
    if whatsapp.startswith("00"):
        whatsapp = whatsapp[2:]  # 0020... is the same number as 20...
    wa_text = "Hi, I tried Hesba and would like to continue." if lang == "en" else "أهلًا، جرّبت حِسبة وعايز أكمّل."
    page = render_to_string("demo/trial_ended.html", {"lang": lang, "days_ar": days_ar, "days_en": days_en,
                                                      "whatsapp": whatsapp, "wa_text": wa_text})
    response = HttpResponse(page)
    response["Cache-Control"] = "no-store"
    response.delete_cookie(COOKIE, samesite="Lax")
    return response


TOO_MANY = (
    "<!doctype html><meta charset=utf-8><title>Hesba</title>"
    "<p dir=rtl>عدد المحاولات كبير خلال الساعة دي. جرّب تاني بعد شوية، أو كمّل في تجربتك الحالية.</p>"
    "<p dir=ltr>Too many fresh starts from here this hour. Please wait a little, or carry on in your current demo.</p>"
)


def _use(name):
    """Point this thread's default connection at ``name`` (its own copy of the settings)."""

    connection = connections["default"]
    if connection.settings_dict["NAME"] != name:
        connection.close()
        connection.settings_dict = {**connection.settings_dict, "NAME": name}


class DemoSandboxMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.sandboxes = None
        self.new_copies = _NewCopyLimit()
        if enabled():
            self.sandboxes = Sandboxes(
                settings.DATABASES["default"]["NAME"],
                getattr(settings, "DEMO_SANDBOX_DIR", "") or None,
                getattr(settings, "DEMO_SANDBOX_TTL_DAYS", 10),
                getattr(settings, "DEMO_SANDBOX_MAX", 200),
            )

    def __call__(self, request):
        if self.sandboxes is None:
            return self.get_response(request)
        sandbox_id, copy_start = split_copy_cookie(request.get_signed_cookie(COOKIE, default=None, salt=SALT))
        if not self.sandboxes.exists(sandbox_id):
            sandbox_id = None
        created = None
        # DEMO-TRIAL: one trial per visitor, DEMO_TRIAL_DAYS from their first copy.
        days, now = trial_days(), int(time.time())
        start = trial_start(request) if days else None
        if days and sandbox_id is not None and (start is None or copy_start != start):
            # A copy whose own trial start is missing or differs from the trial cookie (cleared, or taken from
            # another window): the copy goes with it, so a new trial never keeps old data.
            _use(self.sandboxes.template_read_only())
            self.sandboxes.remove(sandbox_id)
            sandbox_id = None
        request.demo_trial_start = start
        if trial_over(start, now, days):
            if sandbox_id is not None:
                _use(self.sandboxes.template_read_only())
                self.sandboxes.remove(sandbox_id)
            _use(self.sandboxes.template_read_only())
            if not request.path.startswith(_TRIAL_OPEN):
                return trial_ended_response(request, days)
            # Notes and the health check stay open, read-only: no copy is made for them after a trial.
            request.demo_sandbox = None
            return self.get_response(request)
        if request.method == "POST" and request.path == START_PATH:
            # DEMO-FIRST-RUN: the start view decides which ready shop to copy; until then the visitor reads the template.
            request.demo_switch = lambda source: self._switch(request, source)
        elif request.method == "POST" and request.path == RESTART_PATH and self.sandboxes.has_fresh():
            # Starting over: a copy of the emptied demo replaces theirs.
            if sandbox_id is None and not self.new_copies.allow(client_address(request)):
                _use(self.sandboxes.template_read_only())
                return HttpResponse(TOO_MANY, status=429)
            if sandbox_id is not None:
                _use(self.sandboxes.template_read_only())
                self.sandboxes.remove(sandbox_id)
            sandbox_id = created = self.sandboxes.create(fresh=True)
            request.demo_fresh_copy = True
        elif sandbox_id is None and request.method not in _SAFE and not request.path.startswith(_NO_COPY_NEEDED):
            # Signing in or starting over: this visitor needs their own copy.
            if not self.new_copies.allow(client_address(request)):
                _use(self.sandboxes.template_read_only())
                return HttpResponse(TOO_MANY, status=429)
            sandbox_id = created = self.sandboxes.create()
        request.demo_sandbox = sandbox_id
        if sandbox_id:
            os.utime(self.sandboxes.path(sandbox_id))
            _use(str(self.sandboxes.path(sandbox_id)))
        else:
            _use(self.sandboxes.template_read_only())
        response = self.get_response(request)
        created = created or getattr(request, "demo_created", None)
        if created:
            # The trial starts with the first copy; later copies (another activity, starting over) keep this start.
            trial = (start or now) if days else None
            response.set_signed_cookie(
                COOKIE, f"{created}.{trial}" if trial else created, salt=SALT, max_age=self.sandboxes.ttl,
                httponly=True, samesite="Lax", secure=not settings.DEBUG,
            )
            if trial and start is None:
                response.set_signed_cookie(
                    TRIAL_COOKIE, str(trial), salt=TRIAL_SALT, max_age=TRIAL_COOKIE_AGE,
                    httponly=True, samesite="Lax", secure=not settings.DEBUG,
                )
        return response

    def _switch(self, request, source):
        """Swap this visitor onto a fresh copy of ``source`` (a ready shop, or the emptied demo), replacing their copy."""

        sandbox_id = request.demo_sandbox
        if sandbox_id is None and not self.new_copies.allow(client_address(request)):
            raise TooManyFreshStarts()
        if sandbox_id is not None:
            _use(self.sandboxes.template_read_only())
            self.sandboxes.remove(sandbox_id)
        sandbox_id = self.sandboxes.create(source=source)
        request.demo_sandbox = request.demo_created = sandbox_id
        _use(str(self.sandboxes.path(sandbox_id)))
        return sandbox_id
