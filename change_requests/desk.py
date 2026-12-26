"""HG-160: the team's desk — the same round for every client's «طلب تعديل»: study, draft, independent review, publish, follow up.

Every function works on the ``default`` database, which ``desk_api`` has already pointed at one client's own. ``slug`` is passed only
to go into the digest and the signed statements.

* One request UNDER STUDY per client at a time (a database constraint, so it holds across server processes). Drafts waiting for a
  review do not count: a slow review never stops the study of the next request. A run holds its ticket for ``LEASE``.
* A draft changes nothing the customer sees. Its status is worked out from the least finished of its points.
* A point that claims to be live names the version this server is running, at the draft and again at the publish.
* A review and an approval are signatures over the exact ticket and digest (``desk_sign``). Which answers need an approver is the
  server's ``CHANGE_DESK_POLICY``; while it is empty nothing is published.
* A person always wins. Whatever anyone else does to the request, even the same words and status again, ends the open round and
  leaves the request to them; only a separate signed permission, for that very reply, opens a round that may replace it.
* Publishing the same digest again returns the first result: no second reply, audit row or popup.
* An open request comes back with every new version, or once the owner has switched on what it waited for.
"""

import contextlib
import hashlib
import json
import re
from datetime import datetime, timedelta
from datetime import timezone as tz

from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Max
from django.utils import timezone

from audit.models import AuditEventType, AuditLog

from . import services
from .models import DESK_OPEN, ChangeRequest, DeskStage, DeskWork, RequestStatus

RELEASE = re.compile(r"^[0-9a-f]{40}$")
CLOSED = (RequestStatus.DONE, RequestStatus.REJECTED)
MAX_ITEMS = 20
LEASE = timedelta(minutes=45)
MAX_ATTEMPTS = 3
NEVER = datetime(2000, 1, 1, tzinfo=tz.utc)

LIVE, NEEDS_OWNER, IN_PROGRESS, DECLINED = "live", "needs_owner", "in_progress", "declined"
STATES = (LIVE, NEEDS_OWNER, IN_PROGRESS, DECLINED)

#: Statuses a reviewer's signature alone may publish. Refusing any point, or replacing a person's reply, always needs an approver.
POLICIES = {
    "signed": (),
    "tiered": (RequestStatus.REVIEW,),
    "reviewed": (RequestStatus.REVIEW, RequestStatus.APPROVED, RequestStatus.DONE),
}


def _asset_purchases():
    from fixed_assets.from_purchase import approver

    return bool(approver())


#: What an owner can switch on without a new version: a yes or no, read in the client's own database.
SWITCHES = {"asset_purchases": _asset_purchases}


class DeskError(Exception):
    """A refusal, as a short code. Nothing the customer sees has changed."""


def sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def state_of(row):
    """Changes whenever anyone answers the request, even with the same words and status: ``services.answer`` writes an audit row every
    time, and those numbers only grow. ``updated_at`` catches a write that went round it. The customer's reading changes neither."""

    mark = AuditLog.objects.filter(object_type="ChangeRequest", object_id=str(row.pk), module="change_requests").aggregate(m=Max("pk"))["m"]
    return sha([row.message, row.status, row.reply, mark, row.updated_at.isoformat()])


def note_reading(pk, key, reader):
    """Who was let read a request's text: a key, a role and a number. Its ``module`` is its own, so ``state_of`` never counts it."""

    AuditLog.objects.create(event_type=AuditEventType.UPDATE, module="change_desk", action="desk_read", object_type="ChangeRequest", object_id=str(pk),
                            after_data={"allowed_by": key, "reader": reader})


def digest_of(slug, work):
    """Ties the draft to the client, the request, this ticket, what the request looked like, and every word of the draft."""

    return sha([slug, work.request_id, work.pk, work.seen_state, work.replaces_human, work.status, work.reply, work.items, work.release])


def facts_of(slug, work, **more):
    """What a reviewer or an approver signs."""

    return {"client": slug, "request": work.request_id, "ticket": work.pk, "digest": work.digest, **more}


def review_digest(work):
    return sha(work.review)


def status_for(items):
    states = {item["state"] for item in items}
    if IN_PROGRESS in states:
        return RequestStatus.REVIEW
    if NEEDS_OWNER in states:
        return RequestStatus.APPROVED
    return RequestStatus.DONE if LIVE in states else RequestStatus.REJECTED


def _save(work):
    """Every step of a round leaves an audit row: numbers and stages, no text. Its ``module`` is its own, so ``state_of`` never counts it."""

    before = DeskWork.objects.filter(pk=work.pk).values_list("stage", flat=True).first() if work.pk else None
    work.save()
    if before != work.stage:
        AuditLog.objects.create(event_type=AuditEventType.UPDATE, module="change_desk", action=f"desk_{work.stage}", object_type="DeskWork", object_id=str(work.pk),
                                before_data={"stage": str(before or "")}, after_data={"stage": str(work.stage), "request": work.request_id, "release": work.release, "digest": work.digest})


def _last(row, *stages):
    return DeskWork.objects.filter(request=row, stage__in=stages).order_by("-pk").first()


def in_human_hands(row, state=None):
    """Somebody other than the desk gave the answer that is there now (or touched the desk's answer since)."""

    if not row.reply and not row.replied_at:
        return False
    ours = _last(row, DeskStage.PUBLISHED)
    return ours is None or ours.settled_state != (state or state_of(row))


@contextlib.contextmanager
def _no_waiting():
    """Someone else holds the row: refuse at once ("busy", try again). Waiting here would hold up every client on this server."""

    try:
        yield
    except OperationalError as error:
        if getattr(error.__cause__, "sqlstate", "") == "55P03":  # lock_not_available
            raise DeskError("busy") from None
        raise


def _locked(pk):
    try:
        with _no_waiting():
            return ChangeRequest.objects.select_for_update(nowait=True).get(pk=pk)
    except ChangeRequest.DoesNotExist:
        raise DeskError("unknown_request") from None


def _round(row, ticket, *stages):
    work = DeskWork.objects.filter(request=row, pk=ticket).first()
    if work is None or (stages and work.stage not in stages):
        raise DeskError("wrong_stage" if work else "unknown_ticket")
    return work


def _overtaken(row, work):
    """Ends the round when anyone else has touched the request since it began. True if it did."""

    if row.status not in CLOSED and state_of(row) == work.seen_state:
        return False
    work.stage, work.note = DeskStage.CANCELLED, "answered_or_closed_by_a_person"
    _save(work)
    return True


def _among(rounds, only):
    """``only``: the numbers of the requests this caller may read (none of them: an empty list). The door always gives it."""

    return rounds if only is None else rounds.filter(request__in=only)


# -- the worker ----------------------------------------------------------------------------------------------------------------


def last_served():
    """When this client last had a ticket taken: the client waiting longest goes first."""

    return DeskWork.objects.aggregate(m=Max("claimed_at"))["m"] or NEVER


def held_by(run, only=None):
    """The ticket this run already holds, so asking again (a lost answer) gives the same one."""

    return _among(DeskWork.objects.filter(stage=DeskStage.CLAIMED, run=run), only).first()


def _is_due(row, release):
    state = state_of(row)
    if in_human_hands(row, state):
        return False
    last = _last(row, DeskStage.PUBLISHED, DeskStage.HELD)
    if last is None or last.release != release or last.settled_state != state:
        return True
    # What the last answer waited for may be on by now. A round held after that has already looked at it.
    return last.stage == DeskStage.PUBLISHED and any(i["state"] == NEEDS_OWNER and i.get("switch") in SWITCHES and SWITCHES[i["switch"]]() for i in last.items)


def _waiting(release, only=None):
    """The next request to open a round for. New requests and follow-ups take turns, each oldest first, so neither starves the other."""

    free = ChangeRequest.objects.exclude(status__in=CLOSED).exclude(desk_work__stage__in=(*DESK_OPEN, DeskStage.READY))
    if only is not None:
        free = free.filter(pk__in=only)
    fresh = free.filter(desk_work__isnull=True).order_by("created_at", "pk")
    again = free.filter(desk_work__isnull=False).annotate(since=Max("desk_work__updated_at")).order_by("since", "pk")
    latest = DeskWork.objects.exclude(claimed_at=None).order_by("-claimed_at", "-pk").first()
    last_was_fresh = latest and not DeskWork.objects.filter(request=latest.request_id, pk__lt=latest.pk).exists()
    for rows in ((again, fresh) if last_was_fresh else (fresh, again)):
        for row in rows.iterator():
            if _is_due(row, release):
                return row.pk
    return None


def _take(work, run):
    now = timezone.now()
    work.stage, work.run, work.claimed_at, work.lease_until = DeskStage.CLAIMED, run, now, now + LEASE
    work.attempts += 1
    _save(work)
    return work


@transaction.atomic
def _expire():
    """A run that disappeared: its ticket goes back in the queue, or to a person after ``MAX_ATTEMPTS``. True while a run holds one."""

    with _no_waiting():
        work = DeskWork.objects.select_for_update(nowait=True).filter(stage=DeskStage.CLAIMED).first()
    if work is None:
        return False
    if work.lease_until and work.lease_until > timezone.now():
        return True
    work.stage = DeskStage.STUCK if work.attempts >= MAX_ATTEMPTS else DeskStage.RETURNED
    work.note = work.note or "the_run_stopped"
    _save(work)
    return False


def has_ticket(release, only=None):
    """Would ``take`` find something now? Reads only, except that it ends a claim whose run is gone."""

    return not _expire() and (_among(DeskWork.objects.filter(stage=DeskStage.RETURNED), only).exists() or _waiting(release, only) is not None)


def take(run, release, only=None):
    """A ticket for this run, or None: nothing is due, or another run is already studying one here."""

    mine = held_by(run, only)
    if mine:
        return mine
    if _expire():
        return None
    try:
        while True:
            with transaction.atomic():
                back = _among(DeskWork.objects.filter(stage=DeskStage.RETURNED), only).order_by("updated_at", "pk").first()
                pk = back.request_id if back else _waiting(release, only)
                if pk is None:
                    return None
                row = _locked(pk)
                if back:
                    back.refresh_from_db()
                    if back.stage == DeskStage.RETURNED and not _overtaken(row, back):
                        return _take(back, run)
                elif row.status not in CLOSED and not row.desk_work.filter(stage__in=DESK_OPEN).exists():
                    return _take(DeskWork(request=row, seen_state=state_of(row), release=release), run)
    except IntegrityError:  # chreq_one_under_study: another server process took one at this very moment
        return held_by(run, only)


def _clean_items(row, items):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise DeskError("bad_items")
    clean = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {"key", "state", "evidence", "switch"} or not all(isinstance(v, str) for v in item.values()):
            raise DeskError("bad_items")
        key, state, evidence, switch = (item.get(name, "").strip() for name in ("key", "state", "evidence", "switch"))
        if not key or len(key) > 80 or len(evidence) > 500 or state not in STATES or key in [c["key"] for c in clean] or (switch and switch not in SWITCHES):
            raise DeskError("bad_items")
        if state != IN_PROGRESS and not evidence:
            raise DeskError("evidence_missing")
        if state == LIVE and switch and not SWITCHES[switch]():
            raise DeskError("switched_off")
        clean.append({"key": key, "state": state, "evidence": evidence, "switch": switch})
    before = _last(row, DeskStage.PUBLISHED)
    if before and {item["key"] for item in before.items} - {item["key"] for item in clean}:
        raise DeskError("point_dropped")  # a point answered as unfinished cannot just disappear from the next answer
    return clean


def _claims_live(items):
    return any(item["state"] in (LIVE, NEEDS_OWNER) for item in items)


def _mine(pk, ticket, run):
    """The run's own ticket, still untouched by anyone else. The refusal is raised by the caller, after the round's end is saved."""

    row = _locked(pk)
    work = _round(row, ticket, DeskStage.CLAIMED)
    if work.run != run:
        raise DeskError("taken_by_another_run")
    return row, work, _overtaken(row, work)


def propose(slug, pk, ticket, run, reply, items, claimed_release, release):
    """Write the draft. The customer sees nothing."""

    if not isinstance(reply, str) or not reply.strip() or len(reply.strip()) > services.MAX_MESSAGE:
        raise DeskError("bad_reply")
    reply = reply.strip()
    with transaction.atomic():
        row = _locked(pk)
        work = _round(row, ticket)
        if work.stage == DeskStage.PROPOSED and work.run == run:
            sent = DeskWork(pk=work.pk, request=row, seen_state=work.seen_state, replaces_human=work.replaces_human, reply=reply, release=release)
            sent.items = _clean_items(row, items)
            sent.status = status_for(sent.items)
            if digest_of(slug, sent) == work.digest:
                return work  # the same draft sent again (its first answer was lost)
        row, work, overtaken = _mine(pk, ticket, run)
        if not overtaken:
            work.items = _clean_items(row, items)
            if _claims_live(work.items) and not (RELEASE.match(release) and claimed_release == release):
                raise DeskError("not_the_running_release")
            work.status, work.reply, work.release = status_for(work.items), reply, release
            if work.reply == row.reply and work.status == row.status:
                raise DeskError("nothing_new")
            work.stage, work.note, work.attempts, work.review, work.approved_by = DeskStage.PROPOSED, "", 0, {}, ""
            work.digest = digest_of(slug, work)
            _save(work)
    if overtaken:
        raise DeskError("request_changed")
    return work


def put_down(pk, ticket, run, note, release, stuck):
    """Finish without a draft. ``stuck``: a person must look. Otherwise nothing is new in this version: only for a request the desk has
    already answered, so a new one cannot be parked without a word."""

    with transaction.atomic():
        row, work, overtaken = _mine(pk, ticket, run)
        if not overtaken:
            if stuck and not str(note or "").strip():
                raise DeskError("note_missing")
            if not stuck and (not row.reply or work.replaces_human):
                raise DeskError("needs_a_first_reply")
            work.stage = DeskStage.STUCK if stuck else DeskStage.HELD
            work.release, work.settled_state, work.note = release, state_of(row), str(note or "")[:500]
            _save(work)
    if overtaken:
        raise DeskError("request_changed")
    return work


# -- the reviewer --------------------------------------------------------------------------------------------------------------


def send_back(pk, ticket, note):
    """A draft that is not good enough, or a stuck request someone has cleared up: back to the worker with the reason."""

    if not str(note or "").strip():
        raise DeskError("note_missing")
    with transaction.atomic():
        row = _locked(pk)
        work = _round(row, ticket, DeskStage.PROPOSED, DeskStage.REVIEWED, DeskStage.STUCK, DeskStage.RETURNED)
        overtaken = _overtaken(row, work)
        if not overtaken and work.stage != DeskStage.RETURNED:
            work.stage, work.note, work.attempts, work.review = DeskStage.RETURNED, str(note).strip()[:500], 0, {}
            _save(work)
    if overtaken:
        raise DeskError("request_changed")
    return work


def record_review(slug, pk, ticket, digest, points, signed_by):
    """An independent look at every point, with the reviewer's own evidence. ``signed_by(purpose, facts)`` returns the key's id or None."""

    if not isinstance(points, list) or not all(isinstance(p, dict) and set(p) == {"key", "evidence"} and all(isinstance(v, str) for v in p.values()) for p in points):
        raise DeskError("bad_review")
    with transaction.atomic():
        row = _locked(pk)
        work = _round(row, ticket, DeskStage.PROPOSED, DeskStage.REVIEWED)
        if not digest or work.digest != digest or digest_of(slug, work) != digest:
            raise DeskError("wrong_digest")
        said = {item["key"]: item["evidence"] for item in work.items}
        if [p["key"] for p in points] != list(said) or any(not p["evidence"].strip() or len(p["evidence"]) > 500 for p in points):
            raise DeskError("every_point_needs_a_check")
        if any(p["evidence"].strip() == said[p["key"]] for p in points):
            raise DeskError("evidence_copied_from_the_worker")
        key = signed_by("review", facts_of(slug, work, points=points))
        if key is None:
            raise DeskError("signature_refused")
        overtaken = _overtaken(row, work)
        if not overtaken:
            work.stage, work.review = DeskStage.REVIEWED, {"key": key, "points": points}
            _save(work)
    if overtaken:
        raise DeskError("request_changed")
    return work


def needs_approver(work, policy):
    """Refusing any point is the approver's to decide, also where the others give the whole answer a softer status."""

    return work.replaces_human or work.status not in POLICIES[policy] or any(item["state"] == DECLINED for item in work.items)


def receipt(row, work):
    """Read back from the customer's database. ``saved``: the request still says exactly what this round wrote. ``superseded``: the round
    was written, and someone has touched the request since."""

    written = work.stage == DeskStage.PUBLISHED
    saved = written and state_of(row) == work.settled_state
    return {"saved": saved, "superseded": written and not saved, "seen": saved and bool(row.reply_seen_at or row.reply_read_at)}


def publish(slug, pk, ticket, digest, release, policy, signed_by):
    """Write the reviewed draft into the customer's request, once. Returns (work, True when it had already been published)."""

    refusal = None
    with transaction.atomic():
        row = _locked(pk)
        work = _round(row, ticket)
        if not digest or work.digest != digest:
            raise DeskError("wrong_digest")
        if work.stage == DeskStage.PUBLISHED:
            return work, True
        if work.stage != DeskStage.REVIEWED or not work.review or digest_of(slug, work) != digest:
            raise DeskError("not_reviewed")
        if policy not in POLICIES:
            raise DeskError("publishing_is_closed")
        if _overtaken(row, work):
            refusal = "request_changed"
        elif _claims_live(work.items) and not (RELEASE.match(release) and work.release == release):
            refusal = "not_the_running_release"
        elif any(item["state"] == LIVE and item.get("switch") and not SWITCHES[item["switch"]]() for item in work.items):
            refusal = "switched_off"  # the owner turned it off since the draft
        if refusal and work.stage != DeskStage.CANCELLED:
            work.stage, work.note, work.review = DeskStage.RETURNED, refusal, {}
            _save(work)
        elif not refusal:
            if needs_approver(work, policy):
                work.approved_by = signed_by("publish", facts_of(slug, work, review=review_digest(work))) or ""
                if not work.approved_by:
                    raise DeskError("approval_needed")
            services.answer(pk, status=work.status, reply=work.reply, source="desk")
            row.refresh_from_db()
            work.stage, work.published_at, work.settled_state = DeskStage.PUBLISHED, timezone.now(), state_of(row)
            _save(work)
    if refusal:
        raise DeskError(refusal)
    return work, False


@transaction.atomic
def reopen(slug, pk, note, signed_by, replace_state=None):
    """Queue a request that is not due by itself. With ``replace_state`` it is one in a person's hands: that needs the separate signed
    permission, for the reply that is there now and no later one, and its draft will still need its own review and approval."""

    row = _locked(pk)
    if row.status in CLOSED:
        raise DeskError("request_closed")
    if row.desk_work.filter(stage__in=DESK_OPEN).exists():
        raise DeskError("already_open")
    state = state_of(row)
    human = in_human_hands(row, state)
    if human:
        if replace_state != state:
            raise DeskError("in_human_hands")
        if signed_by("replace", {"client": slug, "request": pk, "state": state}) is None:
            raise DeskError("signature_refused")
    elif not str(note or "").strip():
        raise DeskError("note_missing")
    work = DeskWork(request=row, stage=DeskStage.RETURNED, seen_state=state, replaces_human=human, note=str(note or "replace")[:500])
    _save(work)
    return work


DRAFTS, ATTENTION, OPEN = "drafts", "attention", "open"


def overview(show, after, limit):
    """Open requests after number ``after``, in number order: (row, where it stands, its round). The second value is the number to go on
    from, or None at the end. A number never moves, so publishing in between neither hides nor repeats one."""

    rows = ChangeRequest.objects.exclude(status__in=CLOSED).filter(pk__gt=after).order_by("pk")
    if show == DRAFTS:
        rows = rows.filter(desk_work__stage__in=(DeskStage.PROPOSED, DeskStage.REVIEWED))
    out = []
    for row in rows.iterator():
        work = _last(row, *DESK_OPEN)
        stage = work.stage if work else "human" if in_human_hands(row) else "answered" if row.replied_at else "waiting"
        if show == ATTENTION and stage not in (DeskStage.STUCK, "human"):
            continue
        if len(out) == limit:
            return out, out[-1][0].pk
        out.append((row, str(stage), work))
    return out, None
