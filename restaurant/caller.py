"""R-CALLER-001 (HG-143): «مين بيتصل؟». The shop's Android phone reports each incoming call to Hesba; the screens pop a card and the cashier CHOOSES.

Rules, stated once:

* the phone side is a free automation app (MacroDroid) that POSTs the caller's number to the branch's secret address. Hesba keeps only the SHA-256
  hash of the token (``CallerLine.token_hash``); the address is shown once, when it is made or changed. A wrong, changed or switched-off token is
  the same 404;
* a received call is an ``IncomingCall`` in the line's own entity. The number is made Latin and compact (the call centre's ``clean_phone``), and
  the customer is resolved ONCE, through the call centre's own lookup (``callcentre.find_caller``: the walk-in is never a caller). Nothing is
  sent back about the customer;
* the same number again within 60 seconds is one call (decided in the database under a lock on the line); a line takes 30 requests a minute;
* NOTHING routes by itself: «دليفري» / «تيك أواي» / «حجز» / «استفسار» / «تجاهل» are the cashier's choice, and the first to choose keeps the call:
  a second cashier gets a 409 naming the first. A call nobody chose stays ``new`` and the list shows it as missed after 15 minutes;
* nothing here touches an order, an invoice, stock, a cashbox or a ledger: it reads the call centre's customer lookup and last paid order.
"""

import hashlib
import json
import re
import secrets
import time
from datetime import timedelta

from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode

from audit.models import AuditEventType, AuditLog
from entities import scope as entity_scope

from . import branches, callcentre
from .models import CallerLine, CallStatus, IncomingCall

RECENT_MINUTES = 15  # a new call is a live card for this long, then it is «missed» in the list
DEDUPE_SECONDS = 60
THROTTLE_LIMIT = 30  # requests a minute for one line
THROTTLE_WINDOW = 60
MAX_BODY = 2048
FEED_LIMIT = 10
LIST_DAYS = 3
LIST_LIMIT = 200
CHOICES = {"delivery": CallStatus.DELIVERY, "repeat": CallStatus.DELIVERY, "takeaway": CallStatus.TAKEAWAY, "reservation": CallStatus.RESERVATION,
           "inquiry": CallStatus.INQUIRY, "dismiss": CallStatus.DISMISSED}
FORM_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")
NUMBER_IN_TEXT = re.compile(r"\+?\d[\d\s\-()]{5,}\d")

MESSAGES = {
    "ar": {
        "taken": "المكالمة دي أخدها {who}.", "taken_unknown": "المكالمة دي اتعاملت قبل كده.", "gone": "المكالمة دي مش موجودة.", "bad_action": "اختار حاجة من الأزرار.",
        "test_done": "اتعملت مكالمة تجريبية من {phone}.", "test_short": "اكتب رقم موبايل (٧ أرقام على الأقل) تجرّب بيه.",
        "issued": "اتعمل الرابط الجديد. انسخه دلوقتي: مش هيظهر تاني.", "switched_off": "اتقفل الخط. الرابط القديم بطّل يشتغل.",
        "no_entity": "اختار الفرع الأول.",
    },
    "en": {
        "taken": "{who} already took this call.", "taken_unknown": "This call was already handled.", "gone": "This call does not exist.", "bad_action": "Choose one of the buttons.",
        "test_done": "A test call from {phone} was made.", "test_short": "Enter a mobile number (7 digits at least) to try.",
        "issued": "The new address is ready. Copy it now: it will not be shown again.", "switched_off": "The line is off. The old address stopped working.",
        "no_entity": "Choose the branch first.",
    },
}


class AlreadyHandled(Exception):
    """Somebody chose for this call first. ``call`` is the row as that person left it."""

    def __init__(self, call):
        super().__init__("already handled")
        self.call = call


# --- the secret address ----------------------------------------------------------------------------------------------------

def hash_token(token):
    return hashlib.sha256(str(token or "").encode()).hexdigest()


def new_token():
    return secrets.token_urlsafe(24)


def line_for_token(token):
    """The active line a token belongs to, found by its hash (the database compares hashes, never the token), else None."""

    return CallerLine.objects.filter(token_hash=hash_token(token), active=True).first()


def _audit(line, user, action, after):
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="restaurant", action=action, object_type="restaurant.CallerLine",
                            object_id=str(line.pk), after_data={"entity": line.entity_id, **after})  # never the token or its hash


def line_of(entity):
    return CallerLine.objects.filter(entity=entity).first()


def issue(entity, user):
    """«اعمل الرابط» / «غيّر الرابط»: a new token for the branch's line (made on first use), switched on. The old address is a 404 from now.
    Returns ``(line, token)``; the token is shown once and only its hash is stored."""

    token = new_token()
    with transaction.atomic():
        line = CallerLine.objects.select_for_update().filter(entity=entity).first()
        created = line is None
        if created:
            try:
                with transaction.atomic():
                    line = CallerLine.objects.create(entity=entity, token_hash=hash_token(token), active=True)
            except IntegrityError:
                line = CallerLine.objects.select_for_update().get(entity=entity)
                created = False
        if not created:
            line.token_hash, line.active = hash_token(token), True
            line.save(update_fields=["token_hash", "active", "updated_at"])
        _audit(line, user, "caller_line_issue" if created else "caller_line_rotate", {"active": True})
    return line, token


def switch_off(entity, user):
    """«اقفل الخط»: the address stops working at once; «اعمل الرابط» makes a new one and switches it on again."""

    with transaction.atomic():
        line = CallerLine.objects.select_for_update().filter(entity=entity).first()
        if line is not None and line.active:
            line.active = False
            line.save(update_fields=["active", "updated_at"])
            _audit(line, user, "caller_line_off", {"active": False})
    return line


# --- the receiver ------------------------------------------------------------------------------------------------------------

def throttled(line):
    """True once a line has made more than 30 requests in the current minute (a counter in the cache, as the booking pages do)."""

    key = f"callerline:{line.pk}:{int(time.time()) // THROTTLE_WINDOW}"
    if cache.add(key, 1, THROTTLE_WINDOW * 2):
        return False
    try:
        return cache.incr(key) > THROTTLE_LIMIT
    except ValueError:
        cache.add(key, 1, THROTTLE_WINDOW * 2)
        return False


def extract_phone(text, lang="ar"):
    """The caller's number from whatever the phone app sent: Latin digits, compact (no spaces, dashes or brackets). The first run of
    digits in the text is taken, so «Incoming call 0100 123 4567» and «+٢٠ ١٠٠…» both work. Fewer than seven digits is a ValidationError."""

    typed = callcentre.latin_digits(str(text if text is not None else ""))[:300]
    found = NUMBER_IN_TEXT.search(typed)
    clean = callcentre.clean_phone(found.group(0) if found else typed, lang)
    return re.sub(r"[\s\-()]", "", clean)


def number_from_request(request):
    """The raw number text a phone app sent: a form field ``number``, a JSON ``{"number": ...}``, or the raw text body. None when there is none."""

    if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_BODY:
        return None
    if request.content_type in FORM_TYPES:
        value = request.POST.get("number")
        if value:
            return value
    try:
        body = request.body[:MAX_BODY].decode("utf-8", "replace").strip()
    except Exception:  # a multipart body that was already read as a form
        return None
    if body.startswith("{"):
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if isinstance(data, dict):
            return data.get("number")
    return body or None


def _resolve_customer(phone):
    try:
        return callcentre.find_caller(phone)
    except Exception:  # a lookup problem must never lose the call
        return None


def register(entity, phone, *, dedupe=True):
    """Record a call for ``entity``. Returns ``(call, created)``: with ``dedupe`` the same number again within 60 seconds is the call already there.
    The line row is locked first, so two requests arriving together cannot both create one."""

    with transaction.atomic():
        if dedupe:
            CallerLine.objects.select_for_update().filter(entity=entity).first()  # the lock: one request at a time per branch
            earlier = IncomingCall.objects.filter(entity=entity, phone=phone, received_at__gte=timezone.now() - timedelta(seconds=DEDUPE_SECONDS)).first()
            if earlier is not None:
                return earlier, False
        call = IncomingCall.objects.create(entity=entity, phone=phone, customer=_resolve_customer(phone), received_at=timezone.now())
    return call, True


# --- what the screens read ---------------------------------------------------------------------------------------------------

def calls(queryset=None):
    """The calls of the entity being worked in (the whole group sees every branch's)."""

    return entity_scope.scope(queryset if queryset is not None else IncomingCall.objects.all(), "entity")


def waiting_now():
    """The ``new`` calls of the last 15 minutes, oldest first, so the cashier who has waited longest is served first."""

    since = timezone.now() - timedelta(minutes=RECENT_MINUTES)
    return calls(IncomingCall.objects.filter(status=CallStatus.NEW, received_at__gte=since).select_related("customer", "entity")).order_by("received_at", "pk")[:FEED_LIMIT]


def is_missed(call, now=None):
    return call.status == CallStatus.NEW and call.received_at < (now or timezone.now()) - timedelta(minutes=RECENT_MINUTES)


def listing(show="open"):
    """The list: ``open`` (nobody chose yet) or ``all``, the last three days, newest first."""

    since = timezone.now() - timedelta(days=LIST_DAYS)
    rows = calls(IncomingCall.objects.filter(received_at__gte=since).select_related("customer", "entity", "handled_by"))
    if show != "all":
        rows = rows.filter(status=CallStatus.NEW)
    return list(rows.order_by("-received_at", "-pk")[:LIST_LIMIT])


def who(user):
    return (user.get_full_name() or user.get_username()) if user is not None else ""


def go_url(call, action, lang):
    """Where a choice leads. Delivery and «كرر» open the call screen on the number (its addresses, last orders and «كرر» are there); takeaway opens
    the counter, which shows the caller's name; a reservation opens the reservations; an inquiry or a dismissal stays where it is."""

    if action in ("delivery", "repeat"):
        query = {"lang": lang, "phone": call.phone}
        if branches.group_mode():
            query["entity"] = call.entity_id
        return f"{reverse('restaurant:call')}?{urlencode(query)}"
    if action == "takeaway":
        return f"{reverse('restaurant:counter')}?{urlencode({'lang': lang, 'call': call.pk})}"
    if action == "reservation":
        return f"{reverse('restaurant:reservations')}?{urlencode({'lang': lang})}"
    return ""


def card(call, lang):
    """One live card for the feed. Only what the cashier already sees on the call screen: name, last paid order, default address. No balance."""

    last, address = None, None
    if call.customer_id:
        rows = callcentre.last_orders(call.customer, 1)
        if rows:
            order = rows[0]["order"]
            last = {"number": order.number, "date": timezone.localtime(order.opened_at).strftime("%Y-%m-%d"), "total": f"{rows[0]['total']:,.2f}"}
        saved = callcentre.addresses_of(call.customer)
        if saved:
            address = callcentre.address_text(saved[0])
    return {"id": call.pk, "phone": call.phone, "name": call.customer.name if call.customer_id else None, "last_order": last, "address": address,
            "received_at": timezone.localtime(call.received_at).strftime("%H:%M"), "act_url": reverse("restaurant:call_act", args=[call.pk]),
            "go": {name: go_url(call, name, lang) for name in ("delivery", "repeat", "takeaway", "reservation")}}


def feed(lang):
    return [card(call, lang) for call in waiting_now()]


# --- the cashier's choice ----------------------------------------------------------------------------------------------------

def act(call_id, action, user):
    """Mark a call with the cashier's choice. The row is locked and checked: the first to choose keeps it. The same person choosing the same
    thing twice (a double tap) is the same answer, not a refusal. ``ObjectDoesNotExist`` when the call is not in the entity being worked in."""

    status = CHOICES.get(action)
    if status is None:
        raise ValidationError("bad_action")
    with transaction.atomic():
        call = calls(IncomingCall.objects.select_for_update(of=("self",)).filter(pk=call_id)).first()
        if call is None:
            raise ObjectDoesNotExist("call")
        if call.status != CallStatus.NEW:
            if call.handled_by_id == user.pk and call.status == status:
                return call
            raise AlreadyHandled(call)
        call.status, call.handled_by, call.handled_at = status, user, timezone.now()
        call.save(update_fields=["status", "handled_by", "handled_at"])
        AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="restaurant", action="call_choice", object_type="restaurant.IncomingCall",
                                object_id=str(call.pk), before_data={"status": CallStatus.NEW}, after_data={"status": status, "entity": call.entity_id})
    return call
