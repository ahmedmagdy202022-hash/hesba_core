"""HG-150: clocking in from the site, with the phone's own lock and its location (the contracting client, 14 Dec 2026).

An engineer or a supervisor on a project whose site location is set clocks in and out from their phone:

* the phone is registered once (a WebAuthn platform credential, «سجّل تليفونك»). Each punch is signed by it after the
  phone's own unlock (fingerprint, face or the phone's PIN). Hesba never sees the fingerprint; it checks the signature.
  One phone per employee: a new phone needs the manager to remove the old one first;
* the phone's location is compared, here on the server, with the project's site. Inside the range the punch is fine;
  outside it is still recorded and counted, flagged for the manager to accept or reject (Ahmed, 14 Dec 2026). A location
  the phone itself reports as too inaccurate is refused, and the employee tries again in the open;
* when the manager turns it on, each punch also carries a photo of the employee's face (kept as an attachment);
* the time is the server's, the project is the one the employee is assigned to that day (HG-148), and the day's times
  are written by the same ``services.check`` the plain button uses, so the monthly sheet, payroll (HG-147) and the
  project's cost (HG-148) read them unchanged. Such an employee can no longer use the plain button (``services.check``).

Nothing here posts money or stock.
"""

import json
import math
import time as clock
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from webauthn import (generate_authentication_options, generate_registration_options, options_to_json, verify_authentication_response,
                      verify_registration_response)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (AuthenticatorAttachment, AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor, ResidentKeyRequirement,
                                      UserVerificationRequirement)

from audit.models import AuditEventType, AuditLog

from . import map_link, services
from .models import AttendanceDay, PhoneKey, ProjectSite, PunchKind, PunchReview, SitePunch, SiteSettings

SESSION_REGISTER = "hg150_register"
SESSION_PUNCH = "hg150_punch"
#: How long a challenge stays usable, in seconds.
CHALLENGE_SECONDS = 300
#: Hosts a browser lets use WebAuthn over plain http (and the test client's). Everything else is https.
PLAIN_HTTP_HOSTS = ("localhost", "127.0.0.1", "testserver")
EARTH_RADIUS_M = 6371000

MESSAGES = {
    "ar": {"no_employee": "حسابك مش مربوط بموظف؛ اطلب من المدير يربطه من شاشة الموظفين.",
           "has_phone": "فيه تليفون متسجل لك بالفعل. لو غيرت تليفونك، اطلب من المدير يشيل القديم.",
           "no_phone": "سجّل تليفونك الأول من «سجّل تليفونك».", "no_site": "مفيش مشروع ليه مكان متحدد متسجل عليه النهارده.",
           "expired": "الطلب خلص وقته؛ اضغط الزرار تاني.", "phone_bad": "التليفون مأكدش هويتك؛ جرّب تاني وافتحه ببصمتك.",
           "location": "مش قادرين نقرا موقعك؛ اسمح للمتصفح ياخد الموقع وجرّب تاني.",
           "weak": "الموقع مش دقيق كفاية ({accuracy} متر)؛ اطلع في مكان مفتوح وجرّب تاني.",
           "selfie": "المدير مفعّل صورة مع كل تسجيل؛ صوّر وشك وجرّب تاني.", "decided": "التسجيل ده اتقرر قبل كده.",
           "radius": "النطاق من 20 لـ 5000 متر.", "accuracy": "أقل دقة مقبولة من 10 لـ 2000 متر.",
           "policy": "اختار: يتسجّل ويتراجع، أو يترفض.",
           "outside_blocked": "إنت بعيد عن الموقع ({distance} متر والنطاق {radius} متر)، والتسجيل من برّه النطاق مقفول. اقرب من الموقع وجرّب تاني.",
           "point": "اكتب خط العرض والطول صح (زي 30.044420 و 31.235712).",
           "link": "مش قادرين نطلّع المكان من الرابط ده؛ اكتب خط العرض والطول بإيدك.",
           "link_place": "الرابط ده لاسم مكان مش لنقطة، فمفيهوش خط العرض والطول. علّم المكان بضغطة طويلة على الخريطة وابعت رابطه، أو اكتب خط العرض والطول بإيدك.", "denied": "الشاشة دي للمدير بس."},
    "en": {"no_employee": "Your login is not linked to an employee; ask the manager to link it on the employees screen.",
           "has_phone": "A phone is already registered for you. If you changed phones, ask the manager to remove the old one.",
           "no_phone": "Register your phone first with «Register your phone».", "no_site": "No project with a set location is assigned to you today.",
           "expired": "That request ran out of time; press the button again.", "phone_bad": "The phone did not confirm it is you; try again and unlock it.",
           "location": "Your location could not be read; allow the browser to use it and try again.",
           "weak": "The location is not accurate enough ({accuracy} m); step into the open and try again.",
           "selfie": "The manager asks for a photo with each punch; take a photo of your face and try again.",
           "decided": "This punch was already decided.", "radius": "The range is 20 to 5000 metres.",
           "accuracy": "The worst accepted accuracy is 10 to 2000 metres.",
           "policy": "Choose: record it for review, or refuse it.",
           "outside_blocked": "You are {distance} m from the site (the range is {radius} m), and punching from outside the range is closed. Move closer and try again.",
           "point": "Enter a valid latitude and longitude (like 30.044420 and 31.235712).",
           "link": "The place could not be read from that link; type the latitude and longitude.",
           "link_place": "That link is to a named place, not a point, so it has no latitude and longitude. Drop a pin with a long press on the map and share that link, or type the numbers.", "denied": "This screen is for the manager only."},
}


def _words(lang):
    return MESSAGES["en" if lang == "en" else "ar"]


def _audit(user, action, obj, after, event=AuditEventType.UPDATE):
    AuditLog.objects.create(event_type=event, actor=user, module="attendance", action=action, object_type=f"attendance.{type(obj).__name__}",
                            object_id=str(obj.pk), before_data={}, after_data=after)


# ---- settings and sites ----

def site_settings():
    return SiteSettings.objects.get_or_create(pk=1)[0]


def site_for(employee, day=None):
    """The located site of the project the employee is assigned to on ``day`` (today by default), or None."""

    from projects.payroll_share import current_project

    project = current_project(employee, day or timezone.localdate())
    if project is None:
        return None
    return ProjectSite.objects.filter(project=project).select_related("project").first()


def distance_m(lat1, lng1, lat2, lng2):
    """The great-circle distance in metres (haversine); plenty for a site a few hundred metres across."""

    phi1, phi2 = math.radians(float(lat1)), math.radians(float(lat2))
    d_phi, d_lambda = phi2 - phi1, math.radians(float(lng2) - float(lng1))
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


# Arabic-Indic and Persian digits, and the Arabic decimal mark, as a manager may type them on an Arabic keyboard.
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫", "01234567890123456789.")


def _degrees(raw):
    """One coordinate as typed: a lone comma is a decimal comma (the Arabic locale's), never a thousands separator."""

    text = str(raw).strip().translate(_DIGITS)
    if text.count(",") == 1 and "." not in text:
        text = text.replace(",", ".")
    return Decimal(text).quantize(Decimal("0.000001"))


def _point(lat, lng, words):
    try:
        lat, lng = _degrees(lat), _degrees(lng)
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError(words["point"])
    if not lat.is_finite() or not lng.is_finite() or not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        raise ValidationError(words["point"])
    return lat, lng


def _whole(raw, low, high, message):
    try:
        value = int(str(raw).strip())
    except (ValueError, TypeError):
        raise ValidationError(message)
    if not low <= value <= high:
        raise ValidationError(message)
    return value


def _require_manage(user, lang):
    if not services.enabled():
        raise ValidationError(services.MESSAGES["en" if lang == "en" else "ar"]["module"])
    if not services.can_manage(user):
        raise PermissionDenied("Site attendance settings need master_data.manage_parties.")


@transaction.atomic
def save_settings(data, user, lang="ar"):
    _require_manage(user, lang)
    words = _words(lang)
    row = SiteSettings.objects.select_for_update().get_or_create(pk=1)[0]
    row.selfie_required = data.get("selfie_required") in (True, "1", "on", "true")
    row.default_radius_m = _whole(data.get("default_radius_m"), 20, 5000, words["radius"])
    row.max_accuracy_m = _whole(data.get("max_accuracy_m"), 10, 2000, words["accuracy"])
    if "outside_policy" in data:  # a page or call that does not send it leaves the choice as it was
        policy = str(data.get("outside_policy") or "").strip()
        if policy not in ("flag", "block"):
            raise ValidationError(words["policy"])
        row.outside_policy = policy
    row.updated_by = user
    row.save()
    _audit(user, "site_settings", row, {"selfie_required": row.selfie_required, "default_radius_m": row.default_radius_m,
                                        "max_accuracy_m": row.max_accuracy_m, "outside_policy": row.outside_policy})
    return row


def save_project_site(project, data, user, lang="ar"):
    """Set where a project's site is, or clear it (empty latitude and longitude) so its employees use the plain button again.
    A pasted map link, when there is one, gives the point instead of the two typed numbers (``map_link``); it is read
    before the transaction, so a short link's request to Google never holds the row's lock."""

    _require_manage(user, lang)
    words = _words(lang)
    lat, lng = (data.get("latitude") or "").strip(), (data.get("longitude") or "").strip()
    link, source = (data.get("map_link") or "").strip(), ""
    if link:
        lat, lng, source = map_link.coordinates(link, words)
    return _store_project_site(project, lat, lng, data.get("radius_m"), source, user, words)


@transaction.atomic
def _store_project_site(project, lat, lng, radius, source, user, words):
    current = ProjectSite.objects.select_for_update().filter(project=project).first()
    if not lat and not lng:
        if current is not None:
            _audit(user, "site_cleared", current, {"project": project.code})
            current.delete()
        return None
    lat, lng = _point(lat, lng, words)
    radius = _whole(radius, 20, 5000, words["radius"]) if str(radius or "").strip() else site_settings().default_radius_m
    row = current or ProjectSite(project=project)
    row.latitude, row.longitude, row.radius_m, row.updated_by = lat, lng, radius, user
    row.save()
    after = {"project": project.code, "latitude": str(lat), "longitude": str(lng), "radius_m": radius}
    if source:
        after["from_link"] = source
    _audit(user, "site_set", row, after)
    return row


@transaction.atomic
def remove_phone(key, user, lang="ar"):
    """The manager frees the employee to register a new phone."""

    _require_manage(user, lang)
    _audit(user, "phone_removed", key, {"employee": key.employee.code, "device": key.device_label, "registered": key.created_at.isoformat()},
           event=AuditEventType.DELETE)
    key.delete()


# ---- WebAuthn: where the request came from ----

def relying_party(request):
    """(rp id, origin) from the host Django already checked against ALLOWED_HOSTS. Behind Render's proxy request.scheme
    reads http, so anything but a local host is taken as https (browsers refuse WebAuthn on plain http anyway)."""

    host = request.get_host()
    name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    scheme = "http" if name in PLAIN_HTTP_HOSTS and not request.is_secure() else "https"
    return name, f"{scheme}://{host}"


def _remember(request, slot, challenge, employee):
    request.session[slot] = {"challenge": bytes_to_base64url(challenge), "employee": employee.pk, "at": clock.time()}


def _take(request, slot, employee, words):
    """The challenge kept for this employee, once: it is removed whatever happens next, so it cannot be replayed."""

    state = request.session.pop(slot, None)
    if not state or state.get("employee") != employee.pk or clock.time() - float(state.get("at") or 0) > CHALLENGE_SECONDS:
        raise ValidationError(words["expired"])
    return base64url_to_bytes(state["challenge"])


def _own(user, words):
    if not services.enabled():
        raise ValidationError(services.MESSAGES["ar"]["module"])
    employee = services.own_employee(user)
    if employee is None:
        raise PermissionDenied(words["no_employee"])
    return employee


def _label(user_agent):
    """A short name for the phone the manager can read, like «Android · Chrome», from the browser's user agent."""

    agent = str(user_agent or "")
    system = next((name for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                          ("Macintosh", "Mac"), ("Linux", "Linux")) if key in agent), "")
    browser = next((name for key, name in (("EdgA", "Edge"), ("Edg/", "Edge"), ("SamsungBrowser", "Samsung Internet"), ("CriOS", "Chrome"),
                                           ("FxiOS", "Firefox"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari")) if key in agent), "")
    return " · ".join(part for part in (system, browser) if part)[:120] or " ".join(agent.split())[:120]


# ---- registering the phone ----

def registration_options(request, lang="ar"):
    words = _words(lang)
    employee = _own(request.user, words)
    if PhoneKey.objects.filter(employee=employee).exists():
        raise ValidationError(words["has_phone"])
    rp_id, _origin = relying_party(request)
    options = generate_registration_options(
        rp_id=rp_id, rp_name="Hesba", user_id=f"hesba-employee-{employee.pk}".encode(), user_name=employee.code or str(employee.pk),
        user_display_name=employee.name, timeout=120000,
        authenticator_selection=AuthenticatorSelectionCriteria(authenticator_attachment=AuthenticatorAttachment.PLATFORM,
                                                               resident_key=ResidentKeyRequirement.DISCOURAGED,
                                                               user_verification=UserVerificationRequirement.REQUIRED))
    _remember(request, SESSION_REGISTER, options.challenge, employee)
    return options_to_json(options)


@transaction.atomic
def register_phone(request, credential, lang="ar"):
    words = _words(lang)
    employee = _own(request.user, words)
    challenge = _take(request, SESSION_REGISTER, employee, words)
    if PhoneKey.objects.select_for_update().filter(employee=employee).exists():
        raise ValidationError(words["has_phone"])
    rp_id, origin = relying_party(request)
    try:
        verified = verify_registration_response(credential=credential, expected_challenge=challenge, expected_rp_id=rp_id, expected_origin=origin,
                                                require_user_verification=True)
    except (WebAuthnException, ValueError, KeyError, TypeError, AttributeError):
        raise ValidationError(words["phone_bad"])
    credential_id = bytes_to_base64url(verified.credential_id)
    if PhoneKey.objects.filter(credential_id=credential_id).exists():
        raise ValidationError(words["phone_bad"])
    key = PhoneKey.objects.create(employee=employee, credential_id=credential_id, public_key=verified.credential_public_key,
                                  sign_count=verified.sign_count, device_label=_label(request.headers.get("User-Agent")))
    _audit(request.user, "phone_registered", key, {"employee": employee.code, "device": key.device_label}, event=AuditEventType.CREATE)
    return key


# ---- a punch ----

def punch_options(request, lang="ar"):
    words = _words(lang)
    employee = _own(request.user, words)
    key = PhoneKey.objects.filter(employee=employee).first()
    if key is None:
        raise ValidationError(words["no_phone"])
    if site_for(employee) is None:
        raise ValidationError(words["no_site"])
    rp_id, _origin = relying_party(request)
    options = generate_authentication_options(rp_id=rp_id, timeout=120000, user_verification=UserVerificationRequirement.REQUIRED,
                                              allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(key.credential_id))])
    _remember(request, SESSION_PUNCH, options.challenge, employee)
    return options_to_json(options)


def _credential_id(credential):
    data = json.loads(credential) if isinstance(credential, str) else credential
    return str((data or {}).get("rawId") or (data or {}).get("id") or "")


@transaction.atomic
def punch(request, credential, latitude, longitude, accuracy, selfie=None, lang="ar"):
    """Check the phone's signature, then the location, then record the punch. Returns (SitePunch, AttendanceDay, action)."""

    words = _words(lang)
    employee = _own(request.user, words)
    challenge = _take(request, SESSION_PUNCH, employee, words)
    key = PhoneKey.objects.select_for_update().filter(employee=employee).first()
    if key is None:
        raise ValidationError(words["no_phone"])
    rp_id, origin = relying_party(request)
    try:
        if _credential_id(credential) != key.credential_id:
            raise ValueError("another credential")
        verified = verify_authentication_response(credential=credential, expected_challenge=challenge, expected_rp_id=rp_id, expected_origin=origin,
                                                  credential_public_key=bytes(key.public_key), credential_current_sign_count=key.sign_count,
                                                  require_user_verification=True)
    except (WebAuthnException, ValueError, KeyError, TypeError, AttributeError):
        raise ValidationError(words["phone_bad"])
    key.sign_count, key.last_used_at = verified.new_sign_count, timezone.now()
    key.save(update_fields=["sign_count", "last_used_at"])

    site = site_for(employee)
    if site is None:
        raise ValidationError(words["no_site"])
    try:
        lat, lng = _point(latitude, longitude, words)
        accuracy = Decimal(str(accuracy).strip())
        if not accuracy.is_finite() or accuracy < 0:
            raise ValidationError(words["location"])
    except (ValidationError, InvalidOperation, ValueError, TypeError):
        raise ValidationError(words["location"])
    accuracy = int(accuracy.to_integral_value())
    rules = site_settings()
    if accuracy > rules.max_accuracy_m:
        raise ValidationError(words["weak"].format(accuracy=accuracy))
    if rules.selfie_required and not selfie:
        raise ValidationError(words["selfie"])

    now = timezone.now()
    distance = int(round(distance_m(lat, lng, site.latitude, site.longitude)))
    if distance > site.radius_m and rules.outside_policy == "block":  # refused before anything is written: no punch, no time on the day
        raise ValidationError(words["outside_blocked"].format(distance=distance, radius=site.radius_m))
    record, action = services.check(employee, request.user, lang, source="site", at=timezone.localtime(now).time().replace(second=0, microsecond=0))
    row = SitePunch.objects.create(
        employee=employee, day=record, date=record.date, at=now, kind=PunchKind.IN if action == "check_in" else PunchKind.OUT, project=site.project,
        latitude=lat, longitude=lng, accuracy_m=accuracy, distance_m=distance, radius_m=site.radius_m,
        review=PunchReview.OK if distance <= site.radius_m else PunchReview.FLAGGED, device_label=key.device_label, recorded_by=request.user)
    if selfie:
        from attachments.models import Kind, Stage
        from attachments.services import add_attachment

        add_attachment(row, selfie, request.user, kind=Kind.PHOTO, stage=Stage.PHOTO, lang=lang)
    _audit(request.user, "site_punch", row, {"employee": employee.code, "kind": row.kind, "project": site.project.code, "distance_m": distance,
                                             "radius_m": site.radius_m, "accuracy_m": accuracy, "review": row.review, "selfie": bool(selfie)},
           event=AuditEventType.CREATE)
    return row, record, action


# ---- the manager's decision on a punch outside the range ----

@transaction.atomic
def review(site_punch, accept, user, lang="ar"):
    """Accept keeps the time. Reject takes it off the day: a rejected time in makes the day absent, a rejected time out
    falls back to the latest other time out the site gave that day after its time in (or none). A time the manager changed
    by hand stays."""

    _require_manage(user, lang)
    words = _words(lang)
    row = SitePunch.objects.select_for_update().get(pk=site_punch.pk)
    if row.review != PunchReview.FLAGGED:
        raise ValidationError(words["decided"])
    row.review, row.reviewed_by, row.reviewed_at = (PunchReview.ACCEPTED if accept else PunchReview.REJECTED), user, timezone.now()
    row.save(update_fields=["review", "reviewed_by", "reviewed_at"])
    day = AttendanceDay.objects.select_for_update().filter(employee=row.employee, date=row.date).first()
    when = timezone.localtime(row.at).time().replace(second=0, microsecond=0)
    # The punch's own time comes off the day only while the day still carries it: the day the punch wrote (``row.day``)
    # and the same minute. A time the manager typed over is left alone, whatever the day's ``source`` (a manual time in
    # followed by a site time out keeps source «manual», and the site time out must still go).
    if not accept and day is not None and row.day_id == day.pk:
        if row.kind == PunchKind.IN and day.check_in == when:
            day.status, day.check_in, day.check_out = "absent", None, None
            day.recorded_by = user
            day.save()
        elif row.kind == PunchKind.OUT and day.check_out == when:
            # Only this day's own punches, and only times after its time in: a day the manager cleared leaves punches
            # behind (their ``day`` is null), and none of them may come back as this day's time out.
            others = (SitePunch.objects.filter(day=day, kind=PunchKind.OUT).exclude(pk=row.pk).exclude(review=PunchReview.REJECTED)
                      .order_by("-at"))
            times = [timezone.localtime(other.at).time().replace(second=0, microsecond=0) for other in others]
            day.check_out = next((moment for moment in times if day.check_in is None or moment >= day.check_in), None)
            day.recorded_by = user
            day.save()
    _audit(user, "site_punch_accepted" if accept else "site_punch_rejected", row,
           {"employee": row.employee.code, "date": str(row.date), "kind": row.kind, "distance_m": row.distance_m,
            "day": {"status": day.status, "in": str(day.check_in or ""), "out": str(day.check_out or "")} if day else None})
    return row


def flagged(limit=100):
    return (SitePunch.objects.filter(review=PunchReview.FLAGGED).select_related("employee", "project").order_by("-at")[:limit])
