"""HG-160 on the demo: a visitor tries «طلب تعديل» from their own screen to the reply in the same request, with made-up data only.

``/demo/requests-lab/`` exists only on a showcase with private copies (DEMO-SANDBOX), and works only inside the visitor's own copy: every
row it reads or writes is in that one file, which no other visitor opens and which goes with the copy. A real install, a server with
clients (CLIENT_TENANCY) and a visitor without a copy get a 404. Nothing on the demo changes until a visitor starts it here for their
own session; there is no setting to turn on, no key to install and no service to call.

What is real: the customer's button, form, list and popup, and the program's own checks (``desk``, ``desk_auto``, ``desk_sign``), which are
handed the lab's keys instead of the server's. What is not: the tester and the approver. Their two keys are worked out here from the
server's SECRET_KEY and this copy's name, for the moment of one call, and are never stored, shown or written down. They count in this
copy only; no server that has clients knows them. So the lab proves the round and the refusals, not that a person tested or approved.
"""

import functools
import random
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.crypto import salted_hmac
from django.views.decorators.http import require_http_methods

from . import demo_sandbox

SESSION = "requests_lab"
FEATURE = "expense-lines"
TESTER, APPROVER = "demo-tester", "demo-approver"
LASTS = 600  # seconds one made-up signature is good for
RUN = "demo-lab-run"
TRIES = 12  # a copy is an SQLite file: of several presses at the same moment one writes, and the others start again


def available(request):
    """Only the visitor's own copy of a showcase database, never a server that has clients."""

    return demo_sandbox.enabled() and not getattr(settings, "CLIENT_TENANCY", False) and bool(getattr(request, "demo_sandbox", None))


def is_on(request):
    """Has this visitor started it, in this session?"""

    return available(request) and request.session.get(SESSION) is True


# -- the made-up company, its two keys and what they sign --------------------------------------------------------------------------


def _name(sandbox):
    """The company's name in every signed statement. The hyphens keep it out of the names a real client can have."""

    return "demo-lab-" + salted_hmac("hesba.demo-lab.name", sandbox, algorithm="sha256").hexdigest()[:24]


def _key(sandbox, role):
    return Ed25519PrivateKey.from_private_bytes(salted_hmac(f"hesba.demo-lab.{role}", sandbox, algorithm="sha256").digest())


def trust(sandbox):
    from change_requests import desk_auto

    keys = {name: (role, _key(sandbox, role).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
            for name, role in ((TESTER, "tester"), (APPROVER, "approver"))}
    return desk_auto.Trust(keys, "tiered", settings.RUNNING_RELEASE)


def _sign(sandbox, role, purpose, facts):
    from change_requests import desk_sign

    return desk_sign.sign(_key(sandbox, role), purpose, TESTER if role == "tester" else APPROVER, int(time.time()) + LASTS, facts)


def approval(sandbox, row, release, state=None, client=None):
    """What an approver would send for this one request: the catalogue's fixed example, never anything made of the visitor's words."""

    from change_requests import desk, released

    tests, text, points = released.FEATURES[FEATURE]["tests"], released.text_id([FEATURE], row.lang), {"1": FEATURE}
    facts = {"client": client or _name(sandbox), "request": row.pk, "state": state or desk.state_of(row), "release": release, "text": text, "points": points}
    return {"release": release, "state": facts["state"], "text": text, "points": points, "tests": tests,
            "tested": _sign(sandbox, "tester", "tested", {"release": release, "tests": tests}), "signature": _sign(sandbox, "approver", "complete", facts)}


# -- the buttons -------------------------------------------------------------------------------------------------------------------


class _Stopped(Exception):
    """The made-up failure in the middle of a publish."""


def _order(sandbox, row, body):
    from change_requests import desk_auto

    return desk_auto.order(_name(sandbox), row.pk, body, trust(sandbox))


def _study(sandbox, row):
    """Someone takes the request: «قيد المراجعة» on the customer's list, worked out from the open round."""

    from change_requests import desk

    return "studied" if desk.take(RUN, settings.RUNNING_RELEASE, [row.pk]) else "nothing_to_take"


def _no_test(sandbox, row):
    return _order(sandbox, row, approval(sandbox, row, settings.RUNNING_RELEASE) | {"tested": None}) and "accepted"


def _other_company(sandbox, row):
    """An approval and a permission to read that were signed for another company: right key, same request number."""

    from change_requests import desk, desk_sign

    other = _name(f"{sandbox}.other")
    for reader in ("worker", "reviewer"):
        given = _sign(sandbox, "approver", "read", desk_sign.reading(other, row.pk, reader))
        if desk_sign.check(trust(sandbox).keys, "read", given, desk_sign.reading(_name(sandbox), row.pk, reader), int(time.time())):
            return "accepted"
    body = approval(sandbox, row, settings.RUNNING_RELEASE, client=other)
    try:
        _order(sandbox, row, body)
    except desk.DeskError as error:
        if str(error) == "signature_refused":
            return "other_company_refused"
        raise
    return "accepted"


def _not_running(sandbox, row):
    """Approved for a version that is not this one: it waits, and the customer sees nothing."""

    _order(sandbox, row, approval(sandbox, row, salted_hmac("hesba.demo-lab.version", sandbox, algorithm="sha256").hexdigest()[:40]))
    return "waits"


def _stop_half_way(sandbox, row):
    """The answer is written, then the work stops before it is kept: all of it must go."""

    from change_requests.models import RequestStatus

    try:
        with transaction.atomic():
            _order(sandbox, row, approval(sandbox, row, settings.RUNNING_RELEASE))
            row.refresh_from_db()
            wrote = row.status == RequestStatus.DONE
            raise _Stopped
    except _Stopped:
        row.refresh_from_db()
        return "stopped" if wrote and row.status != RequestStatus.DONE else "accepted"


def _publish(sandbox, row):
    from change_requests.models import DeskStage

    return "published" if _order(sandbox, row, approval(sandbox, row, settings.RUNNING_RELEASE)).stage == DeskStage.PUBLISHED else "not_open_here"


def _again(sandbox, row):
    """The very same event a second time, as after a lost connection."""

    from change_requests import desk
    from change_requests.models import DeskStage

    done = desk._last(row, DeskStage.PUBLISHED)
    if done is None:
        return "not_published"
    before = _answers(row)
    same = _order(sandbox, row, approval(sandbox, row, done.release, state=done.seen_state)).pk == done.pk
    return "once" if same and _answers(row) == before == 1 else "accepted"


#: In the order the page shows them. True: only while the request is still open.
STEPS = {"study": (_study, True), "no_test": (_no_test, True), "other_company": (_other_company, True), "not_running": (_not_running, True),
         "stop": (_stop_half_way, True), "publish": (_publish, True), "again": (_again, False)}
BAD = ("accepted",)  # a refusal that did not refuse: said in red, never as a success


# -- the page ----------------------------------------------------------------------------------------------------------------------


WORDS = {
    "ar": {
        "title": "تجربة «طلب تعديل»", "intro": "تجربة كاملة على نسختك أنت بس: تبعت طلب من نفس زرار العميل، وتتابع حالته، والرد يرجع لك جوه نفس الطلب.",
        "notice": "تجربة ببيانات وهمية بس. ماتكتبش أسماء ولا أرقام حقيقية. مفيش حد بيقرا اللي بتكتبه هنا ولا هيرد عليه، ودور اللي بيختبر واللي بيوافق متمثّل.",
        "start": "ابدأ التجربة", "stop_lab": "اقفل التجربة", "no_version": "السيرفر ده مش معرّف رقم نسخته، فمفيش رد «اتنفّذ» هيطلع. ده مقصود: من غير نسخة معروفة مفيش إثبات.",
        "first": "الخطوة الأولى: من أي شاشة اضغط «طلب تعديل» تحت، واكتب مثلًا: «عايز أسجّل أكتر من مصروف مرة واحدة». وبعدها ارجع هنا.",
        "expenses": "افتح شاشة المصروفات", "mine": "طلباتي وردودها", "request": "الطلب", "seen": "العميل شايف", "reply": "الرد المحفوظ", "answers": "عدد مرات الرد",
        "log": "سجل الخطوات", "back": "ارجع للتجربة", "fixed": "الرد هنا نص ثابت عن المصروفات أيًا كان المكتوب في الطلب.",
        "steps": {"study": ("ابدأ المراجعة", "الحالة عند العميل تبقى «قيد المراجعة»."),
                  "no_test": ("انشر من غير إثبات اختبار", "لازم يترفض، والطلب يفضل زي ما هو."),
                  "other_company": ("استعمل إذن شركة تانية", "لازم يترفض، حتى لو رقم الطلب واحد."),
                  "not_running": ("وافق على نسخة لسه مانزلتش", "الموافقة تستنى، والعميل مايشوفش «اتنفّذ»."),
                  "stop": ("عطل في نص النشر", "كل حاجة ترجع زي ما كانت."),
                  "publish": ("انشر الرد", "الحالة تبقى «اتنفّذ» والرد يظهر للعميل."),
                  "again": ("ابعت نفس الأمر تاني", "مفيش رد تاني ولا تكرار.")},
        "said": {"on": "التجربة شغالة على نسختك. زرار «طلب تعديل» ظهر تحت.", "off": "التجربة اتقفلت. الطلبات اللي بعتّها لسه في نسختك.",
                 "studied": "اتسجّل إن الطلب تحت المراجعة. افتح «طلباتي وردودها» تلاقيه «قيد المراجعة».", "nothing_to_take": "فيه طلب تاني تحت المراجعة، أو الطلب ده مش محتاج مراجعة دلوقتي.",
                 "not_open_here": "الموافقة مستنية: لازم قسم المصروفات يكون شغال عندك وليك صلاحية تسجّل فيه. العميل لسه مش شايف رد.",
                 "waits": "الموافقة اتسجّلت ومستنية النسخة. العميل لسه مش شايف رد.", "published": "الرد اتنشر واتحفظ في نفس الطلب.",
                 "once": "نفس الأمر اتبعت تاني: نفس النتيجة، ورد واحد بس.", "not_published": "انشر الرد الأول.",
                 "stopped": "حصل العطل بعد كتابة الرد وقبل حفظه: الطلب رجع زي ما كان، والعميل ماشافش حاجة.",
                 "other_company_refused": "اترفض: الإذن والموافقة صادرين لشركة تانية. مفيش حاجة اتغيّرت.", "accepted": "مشكلة: الخطوة دي كان لازم تترفض واتقبلت. بلّغنا.",
                 "not_tested": "اترفض: مفيش إثبات إن النسخة دي اتختبرت. مفيش حاجة اتغيّرت.", "request_closed": "الطلب ده اترد عليه واتقفل.",
                 "refused": "اترفض، ومفيش حاجة اتغيّرت.", "busy": "فيه ضغطة تانية شغالة في نفس اللحظة. مفيش حاجة اتغيّرت من الضغطة دي، جرّب تاني."},
        "stages": {"claimed": "بدأت المراجعة", "ready": "موافقة مستنية نسختها", "published": "الرد اتنشر", "cancelled": "خطوة سابقة اتلغت", "answer": "الرد اتكتب في الطلب"},
    },
    "en": {
        "title": "Try «Request a change»", "intro": "The whole round in your own copy only: send a request from the customer's own button, follow it, and get the reply inside the same request.",
        "notice": "Made-up data only. Do not type real names or numbers. Nobody reads or answers what you write here, and whoever tests and approves is played by the program.",
        "start": "Start the trial", "stop_lab": "End the trial", "no_version": "This server does not know its own version, so no “done” will be given. That is on purpose: no known version, no proof.",
        "first": "First: on any screen press “Request a change” below and write, for example, “I want to record several expenses at once”. Then come back here.",
        "expenses": "Open the Expenses screen", "mine": "My requests and replies", "request": "Request", "seen": "The customer sees", "reply": "The saved reply", "answers": "Times answered",
        "log": "What was recorded", "back": "Back to the trial", "fixed": "The reply here is a fixed text about expenses, whatever the request says.",
        "steps": {"study": ("Start the review", "The customer sees “Under review”."),
                  "no_test": ("Publish with no test proof", "It must be refused and the request must not change."),
                  "other_company": ("Use another company's permission", "It must be refused, even with the same request number."),
                  "not_running": ("Approve a version not deployed yet", "The approval waits and the customer sees no “done”."),
                  "stop": ("Fail in the middle of publishing", "Everything goes back as it was."),
                  "publish": ("Publish the reply", "The request becomes “Done” and the customer sees the reply."),
                  "again": ("Send the same order again", "No second reply, nothing repeated.")},
        "said": {"on": "The trial is on in your copy. “Request a change” is now at the bottom.", "off": "The trial is off. The requests you sent are still in your copy.",
                 "studied": "The review is recorded. “My requests and replies” now says “Under review”.", "nothing_to_take": "Another request is under review, or this one needs no review now.",
                 "not_open_here": "The approval waits: the Expenses module must be on and you must be allowed to record in it. The customer still sees no reply.",
                 "waits": "The approval is recorded and waits for its version. The customer still sees no reply.", "published": "The reply is published and saved in the same request.",
                 "once": "The same order was sent again: the same result, and one reply only.", "not_published": "Publish the reply first.",
                 "stopped": "It failed after the reply was written and before it was kept: the request is as it was, and the customer saw nothing.",
                 "other_company_refused": "Refused: that permission and approval belong to another company. Nothing changed.", "accepted": "Problem: this step had to be refused and was accepted. Please tell us.",
                 "not_tested": "Refused: nothing proves this version was tested. Nothing changed.", "request_closed": "This request is answered and closed.",
                 "refused": "Refused, and nothing changed.", "busy": "Another press is running at this moment. This one changed nothing; try again."},
        "stages": {"claimed": "The review started", "ready": "An approval waits for its version", "published": "The reply was published", "cancelled": "An earlier step was cancelled", "answer": "The reply was written in the request"},
    },
}


def _answers(row):
    from audit.models import AuditLog

    return AuditLog.objects.filter(module="change_requests", object_type="ChangeRequest", object_id=str(row.pk)).count()


def _history(row, words):
    """What the program itself recorded about this request, oldest first: stages and times, no text."""

    from audit.models import AuditLog

    rounds = [str(pk) for pk in row.desk_work.values_list("pk", flat=True)]
    rows = AuditLog.objects.filter(module="change_desk", object_type="DeskWork", object_id__in=rounds) | \
        AuditLog.objects.filter(module="change_requests", object_type="ChangeRequest", object_id=str(row.pk))
    out = []
    for entry in rows.order_by("pk"):
        stage = "answer" if entry.module == "change_requests" else (entry.after_data or {}).get("stage", "")
        out.append({"at": entry.created_at, "what": words["stages"].get(stage, stage)})
    return out


def _requests(user):
    """The signed-in user's own requests, newest first, as their own list shows them."""

    from change_requests import services
    from change_requests.models import ChangeRequest

    waiting = {row.pk: row for row in services.waiting(user)}
    return [waiting.get(row.pk, row) for row in ChangeRequest.objects.filter(user=user).order_by("-pk")[:5]]


def lab_only(view):
    """404 anywhere but in a visitor's own copy, before anything else is looked at."""

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        if not available(request):
            raise Http404("Not here.")
        if not request.user.is_authenticated:
            return redirect("demo_landing")
        return view(request, *args, **kwargs)

    return wrapped


@login_not_required  # lab_only sends whoever is not signed in to choose a business first
@lab_only
@require_http_methods(["GET", "POST"])
def page(request):
    from change_requests import services
    from change_requests.models import RequestStatus

    lang = "en" if (request.POST if request.method == "POST" else request.GET).get("lang") == "en" else "ar"
    words = WORDS[lang]
    if request.method == "POST":
        _press(request, words)
        return redirect(f"{reverse('demo_requests_lab')}?lang={lang}")
    on = is_on(request)
    rows = [{"row": row, "open": row.status not in (RequestStatus.DONE, RequestStatus.REJECTED), "answers": _answers(row), "history": _history(row, words),
             "steps": [(name, *words["steps"][name]) for name, (_, while_open) in STEPS.items()
                       if while_open == (row.status not in (RequestStatus.DONE, RequestStatus.REJECTED))]} for row in _requests(request.user)] if on else []
    return render(request, "demo/requests_lab.html", {
        "lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": words, "page_title": words["title"], "section": "settings",
        "on": on, "rows": rows, "version_known": _version_known(), "can_send": services.can_send(request.user),
    })


def _version_known():
    from change_requests import desk

    return bool(desk.RELEASE.match(settings.RUNNING_RELEASE))


def _press(request, words):
    do = request.POST.get("do", "")
    if do in ("on", "off"):
        request.session[SESSION] = do == "on"
        messages.success(request, words["said"][do])
        return
    pk = request.POST.get("request", "")
    if do not in STEPS or not is_on(request):
        raise Http404("Not here.")
    for left in reversed(range(TRIES)):
        try:
            said = _step(request, do, pk)
            break
        except OperationalError as error:  # nothing of that press was kept: every write of a step is in one transaction
            if "locked" not in str(error):
                raise
            said = "busy"
            time.sleep(0.05 * random.random() if left else 0)
    (messages.error if said in BAD else messages.info)(request, words["said"].get(said, words["said"]["refused"]))


def _step(request, do, pk):
    from change_requests import desk
    from change_requests.models import ChangeRequest

    row = ChangeRequest.objects.filter(user=request.user, pk=int(pk)).first() if pk.isdecimal() and len(pk) < 10 else None  # only the user's own
    if row is None:
        raise Http404("Not here.")
    try:
        return STEPS[do][0](request.demo_sandbox, row)
    except desk.DeskError as error:
        return str(error)
