"""HG-160: a request answered «اتنفّذ» by the program itself, in fixed words, once everything about it is proven. No model, no free text.

An order names one client's request, every point in it with the feature that answers it (``released.FEATURES``), and the version. It
waits in the client's own database (``DeskStage.READY``, invisible to the customer) and is carried out when ALL of this is true, checked
again at that moment:

* the version this server is running is the one named, and it has those features with those very words;
* a ``tested`` signature by a tester's key says that version passed the tests each feature names;
* a ``complete`` signature by an approver's key covers this client, request, version, points and words, and the request exactly as it is;
* the policy is set, whatever the owner must switch on is on, whoever asked can open the feature's screen and use it, and nobody has
  touched or answered the request since.

Then the round is published the same way as every other: the row's lock, ``services.answer`` and its audit row, once. An order that can
no longer come true is cancelled and the customer sees nothing. Signatures last seven days at most, so no order waits for ever.
"""

import logging
import time
from dataclasses import dataclass, field

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from config.client_tenancy import _describe_failure, current_tenant

from permissions.services import user_has_permission
from settings_core.module_gate import closed_module

from . import desk, desk_sign, released, services
from .models import DESK_OPEN, DeskStage, DeskWork, RequestStatus

logger = logging.getLogger(__name__)

QUIET = 600  # seconds between two looks at one client from one server process
_looked = {}


@dataclass(frozen=True)
class Trust:
    """Whose signatures count, what may be published, and which version is running."""

    keys: dict = field(repr=False)
    policy: str
    release: str


def of_the_server():
    """What the server's settings say. The one exception is the demo's own trial (``demo_lab``), which hands in its made-up keys."""

    try:
        keys = desk_sign.read_keys(settings.CHANGE_DESK_KEYS)
    except (ValueError, KeyError, TypeError, AttributeError):
        logger.error("CHANGE_DESK_KEYS is not valid: every signature is refused.")
        keys = {}
    return Trust(keys, settings.CHANGE_DESK_POLICY, settings.RUNNING_RELEASE)


def _signed(trust, envelope, purpose, facts):
    return desk_sign.check(trust.keys, purpose, envelope, facts, int(time.time()))


def _facts(slug, work):
    return {"client": slug, "request": work.request_id, "state": work.seen_state, "release": work.release, "text": work.review["text"],
            "points": {i["key"]: i["evidence"] for i in work.items}}


def _never(slug, row, work, trust):
    """Why this order can never be carried out, or None."""

    if row.status in desk.CLOSED or desk.state_of(row) != work.seen_state:
        return "request_changed"
    if not _signed(trust, work.review["tested"], "tested", {"release": work.release, "tests": work.review["tests"]}):
        return "not_tested"
    if not _signed(trust, work.review["approved"], "complete", _facts(slug, work)):
        return "signature_refused"
    if work.release != trust.release:
        return None  # the rest is known only by the version it names
    features = [released.FEATURES.get(i["evidence"]) for i in work.items]
    if None in features:
        return "not_in_this_version"
    if released.text_id([i["evidence"] for i in work.items], row.lang) != work.review["text"]:
        return "other_words"
    if len(released.reply([i["evidence"] for i in work.items], row.lang)) > services.MAX_MESSAGE:
        return "too_long"
    if any(not f["tests"] or set(f["tests"]) - set(work.review["tests"]) for f in features):
        return "not_tested"
    return None


def _not_yet(row, work, trust):
    if trust.policy not in desk.POLICIES or work.release != trust.release:
        return True
    features = [released.FEATURES[i["evidence"]] for i in work.items]
    if any(f.get("screen") and closed_module(f["screen"]) or not all(user_has_permission(row.user, p) for p in f.get("permissions", ())) for f in features):
        return True  # «متاح عندك» would not be true for whoever asked
    switches = {i["switch"] for i in work.items} | {f.get("switch", "") for f in features}
    return any(name and not (name in desk.SWITCHES and desk.SWITCHES[name]()) for name in switches)


def _carry_out(slug, row, work, trust):
    """Under the row's lock. Returns the reason when the order is dead; otherwise it is published, or goes on waiting."""

    reason = _never(slug, row, work, trust)
    if reason or _not_yet(row, work, trust):
        return reason
    for other in row.desk_work.filter(stage__in=DESK_OPEN):  # a draft under way has nothing left to say
        other.stage, other.note = DeskStage.CANCELLED, "answered_by_a_release"
        desk._save(other)
    work.reply, work.status = released.reply([i["evidence"] for i in work.items], row.lang), RequestStatus.DONE
    services.answer(row.pk, status=work.status, reply=work.reply, source="release")
    row.refresh_from_db()
    work.stage, work.published_at, work.settled_state = DeskStage.PUBLISHED, timezone.now(), desk.state_of(row)
    desk._save(work)
    return None


@transaction.atomic
def order(slug, pk, body, trust=None):
    """Record an order, and carry it out at once if it already can be. The same one sent again gives the first one back."""

    trust = trust or of_the_server()
    points, tests = body.get("points"), body.get("tests")
    texts = [body.get("release"), body.get("text"), *(points.values() if isinstance(points, dict) else [None]), *(tests if isinstance(tests, list) else [None])]
    if not points or len(points) > desk.MAX_ITEMS or any(not k.strip() or len(k) > 80 for k in points) or not tests or len(tests) > 100 or not all(isinstance(t, str) and 0 < len(t) <= 200 for t in texts):
        raise desk.DeskError("bad_order")
    if not desk.RELEASE.match(body["release"]):
        raise desk.DeskError("bad_order")
    row = desk._locked(pk)
    before = {i["key"]: i for i in getattr(desk._last(row, DeskStage.PUBLISHED), "items", [])}
    work = DeskWork(request=row, stage=DeskStage.READY, seen_state=body.get("state") if isinstance(body.get("state"), str) else "", release=body["release"],
                    items=[{"key": k, "state": desk.LIVE, "evidence": f, "switch": before.get(k, {}).get("switch", "")} for k, f in sorted(points.items())],
                    review={"text": body["text"], "tests": tests, "tested": body.get("tested"), "approved": body.get("signature")})
    work.digest = desk.sha(["order", _facts(slug, work)])
    same = row.desk_work.filter(digest=work.digest, stage__in=(DeskStage.READY, DeskStage.PUBLISHED)).first()
    if same and same.stage == DeskStage.PUBLISHED:
        return same
    if row.status in desk.CLOSED:
        raise desk.DeskError("request_closed")
    if desk.in_human_hands(row):
        raise desk.DeskError("in_human_hands")
    if set(before) - set(points):
        raise desk.DeskError("point_dropped")
    # Refused, or waiting for something of the owner's that the program cannot see for itself: «done» is not ours to say.
    if any(i["state"] == desk.DECLINED or (i["state"] == desk.NEEDS_OWNER and not i.get("switch")) for i in before.values()):
        raise desk.DeskError("needs_its_own_answer")
    reason = _never(slug, row, work, trust)
    if reason:
        raise desk.DeskError(reason)
    if same:  # signed again: the newer signatures last longer
        same.review, work = work.review, same
    for older in row.desk_work.filter(stage=DeskStage.READY).exclude(pk=work.pk):  # another version or other points: the newest approval counts
        older.stage, older.note = DeskStage.CANCELLED, "newer_order"
        desk._save(older)
    desk._save(work)
    _carry_out(slug, row, work, trust)
    return work


def settle(slug):
    """Carry out, or cancel, whatever waits at the client whose database is open. One that is busy waits for the next look."""

    trust = of_the_server()
    for pk in list(DeskWork.objects.filter(stage=DeskStage.READY).order_by("pk").values_list("request_id", flat=True)):
        try:
            with transaction.atomic():
                row = desk._locked(pk)
                work = row.desk_work.filter(stage=DeskStage.READY).first()
                reason = work and _carry_out(slug, row, work, trust)
                if reason:
                    work.stage, work.note = DeskStage.CANCELLED, reason
                    desk._save(work)
        except desk.DeskError:
            continue


def on_a_page():
    """From a signed-in user's page, so a new version answers its requests by itself with no scheduler. It never stops a page."""

    slug = current_tenant()
    if not slug or not settings.CHANGE_DESK_KEYS or time.monotonic() - _looked.get(slug, -QUIET) < QUIET:
        return
    _looked[slug] = time.monotonic()
    try:
        settle(slug)
    except Exception as error:  # noqa: BLE001 - the page matters more; never the error's text
        logger.error("Ready requests could not be settled at client %r (%s)", slug, _describe_failure(error))
