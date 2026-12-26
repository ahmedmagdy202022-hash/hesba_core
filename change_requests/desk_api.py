"""HG-160: the desk's door, ``/ops/requests/`` on the shared address (``CLIENT_PORTAL_HOST``), for every client at once.

``ClientTenantMiddleware`` sends it here. The registry the server already holds is the only list of clients, so a client added to
it is served from its first request on, with no token, address or setting of its own.

* Two tokens for the server (``Authorization: Bearer``), neither of which opens a client's address, screens or database: the
  worker's takes tickets and writes drafts; the reviewer's sees which drafts wait. Neither decides anything: a review and an
  approval are signatures (``desk_sign``). A missing, short or shared token closes the desk; the other role's path is a plain 404.
* Neither token reads what a customer wrote, at any client. A text leaves only against a ``read`` signature by an approver's key, for
  one client, one request and one role, good for an hour at most, and every such reading leaves an audit row. No permission, or one for
  another client, request or role, one that ran out, or keys that cannot be read: no text.
* A request is named by a ``ref``: the client, the request's number and the ticket, signed with THAT client's own SECRET_KEY, for one
  role, for two days.
* Even then a text is shown only while its ticket is waiting for that role. Never the sender's name, the address or title of the screen (they can
  hold names and numbers), or a closed request.
* One client's database is open at a time, under the same lock and marker check as a normal request. A client whose database does
  not answer is named in ``unavailable``, never shown as empty, and does not stop the others.
* The log gets a client, a number and the kind of an error: never an error's text, which can quote the row.
"""

import contextlib
import hmac
import json
import logging
import os
import random
import time

from django.conf import settings
from django.core import signing
from django.http import HttpResponseNotFound, JsonResponse
from django.urls import Resolver404, resolve

from config import client_tenancy as tenancy

from . import desk, desk_auto, desk_sign
from .api import token_variable
from .models import ChangeRequest, DeskStage

logger = logging.getLogger(__name__)

PREFIX = "/ops/requests/"
WORKER, REVIEWER = "worker", "reviewer"
MIN_TOKEN = 40
REF_AGE = 2 * 24 * 3600
MOST_PERMISSIONS = 200
PER_CLIENT = 50  # rows of one client in one call
BUDGET = 20  # seconds spent going round the clients in one call; the rest come in the next one


def _tokens(tenants):
    """{role: token}, or {} when they are not safe to use."""

    tokens = {WORKER: settings.CHANGE_DESK_WORKER_TOKEN, REVIEWER: settings.CHANGE_DESK_REVIEWER_TOKEN}
    if not any(tokens.values()):
        return {}
    others = {settings.NIGHTLY_TOKEN, settings.SECRET_KEY, settings.CHANGE_DESK_WAKE_TOKEN, *(os.environ.get(token_variable(slug), "") for slug in tenants)}
    if len(set(tokens.values())) != 2 or any(len(t) < MIN_TOKEN or t in others for t in tokens.values()):
        logger.error("The change request desk is closed: its two tokens must be long, different and used for nothing else.")
        return {}
    return tokens


def _role(request, tenants):
    header = request.headers.get("Authorization") or ""
    given = header[7:].strip().encode() if header[:7].lower() == "bearer " else b""
    found = None
    for role, token in _tokens(tenants).items():
        if hmac.compare_digest(given, token.encode()):
            found = role
    return found


def _may_read(slug, pk, reader, permission):
    """Let ``reader`` have the text of this very request, and write that down; or refuse. Inside the client's database."""

    key = _signed_by({"signature": permission})("read", desk_sign.reading(slug, pk, reader)) if permission is not None else None
    if key is None:
        raise desk.DeskError("not_allowed_to_read")
    desk.note_reading(pk, key, reader)


def _signed_by(body, name="signature"):
    """What ``desk`` asks when a decision is needed: the id of the key that signed these facts, or None."""

    def ask(purpose, facts):
        try:
            keys = desk_sign.read_keys(settings.CHANGE_DESK_KEYS)
        except (ValueError, KeyError, TypeError, AttributeError):
            logger.error("CHANGE_DESK_KEYS is not valid: every signature is refused.")
            return None
        return desk_sign.check(keys, purpose, body.get(name), facts, int(time.time()))

    return ask


# -- naming a request ----------------------------------------------------------------------------------------------------------


def _signer(tenant, role):
    return signing.TimestampSigner(key=tenant.secret_key, fallback_keys=list(tenant.secret_key_fallbacks), salt=f"hesba.change-desk.{role}")


def make_ref(tenant, pk, ticket, role):
    return _signer(tenant, role).sign(f"{tenant.slug}.{pk}.{ticket or 0}")


def read_ref(tenants, body, role):
    ref = body.get("ref")
    tenant = tenants.get(ref.split(".", 1)[0]) if isinstance(ref, str) else None
    if tenant is None:
        raise desk.DeskError("unknown_ref")
    try:
        slug, pk, ticket = _signer(tenant, role).unsign(ref, max_age=REF_AGE).split(".")
    except signing.BadSignature:
        raise desk.DeskError("unknown_ref") from None
    if slug != tenant.slug:
        raise desk.DeskError("unknown_ref")
    return tenant, int(pk), int(ticket)


@contextlib.contextmanager
def _inside(tenant):
    with tenancy._SWAP_LOCK, tenancy.as_tenant(tenant) as connection:
        tenancy.ClientTenantMiddleware._verify(connection, tenant)
        yield


def _round_the_clients(tenants, work):
    """Run ``work(tenant)`` in every client, one that fails never stopping the others. Returns (unavailable, not reached in time)."""

    unavailable, stop_at = [], time.monotonic() + BUDGET
    for number, tenant in enumerate(tenants):
        if time.monotonic() > stop_at:
            return unavailable, [t.slug for t in tenants[number:]]
        try:
            with _inside(tenant):
                work(tenant)
        except Exception as error:  # noqa: BLE001 - reported by name; never the error's text
            logger.error("The change request desk could not reach client %r (%s)", tenant.slug, tenancy._describe_failure(error))
            unavailable.append(tenant.slug)
    return unavailable, []


# -- the calls -----------------------------------------------------------------------------------------------------------------


def _area(path):
    """Which screen it came from, by its name in the program: no address, number or search words."""

    try:
        return resolve(path.split("?")[0].split("#")[0]).view_name
    except Resolver404:
        return ""


def _run(body):
    run = body.get("run")
    if not isinstance(run, str) or not 8 <= len(run) <= 64:
        raise desk.DeskError("bad_run")
    return run


def _permissions(tenants, body):
    """{client: {request: permission}}: what the worker may be handed now. One that is not good for this very request is left out."""

    given, good = body.get("permissions", []), {}
    if not isinstance(given, list) or len(given) > MOST_PERMISSIONS:
        raise desk.DeskError("bad_permissions")
    for one in given:
        if not isinstance(one, dict) or not isinstance(one.get("client"), str) or type(one.get("request")) is not int:
            raise desk.DeskError("bad_permissions")
        slug, pk, permission = one["client"], one["request"], one.get("permission")
        if slug in tenants and _signed_by({"signature": permission})("read", desk_sign.reading(slug, pk, WORKER)):
            good.setdefault(slug, {})[pk] = permission
    return good


def _next(tenants, body):
    run, release, waiting, mine = _run(body), settings.RUNNING_RELEASE, [], []
    allowed = _permissions(tenants, body)

    def look(tenant):
        desk_auto.settle(tenant.slug)  # what this version has already answered needs no ticket
        only = list(allowed.get(tenant.slug, ()))
        with contextlib.suppress(desk.DeskError):  # busy at this moment: its turn comes in the next call
            if desk.held_by(run, only):
                mine.append(tenant)
            elif desk.has_ticket(release, only):
                waiting.append((desk.last_served(), tenant.slug, tenant))

    order = sorted(tenants.values(), key=lambda t: t.slug)
    start = random.randrange(len(order) or 1)  # when there are too many to go round in one call, each still gets its turn
    unavailable, unreached = _round_the_clients(order[start:] + order[:start], look)
    ticket = None
    for tenant in mine + [t for _, _, t in sorted(waiting, key=lambda w: w[:2])]:
        try:
            ticket = _ticket(tenant, run, release, allowed[tenant.slug])
        except Exception as error:  # noqa: BLE001 - this client only, whatever broke since it was looked at; never the error's text
            logger.error("The change request desk could not take a ticket at client %r (%s)", tenant.slug, tenancy._describe_failure(error))
            unavailable.append(tenant.slug)
        if ticket:
            break
    return {"ticket": ticket, "running_release": release, "switches": sorted(desk.SWITCHES), "unavailable": unavailable, "unreached": unreached}


def _ticket(tenant, run, release, allowed):
    """What the worker sees of one request here, or None: another run was faster."""

    with _inside(tenant):
        work = None
        with contextlib.suppress(desk.DeskError):
            work = desk.take(run, release, list(allowed))
        if work is None:
            return None
        row = ChangeRequest.objects.get(pk=work.request_id)
        _may_read(tenant.slug, row.pk, WORKER, allowed.get(row.pk))
        before = desk._last(row, DeskStage.PUBLISHED)
        return {
            "ref": make_ref(tenant, row.pk, work.pk, WORKER), "client": tenant.slug, "id": row.pk, "status": row.status, "lang": row.lang,
            "message": row.message, "area": _area(row.path), "replaces_a_persons_reply": work.replaces_human, "note": work.note,
            "points_before": [{k: i.get(k, "") for k in ("key", "state", "switch")} for i in before.items] if before else [],
            "your_draft": {"reply": work.reply, "items": work.items} if work.digest else None,
        }


def _done(tenant, pk, work, **more):
    return {"client": tenant.slug, "id": pk, "stage": str(work.stage), **more}


def _propose(tenants, body):
    tenant, pk, ticket = read_ref(tenants, body, WORKER)
    with _inside(tenant):
        work = desk.propose(tenant.slug, pk, ticket, _run(body), body.get("reply"), body.get("items"), body.get("release"), settings.RUNNING_RELEASE)
    return _done(tenant, pk, work, status_when_published=str(work.status))


def _put_down(stuck):
    def call(tenants, body):
        tenant, pk, ticket = read_ref(tenants, body, WORKER)
        with _inside(tenant):
            work = desk.put_down(pk, ticket, _run(body), body.get("note"), settings.RUNNING_RELEASE, stuck)
        return _done(tenant, pk, work)

    return call


def _list(tenants, body):
    show, after = body.get("show", desk.DRAFTS), body.get("after")
    if show not in (desk.DRAFTS, desk.ATTENTION, desk.OPEN) or not (after is None or isinstance(after, dict) and all(type(v) is int for v in after.values())):
        raise desk.DeskError("bad_list")
    rows, more = [], {}

    def look(tenant):
        found, go_on = desk.overview(show, (after or {}).get(tenant.slug, 0), PER_CLIENT)
        for row, stage, work in found:
            rows.append({"ref": make_ref(tenant, row.pk, work.pk if work else 0, REVIEWER), "client": tenant.slug, "id": row.pk, "status": row.status,
                         "stage": stage, "created_at": row.created_at.isoformat()})
        if go_on:
            more[tenant.slug] = go_on

    unavailable, unreached = _round_the_clients([tenants[slug] for slug in sorted(tenants) if after is None or slug in after], look)
    more |= {slug: (after or {}).get(slug, 0) for slug in unreached}
    return {"requests": rows, "running_release": settings.RUNNING_RELEASE, "policy": settings.CHANGE_DESK_POLICY, "unavailable": unavailable, "after": more or None}


def _read(tenants, body):
    """Where a waiting draft or question stands and exactly what to sign: numbers and digests. With a ``permission`` to read this very
    request, also the texts, only while they wait for a decision. A person's reply, only beside the draft that would replace it; before
    that, ``to_replace`` gives what an approver signs to allow such a draft, and no text."""

    tenant, pk, ticket = read_ref(tenants, body, REVIEWER)
    with _inside(tenant):
        row = ChangeRequest.objects.exclude(status__in=desk.CLOSED).filter(pk=pk).first()
        if row is None:
            raise desk.DeskError("nothing_to_decide")
        out = {"client": tenant.slug, "id": pk, "status": row.status, "running_release": settings.RUNNING_RELEASE}
        if not ticket:
            state = desk.state_of(row)
            if body.get("to_replace") is not True or not desk.in_human_hands(row, state) or desk._last(row, *desk.DESK_OPEN):
                raise desk.DeskError("nothing_to_decide")
            return {**out, "sign": {"purpose": "replace", "facts": {"client": tenant.slug, "request": pk, "state": state}}}
        work = desk._round(row, ticket)
        if work.stage not in (DeskStage.PROPOSED, DeskStage.REVIEWED, DeskStage.STUCK):
            raise desk.DeskError("nothing_to_decide")
        text = body.get("permission") is not None
        if text:
            _may_read(tenant.slug, pk, REVIEWER, body["permission"])
            out |= {"message": row.message, "note": work.note} | ({"persons_reply": row.reply} if work.replaces_human else {})
        out |= {"stage": str(work.stage), "replaces_a_persons_reply": work.replaces_human}
        if work.stage != DeskStage.STUCK:
            out["draft"] = {"status": work.status, "release": work.release, "digest": work.digest} | ({"reply": work.reply, "items": work.items} if text else {})
            facts = desk.facts_of(tenant.slug, work)
            if work.stage == DeskStage.REVIEWED:
                out |= {"review": work.review} if text else {}
                facts["review"] = desk.review_digest(work)
                out["approver_needed"] = settings.CHANGE_DESK_POLICY not in desk.POLICIES or desk.needs_approver(work, settings.CHANGE_DESK_POLICY)
            out["sign"] = {"purpose": "publish" if work.stage == DeskStage.REVIEWED else "review", "facts": facts}
    return out


def _return(tenants, body):
    tenant, pk, ticket = read_ref(tenants, body, REVIEWER)
    with _inside(tenant):
        work = desk.send_back(pk, ticket, body.get("note"))
    return _done(tenant, pk, work)


def _review(tenants, body):
    tenant, pk, ticket = read_ref(tenants, body, REVIEWER)
    with _inside(tenant):
        work = desk.record_review(tenant.slug, pk, ticket, body.get("digest"), body.get("points"), _signed_by(body))
    return _done(tenant, pk, work, reviewed_by=work.review["key"])


def _reopen(tenants, body):
    tenant, pk, _ = read_ref(tenants, body, REVIEWER)
    with _inside(tenant):
        work = desk.reopen(tenant.slug, pk, body.get("note"), _signed_by(body), body.get("state"))
    return _done(tenant, pk, work)


def _publish(tenants, body):
    tenant, pk, ticket = read_ref(tenants, body, REVIEWER)
    with _inside(tenant):
        work, already = desk.publish(tenant.slug, pk, ticket, body.get("digest"), settings.RUNNING_RELEASE, settings.CHANGE_DESK_POLICY, _signed_by(body))
        proof = desk.receipt(ChangeRequest.objects.get(pk=pk), work)  # read back after the commit
    return _done(tenant, pk, work, status=str(work.status), already=already, receipt=proof)


def _receipt(tenants, body):
    """Proof for a published ticket, whatever happened to the request since: no text."""

    tenant, pk, ticket = read_ref(tenants, body, REVIEWER)
    with _inside(tenant):
        row = ChangeRequest.objects.filter(pk=pk).first()
        if row is None:
            raise desk.DeskError("unknown_request")
        work = desk._round(row, ticket)
        return _done(tenant, pk, work, status=row.status, receipt=desk.receipt(row, work))


def _complete(tenants, body):
    """Without a signature, and with a ``permission`` to read it: the request as it stands, for whoever decides which features answer it.
    With a signature: ``desk_auto.order``."""

    tenant, pk, _ = read_ref(tenants, body, REVIEWER)
    with _inside(tenant):
        if body.get("signature") is None:
            row = ChangeRequest.objects.exclude(status__in=desk.CLOSED).filter(pk=pk).first()
            if row is None or desk.in_human_hands(row):
                raise desk.DeskError("nothing_to_decide")
            _may_read(tenant.slug, pk, REVIEWER, body.get("permission"))
            before = desk._last(row, DeskStage.PUBLISHED)
            return {"client": tenant.slug, "id": pk, "lang": row.lang, "message": row.message, "state": desk.state_of(row), "points_before": [i["key"] for i in before.items] if before else []}
        work = desk_auto.order(tenant.slug, pk, body)
        proof = desk.receipt(ChangeRequest.objects.get(pk=pk), work)
    return _done(tenant, pk, work, ref=make_ref(tenant, pk, work.pk, REVIEWER), receipt=proof)


CALLS = {(WORKER, "next"): _next, (WORKER, "propose"): _propose, (WORKER, "hold"): _put_down(False), (WORKER, "stuck"): _put_down(True),
         (REVIEWER, "list"): _list, (REVIEWER, "read"): _read, (REVIEWER, "return"): _return, (REVIEWER, "review"): _review,
         (REVIEWER, "reopen"): _reopen, (REVIEWER, "publish"): _publish, (REVIEWER, "receipt"): _receipt,
         (REVIEWER, "complete"): _complete}


def _json(data, status=200):
    response = JsonResponse(data, status=status)
    response["Cache-Control"] = "no-store"
    return response


def respond(request, tenants):
    """The whole desk: ``POST /ops/requests/<call>/`` with a JSON object (texts and refs stay out of the access log)."""

    role = _role(request, tenants)
    call = CALLS.get((role, request.path[len(PREFIX):].rstrip("/"))) if role else None
    if call is None:
        return HttpResponseNotFound("Not found", content_type="text/plain")
    if request.method != "POST":
        return _json({"error": "POST only"}, 405)
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return _json({"error": "JSON object expected"}, 400)
    try:
        return _json(call(tenants, body))
    except desk.DeskError as error:
        return _json({"error": str(error)}, 404 if str(error) == "unknown_ref" else 409)
    except Exception as error:  # noqa: BLE001 - never the error's text, the connection settings or a customer's words
        logger.error("The change request desk failed in %r (%s)", request.path, tenancy._describe_failure(error))
        return _json({"error": "client_unavailable"}, 503)
