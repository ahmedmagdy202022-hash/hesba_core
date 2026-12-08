"""R-CALLER-001 (HG-143): «مين بيتصل؟». The public receiver the shop's phone posts to, the live feed and the choice a cashier makes, the calls list, and the set-up.

Who may do what: the receiver is public (``login_not_required``, CSRF-exempt: a phone app has no session), guarded only by the secret in its address and
answering 404 for a wrong, changed or switched-off one, on a showcase (DEMO_MODE: its screens are public) and when the tables-and-orders module is off.
The feed, the choice and the list are for whoever takes orders (``sales.create_sales_invoice`` or ``restaurant.take_orders``), as the call screen is. The
set-up is seen with the invoices' view right and changed with ``master_data.manage_items``, as the delivery zones are. Nothing here posts anything.
"""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.http import Http404, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from permissions.decorators import require_any_permission, require_permission
from permissions.services import user_has_permission
from settings_core.module_gate import closed_module

from . import branches, callcentre, caller
from .models import CallStatus, IncomingCall
from .views import TABLES, TAKE, TAKE_ORDERS, VIEW, _base, _lang

SESSION_URL = "restaurant_caller_url"  # the new address, shown once: set by the POST that made it and taken out by the next GET

CARD_WORDS = {
    "ar": {
        "stack": "المكالمات الداخلة", "title": "مكالمة داخلة", "unknown": "رقم جديد (مش مسجل)", "last": "آخر طلب", "address": "العنوان",
        "delivery": "دليفري", "takeaway": "تيك أواي", "reservation": "حجز", "inquiry": "استفسار", "dismiss": "تجاهل", "repeat": "كرر آخر طلب",
        "close": "اقفل الكارت", "network": "مفيش اتصال. جرّب تاني.",
    },
    "en": {
        "stack": "Incoming calls", "title": "Incoming call", "unknown": "New number (not saved)", "last": "Last order", "address": "Address",
        "delivery": "Delivery", "takeaway": "Takeaway", "reservation": "Reservation", "inquiry": "Inquiry", "dismiss": "Dismiss", "repeat": "Repeat last order",
        "close": "Close the card", "network": "No connection. Try again.",
    },
}

CALLS_WORDS = {
    "ar": {
        "title": "المكالمات", "intro": "كل مكالمة داخلة على موبايل المحل. اختار لكل واحدة تعمل إيه؛ اللي ما حدّش ردّ عليها بتفضل هنا عشان ما يضيعش طلب.",
        "back": "الطاولات", "open": "مستنية / متردش عليها", "all": "كل المكالمات", "time": "الوقت", "phone": "الرقم", "customer": "العميل", "status": "الحالة",
        "by": "اتعامل معاها", "none": "مفيش مكالمات هنا.", "branch": "الفرع", "setup": "ربط موبايل المحل", "missed": "متردش عليها", "waiting": "مستنية",
        "no_customer": "رقم مش مسجل", "delivery": "دليفري", "takeaway": "تيك أواي", "reservation": "حجز", "inquiry": "استفسار", "dismiss": "تجاهل",
        "new": "جديدة", "dismissed": "اتجاهلت", "days": "آخر ٣ أيام.",
    },
    "en": {
        "title": "Calls", "intro": "Every call that came in on the shop's mobile. Choose what to do with each one; a call nobody answered stays here so no order is lost.",
        "back": "Tables", "open": "Waiting / missed", "all": "All calls", "time": "Time", "phone": "Number", "customer": "Customer", "status": "Status",
        "by": "Handled by", "none": "No calls here.", "branch": "Branch", "setup": "Connect the shop's phone", "missed": "Missed", "waiting": "Waiting",
        "no_customer": "Number not saved", "delivery": "Delivery", "takeaway": "Takeaway", "reservation": "Reservation", "inquiry": "Inquiry", "dismiss": "Dismiss",
        "new": "New", "dismissed": "Ignored", "days": "Last 3 days.",
    },
}

SETUP_WORDS = {
    "ar": {
        "title": "ربط موبايل المحل", "back": "المكالمات", "intro": "موبايل المحل (أندرويد) هيبعت رقم أي مكالمة داخلة لحسبة، وعلى شاشات الكاشير بيظهر كارت بيقولك مين بيتصل وانت تختار تعمل إيه. مفيش حاجة بتتفتح لوحدها.",
        "branch": "الفرع", "state": "حالة الخط", "on": "شغّال", "off": "مقفول", "none": "لسه ما اتعملش", "make": "اعمل الرابط", "rotate": "غيّر الرابط",
        "rotate_confirm": "الرابط القديم هيبطّل يشتغل فورًا، ولازم تحط الرابط الجديد في الموبايل. تكمّل؟", "turn_off": "اقفل الخط", "turn_off_confirm": "تقفل الخط؟ الموبايل هيبطّل يبعت المكالمات.",
        "shown_once": "الرابط ده بيظهر مرة واحدة بس. انسخه دلوقتي.", "url": "الرابط", "copy": "انسخ", "copied": "اتنسخ",
        "hidden_url": "الرابط مش بيتحفظ في حسبة. لو ضاع، غيّره واعمل واحد جديد.",
        "qr_title": "امسح الكود من تطبيق حسبة", "qr_hint": "افتح تطبيق «حسبة — المكالمات» على موبايل المحل واعمل مسح للكود ده بدل ما تكتب الرابط.",
        "qr_label": "كود QR للرابط، يتمسح من تطبيق حسبة — المكالمات",
        "app_title": "الطريقة الأسهل: تطبيق حسبة للمكالمات",
        "app_steps": [
            "نزّل تطبيق حسبة للمكالمات على موبايل المحل (أندرويد 10 أو أحدث). مفيش رابط تحميل هنا لسه. اطلب التطبيق من فريق حسبة.",
            "افتح التطبيق واعمل مسح للكود اللي فوق (أو الصق الرابط بإيدك).",
            "وافق على صلاحية المكالمات وجهات الاتصال اللي التطبيق بيطلبها.",
            "اضغط «جرّب» في التطبيق، أو اتصل على موبايل المحل من رقم تاني، وبعدها شوف الكارت على شاشات الكاشير.",
        ],
        "macro_title": "طريقة تانية: MacroDroid",
        "steps_title": "إزاي تربط الموبايل (دقيقتين)",
        "steps": [
            "نزّل تطبيق MacroDroid من متجر Play (مجاني).",
            "افتح التطبيق واضغط «Add Macro».",
            "في Trigger اختار Phone ثم «Incoming Call» وسيبه على أي رقم (Any Number).",
            "في Action اختار Connectivity أو Web ثم «HTTP Request».",
            "خلّي الطريقة POST، وحط الرابط اللي فوق في خانة الـ URL زي ما هو.",
            "خلّي نوع المحتوى Form (URL Encoded)، وضيف حقل اسمه number وقيمته النص السحري «Call number» (من علامة { } اختار Call number وهيظهر [call_number]).",
            "احفظ الماكرو ووافق على الصلاحيات اللي التطبيق بيطلبها (الاتصالات وسجل المكالمات).",
            "جرّب: اتصل على موبايل المحل من رقم تاني، أو اضغط «جرّب مكالمة» تحت.",
        ],
        "internet": "الموبايل لازم يكون عليه إنترنت. لو غيّرت الرابط هنا، غيّره في الماكرو كمان.",
        "test_title": "جرّب مكالمة", "test_hint": "اكتب أي رقم موبايل وهيظهر كارت مكالمة على شاشات الكاشير من غير ما حد يتصل.", "number": "الرقم", "test": "جرّب مكالمة",
        "view_only": "تقدر تشوف الإعداد، والتعديل لصاحب صلاحية المنيو والطاولات.", "choose_branch": "اختار الفرع",
    },
    "en": {
        "title": "Connect the shop's phone", "back": "Calls", "intro": "The shop's mobile (Android) sends the number of every incoming call to Hesba, and the cashier's screens show a card saying who is calling so you choose what to do. Nothing opens by itself.",
        "branch": "Branch", "state": "Line state", "on": "On", "off": "Off", "none": "Not made yet", "make": "Make the address", "rotate": "Change the address",
        "rotate_confirm": "The old address stops working at once, and the new one must be put in the phone. Go on?", "turn_off": "Switch the line off", "turn_off_confirm": "Switch the line off? The phone will stop sending calls.",
        "shown_once": "This address is shown once only. Copy it now.", "url": "Address", "copy": "Copy", "copied": "Copied",
        "hidden_url": "The address is not kept in Hesba. If it is lost, change it and make a new one.",
        "qr_title": "Scan the code from the Hesba app", "qr_hint": "Open the “Hesba Calls” app on the shop's mobile and scan this code instead of typing the address.",
        "qr_label": "QR code of the address, to be scanned from the Hesba Calls app",
        "app_title": "The easy way: the Hesba Calls app",
        "app_steps": [
            "Install the Hesba Calls app on the shop's mobile (Android 10 or newer). There is no download link here yet. Ask the Hesba team for the app.",
            "Open the app and scan the code above (or paste the address by hand).",
            "Allow the phone and contacts permissions the app asks for.",
            "Tap “Try” in the app, or call the shop's mobile from another number, then watch the card on the cashier's screens.",
        ],
        "macro_title": "The other way: MacroDroid",
        "steps_title": "How to connect the phone (two minutes)",
        "steps": [
            "Install the MacroDroid app from the Play Store (free).",
            "Open the app and tap “Add Macro”.",
            "Under Trigger choose Phone, then “Incoming Call”, and leave it on Any Number.",
            "Under Action choose Connectivity or Web, then “HTTP Request”.",
            "Set the method to POST and put the address above in the URL box exactly as it is.",
            "Set the body type to Form (URL Encoded) and add a field named number whose value is the magic text “Call number” (tap the { } icon, pick Call number, and [call_number] appears).",
            "Save the macro and allow the permissions the app asks for (phone and call log).",
            "Try it: call the shop's mobile from another number, or press “Try a call” below.",
        ],
        "internet": "The phone needs internet. If you change the address here, change it in the macro too.",
        "test_title": "Try a call", "test_hint": "Type any mobile number and a call card appears on the cashier's screens with no one calling.", "number": "Number", "test": "Try a call",
        "view_only": "You can see the set-up; changing it is for whoever manages the menu and tables.", "choose_branch": "Choose the branch",
    },
}


# --- the public receiver ------------------------------------------------------------------------------------------------------

@csrf_exempt
@never_cache
@login_not_required
def receive(request, token):
    """The phone's POST. 404 for a wrong, changed or switched-off address, on a showcase and when the module is off; 400 for a number under seven
    digits; 429 over thirty a minute. The answer is ``{"ok": true}`` and nothing about any customer."""

    if getattr(settings, "DEMO_MODE", False):
        raise Http404()
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    line = caller.line_for_token(token)
    if line is None or closed_module(request.path) is not None:
        raise Http404()
    if caller.throttled(line):
        return JsonResponse({"ok": False}, status=429)
    try:
        phone = caller.extract_phone(caller.number_from_request(request))
    except ValidationError:
        return JsonResponse({"ok": False}, status=400)
    caller.register(line.entity, phone)
    return JsonResponse({"ok": True})


# --- the screens' feed and the cashier's choice ------------------------------------------------------------------------------------

@require_any_permission(TAKE, TAKE_ORDERS)
@require_GET
@never_cache
def feed(request):
    return JsonResponse({"calls": caller.feed(_lang(request))})


def _list_url(lang, show="open"):
    return f"{reverse('restaurant:calls')}?lang={lang}&show={show}"


def _safe_next(request, lang):
    target = request.POST.get("next", "")
    return target if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()) else _list_url(lang)


@require_any_permission(TAKE, TAKE_ORDERS)
@require_POST
def act(request, pk):
    lang = _lang(request)
    words = caller.MESSAGES[lang]
    action = request.POST.get("action", "")
    ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    try:
        call = caller.act(pk, action, request.user)
    except ValidationError:
        if ajax:
            return JsonResponse({"ok": False, "message": words["bad_action"]}, status=400)
        messages.error(request, words["bad_action"])
        return redirect(_safe_next(request, lang))
    except ObjectDoesNotExist:
        raise Http404()
    except caller.AlreadyHandled as taken:
        name = caller.who(taken.call.handled_by)
        message = words["taken"].format(who=name) if name else words["taken_unknown"]
        if ajax:
            return JsonResponse({"ok": False, "message": message, "status": taken.call.status, "handled_by": name}, status=409)
        messages.warning(request, message)
        return redirect(_safe_next(request, lang))
    go = caller.go_url(call, action, lang)
    if ajax:
        return JsonResponse({"ok": True, "go": go, "status": call.status})
    return redirect(go or _safe_next(request, lang))


# --- the list ------------------------------------------------------------------------------------------------------------------

@require_any_permission(TAKE, TAKE_ORDERS)
def calls_list(request):
    lang = _lang(request)
    cw = CALLS_WORDS[lang]
    show = "all" if request.GET.get("show") == "all" else "open"
    now = timezone.now()
    rows = []
    for call in caller.listing(show):
        missed = caller.is_missed(call, now)
        label = (cw["missed"] if missed else cw["waiting"]) if call.status == CallStatus.NEW else cw.get(call.status, call.status)
        rows.append({"call": call, "missed": missed, "label": label, "act_url": reverse("restaurant:call_act", args=[call.pk]), "can_act": call.status == CallStatus.NEW,
                     "by": caller.who(call.handled_by), "branch": call.entity.display(lang)})
    choices = [{"name": name, "label": cw[name], "main": name in ("delivery", "takeaway")} for name in ("delivery", "takeaway", "reservation", "inquiry", "dismiss")]
    return render(request, "restaurant/calls.html", _base(request, page_title=cw["title"], cw=cw, rows=rows, show=show, choices=choices, grouped=branches.group_mode(),
                                                          here=_list_url(lang, show), can_setup=user_has_permission(request.user, VIEW)))


# --- the set-up ------------------------------------------------------------------------------------------------------------------

def _entity_rows(request, lang, shown):
    """One row per branch on the screen: the working one, or every branch the person may use across the group."""

    entities = [choice["entity"] for choice in branches.choices(request.user, lang)] if branches.group_mode() else [branches.working_entity()]
    rows = []
    for entity in entities:
        line = caller.line_of(entity)
        url = shown["url"] if shown and shown.get("entity") == entity.pk else None
        rows.append({"entity": entity, "label": entity.display(lang), "line": line, "active": bool(line and line.active), "url": url})
    return rows


@require_permission(VIEW)
def setup(request):
    lang = _lang(request)
    sw = SETUP_WORDS[lang]
    words = caller.MESSAGES[lang]
    can_edit = user_has_permission(request.user, TABLES)
    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied("Changing the phone line needs master_data.manage_items.")
        action = request.POST.get("action", "")
        entity = branches.pick(request.user, request.POST.get("entity")) if branches.group_mode() else branches.working_entity()
        back = f"{reverse('restaurant:calls_setup')}?lang={lang}"
        if entity is None:
            messages.error(request, words["no_entity"])
            return redirect(back)
        if action == "issue":
            line, token = caller.issue(entity, request.user)
            request.session[SESSION_URL] = {"entity": entity.pk, "url": request.build_absolute_uri(reverse("restaurant:call_in", args=[token]))}
            messages.success(request, words["issued"])
        elif action == "off":
            caller.switch_off(entity, request.user)
            messages.success(request, words["switched_off"])
        elif action == "test":
            try:
                phone = caller.extract_phone(request.POST.get("number"), lang)
            except ValidationError:
                messages.error(request, words["test_short"])
            else:
                caller.register(entity, phone, dedupe=False)
                messages.success(request, words["test_done"].format(phone=phone))
        return redirect(back)
    shown = request.session.pop(SESSION_URL, None)  # the full address is on the page this once
    rows = _entity_rows(request, lang, shown)
    return render(request, "restaurant/calls_setup.html", _base(request, page_title=sw["title"], sw=sw, rows=rows, can_edit=can_edit, grouped=branches.group_mode(),
                                                                has_url=any(row["url"] for row in rows)))
