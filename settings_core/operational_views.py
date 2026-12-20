from django.conf import settings as django_settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse

from permissions.decorators import require_permission
from permissions.models import Role
from permissions.services import user_has_permission

from .models import ClientProfile, SystemSetting
from .setup_services import ModuleChangeRefused, ModuleNeeded, module_settings_rows, set_module_enabled
from . import capabilities as caps
from . import setup_catalog as catalog
from .currency import CurrencyChangeRefused, change_company_currency, currency_choices, has_financial_records


STRINGS = {
    "ar": {"page_title": "الإعدادات", "dashboard": "لوحة القيادة", "language": "English", "settings": "إعدادات التشغيل", "roles": "الأدوار والصلاحيات", "back": "العودة للإعدادات", "hidden": "قيمة حساسة مخفية",
           "modules": "أقسام البرنامج", "modules_lead": "دي الأقسام اللي تناسب نشاطك. شغّل أو أوقف أي قسم: الإيقاف بيخفي القسم وشاشاته بس، وبياناته بتفضل محفوظة زي ما هي.",
           "in_menu": "في القايمة", "needs_module": "محتاج", "needed_by_short": "بيعتمد عليه", "required_lock": "أساسي لنشاطك",
           "your_activity": "نشاطك", "inside": "فيه لنشاطك:", "open": "افتح", "features": "مميزات نشاطك", "features_lead": "شاشات جاية مع نشاطك نفسه، مش محتاجة تتشغّل.",
           "may_need": "ممكن تحتاجها", "change_activity": "النشاط بيتغيّر من إعداد النشاط.",
           "state_on": "شغّال", "state_off": "مش شغّال", "state_required": "أساسي · شغّال دايمًا", "state_soon": "قريبًا", "state_paused": "واقفة لحد ما يشتغل قسم", "needs": "محتاجة قسم", "works_with": "أحسن مع",
           "turn_on": "تشغيل", "turn_off": "إيقاف", "view_only": "تقدر تشوف الأقسام بس؛ التغيير لصاحب الحساب.",
           "setup_first": "كمّل الإعداد الأول قبل ما تغيّر الأقسام.", "saved_on": "اشتغل قسم «{module}».", "saved_off": "اتوقف قسم «{module}». بياناته محفوظة.", "refused": "التغيير ده مش مسموح: القسم أساسي لنشاطك أو لسه مش متاح.",
           "needed_by": "مينفعش تقفل «{module}» و«{others}» شغّال: محتاجه علشان يشتغل. اقفل «{others}» الأول.",
           "also_on": "واشتغل معاه: {modules}.", "cap_also_on": "واشتغل معاها قسم: {modules}.", "paused_now": "ووقفت معاه لحد ما يرجع: {capabilities}.",
           "currency": "العملة", "currency_lead": "حسبة بتستخدم عملة واحدة للشركة، وبتظهر جنب كل مبلغ.", "currency_field": "عملة الشركة", "save": "حفظ",
           "currency_locked": "العملة مقفولة لأن فيه مبالغ متسجلة بيها بالفعل (فواتير أو حركات خزنة أو أرصدة افتتاحية). حسبة مابتحوّلش المبالغ بين العملات، فتغييرها دلوقتي هيغيّر معنى الأرقام.", "currency_saved": "العملة اتغيرت لـ {code}.", "no_profile": "لسه مفيش بيانات شركة. كمّل الإعداد الأول.",
           "capabilities": "خصائص الشغل", "capabilities_lead": "طرق شغل بيحتاجها بعض الأنشطة بس، ومعروض هنا اللي يناسب نشاطك بس. شغّل أو اقفل أي خاصية في أي وقت، وبياناتها مش بتتمسح.",
           "where": "هتلاقيها في", "open_it": "افتحها", "wake": "شغّل {module}", "group_on": "{n} شغّالة",
           "suggested": "مقترح لنشاطك", "cap_saved_on": "اشتغلت «{capability}».", "cap_saved_off": "اتوقفت «{capability}». بياناتها محفوظة.", "cap_refused": "التغيير ده مش مسموح: الخاصية لسه مش متاحة."},
    "en": {"page_title": "Settings", "dashboard": "Dashboard", "language": "العربية", "settings": "Operational settings", "roles": "Roles and permissions", "back": "Back to settings", "hidden": "Sensitive value hidden",
           "modules": "Modules", "modules_lead": "These are the modules that suit your activity. Switch any of them on or off: switching off only hides the module and closes its screens; its data is kept as it is.",
           "in_menu": "In the menu", "needs_module": "Needs", "needed_by_short": "Needed by", "required_lock": "Core for your activity",
           "your_activity": "Your activity", "inside": "For your activity:", "open": "Open", "features": "Your activity's features", "features_lead": "Screens that come with your activity itself; nothing to switch on.",
           "may_need": "You may need", "change_activity": "The activity is changed from the activity setup.",
           "state_on": "On", "state_off": "Off", "state_required": "Required for your activity", "state_soon": "Coming soon", "state_paused": "Paused until this module is on:", "needs": "Needs the module", "works_with": "Works best with",
           "turn_on": "Switch on", "turn_off": "Switch off", "view_only": "You can view modules; changing them is for the account owner.",
           "setup_first": "Finish setup before changing modules.", "saved_on": "The “{module}” module is on.", "saved_off": "The “{module}” module is off. Its data is kept.", "refused": "That change is not allowed: the module is required for your activity or not available yet.",
           "needed_by": "“{module}” cannot be switched off while “{others}” is on: it needs it to work. Switch “{others}” off first.",
           "also_on": "Also switched on with it: {modules}.", "cap_also_on": "The module it needs is on too: {modules}.", "paused_now": "Paused with it until it is back: {capabilities}.",
           "currency": "Currency", "currency_lead": "Hesba uses one currency for the company, shown beside every amount.", "currency_field": "Company currency", "save": "Save",
           "currency_locked": "The currency is locked because amounts are already recorded in it (invoices, cash movements or opening balances). Hesba does not convert amounts between currencies, so changing it now would change what the figures mean.", "currency_saved": "The currency is now {code}.", "no_profile": "There is no company profile yet. Finish setup first.",
           "capabilities": "Features", "capabilities_lead": "Ways of working only some businesses need; only the ones that suit yours are listed. Switch any of them on or off at any time, and nothing is deleted.",
           "where": "Where you find it", "open_it": "Open", "wake": "Switch on {module}", "group_on": "{n} on",
           "suggested": "Suggested for you", "cap_saved_on": "“{capability}” is on.", "cap_saved_off": "“{capability}” is off. Its data is kept.", "cap_refused": "That change is not allowed: the capability is not available yet."},
}


def _lang(request):
    return "en" if request.GET.get("lang") == "en" else "ar"


def _context(request, **extra):
    lang = _lang(request)
    context = {"lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": STRINGS[lang], "page_title": STRINGS[lang]["page_title"]}
    context.update(extra)
    return context


def lang_of(request):
    return "en" if (request.GET.get("lang") or request.POST.get("lang")) == "en" else "ar"


#: R2: the screen each feature opens on (a capability's paths are the prefixes
#: it owns, not always a page of their own).
FEATURE_LANDING = {
    "pos": "sales:pos", "shift_required": "shifts:mine", "barcode": "barcode:labels", "price_lists": "pricing:list", "units": "units:index",
    "variants": "variants:index", "batches_expiry": "batches:index", "serials": "serials:index",
    "installments": "installments:list", "vat": "taxes:settings", "e_invoice": "einvoice:issuer", "e_receipt": "ereceipt:board", "fixed_assets": "fixed_assets:list",
    "quotations": "orders:list", "drugs": "pharmacy:lookup", "inpatient": "medical:beds", "shipping": "shipping:board", "promotions": "promotions:list", "online_store": "onlinestore:board", "loyalty": "loyalty:home",
    "deposits": "appointments:agenda", "online_booking": "appointments:booking_settings", "payment_links": "payments:gateway", "gift_cards": "giftcards:list",
    "ai_voice_summary": "dashboard_snapshot",  # A1 (HG-079): the card lives on the dashboard
    "ai_ask": "ai:ask",  # A2 (HG-080)
    "ai_invoice_photo": "ai:invoice_photo",  # A3 (HG-081)
}


def _opens_for(user, url):
    """The landing page's own permission gate, read from its view, applied to ``user``."""

    from django.urls import resolve

    view = resolve(url.split("?")[0]).func
    own_rule = getattr(view, "opens_for", None)  # a screen whose gate is more than a permission code says so itself (M8's bed board)
    if own_rule is not None:
        return bool(own_rule(user))
    needed = getattr(view, "required_permission", None)
    if needed:
        return user_has_permission(user, needed)
    any_of = getattr(view, "required_permissions", ())
    return not any_of or any(user_has_permission(user, code) for code in any_of)


def _features(lang, user):
    """R2: each optional feature in plain words: on or off, and where it lives once on.

    The Open link is left out when the viewer could not open that screen."""

    from .capabilities import CAPABILITIES, about, enabled_capabilities, fits, label

    on = set(enabled_capabilities())
    profile = ClientProfile.get_active()
    activity, sub_activity = (profile.activity_slug, profile.sub_activity_slug) if profile else ("", "")
    rows = []
    for slug, info in CAPABILITIES.items():
        if not info.get("available"):
            continue
        if not fits(activity, slug, sub_activity) and slug not in on:  # AUDIT-3 + SETTINGS-TRACK: the sub-activity's fit
            continue
        name = FEATURE_LANDING.get(slug)
        url = reverse(name) if name else ""
        rows.append({
            "slug": slug,
            "label": label(slug, lang),
            "about": about(activity, slug, lang),
            "on": slug in on,
            # Only a feature at work opens anything: one switched on but paused (its module is off, as the appointments
            # module for deposits) shows no chip on the overview, so it gets no link either.
            "url": url if url and slug in on and _opens_for(user, url) else "",
        })
    return rows


MONTHS = {
    "ar": ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"),
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
}


GROUP_LINKS = {
    "company": "settings_core:company", "entities": "entities:list", "currency": "settings_core:currency",
    "modules": "settings_core:modules", "capabilities": "settings_core:capabilities",
    "users": "settings_core:users", "roles": "settings_core:roles",
    "taxes": "taxes:settings", "einvoice": "einvoice:issuer",
    "backups": "settings_core:backup_key", "storage": "settings_core:storage", "imports": "imports:home",
    "daily_email": "settings_core:daily_email",
}


def _group_links(user):
    """{key: True} for each grouped settings link whose page ``user`` may open."""

    return {key: _opens_for(user, reverse(name)) for key, name in GROUP_LINKS.items()}


def _plain_profile(client, lang):
    """R2-10: the company's settings in words an owner reads, not field values."""

    if client is None:
        return None
    from . import setup_catalog as catalog
    from .currency import CURRENCIES
    from .setup_services import enabled_modules

    month = client.fiscal_year_start_month
    zones = {"Africa/Cairo": ("القاهرة", "Cairo")}
    zone = zones.get(client.timezone)
    return {
        "activity": catalog.activity_label(client.activity_slug, lang) if client.activity_slug else "",
        "sub_activity": catalog.sub_activity_label(client.activity_slug, client.sub_activity_slug, lang) if client.sub_activity_slug else "",
        "language": {"ar": "العربية", "en": "English"}.get(client.default_language, client.default_language),
        # TRACK-START S16: the currency by its name ("جنيه مصري"), like the currency screen.
        "currency": dict((code, labels) for code, labels in CURRENCIES).get(client.default_currency, {}).get("en" if lang == "en" else "ar", client.default_currency),
        "timezone": (zone[1] if lang == "en" else zone[0]) if zone else client.timezone,
        # A month outside 1-12 (the field has no validator) is shown as stored, flagged, never wrapped.
        "fiscal_start": MONTHS["en" if lang == "en" else "ar"][month - 1] if month in range(1, 13) else "",
        "fiscal_bad": "" if month in range(1, 13) else str(month),
        "modules_on": len(enabled_modules()), "modules_total": len(catalog.MODULE_SLUGS),
    }


@require_permission("settings.view_settings")
def settings_overview(request):
    can_manage = user_has_permission(request.user, "settings.manage_settings") and request.user.is_superuser
    lang = lang_of(request)
    client = ClientProfile.get_active()
    features = _features(lang, request.user)
    from . import settings_shell

    return render(
        request,
        "settings_core/overview.html",
        _context(
            request,
            ready=settings_shell.readiness(request.user, lang) if client is not None else None,
            tiles=[group for group in settings_shell.sections(request.user, lang, "overview")],
            client=client,
            plain=_plain_profile(client, lang),
            opens=_group_links(request.user),
            features_on=sum(1 for feature in features if feature["on"]),
            settings=SystemSetting.objects.filter(active=True),
            features=features,
            can_manage=can_manage,
            # TRACK-START S04: a showcase has no support corner; Django Admin is closed there (config.urls).
            show_advanced=can_manage and not getattr(django_settings, "DEMO_MODE", False),
            admin_settings_url=reverse("admin:settings_core_clientprofile_changelist") if can_manage else "",
            # DEMO-FIRST-RUN: the wizard's questions stay reachable here for testers (the demo never asks them up front).
            setup_questions_url=(f"{reverse('setup_questions')}?lang={lang}&activity={client.activity_slug}&sub_activity={client.sub_activity_slug}"
                                 if client is not None and client.activity_slug and getattr(django_settings, "DEMO_MODE", False)
                                 and user_has_permission(request.user, "settings.manage_settings") else ""),
        ),
    )


#: AUDIT-1: the roles screen speaks in sections and plain names, never in permission codes.
PERMISSION_SECTIONS = {
    "sales": ("المبيعات", "Sales"), "purchases": ("المشتريات", "Purchases"), "inventory": ("المخزون", "Inventory"),
    "master_data": ("البيانات الأساسية", "Master data"), "cashboxes": ("الخزن والمصروفات", "Cash and expenses"),
    "reports": ("التقارير", "Reports"), "accounting": ("الحسابات العامة", "Accounting"), "closing": ("إقفال الفترات", "Period closing"),
    "settings": ("الإعدادات", "Settings"), "permissions": ("الصلاحيات", "Permissions"), "audit": ("سجل المراجعة", "Audit log"),
    "imports": ("الاستيراد", "Imports"), "medical": ("الملفات الطبية", "Medical records"), "barcode": ("الباركود", "Barcodes"),
    "restaurant": ("الطاولات والطلبات", "Tables & orders"), "projects": ("المشاريع", "Projects"),
    "giftcards": ("كروت الهدايا", "Gift cards"),
}
ROLE_ABOUT = {
    "owner": ("كل حاجة: الأرقام والإعدادات والصلاحيات والإقفال.", "Everything: figures, settings, permissions and closing."),
    "manager": ("الشغل اليومي كله: بيع وشراء ومخزون وتقارير، من غير الإقفال والصلاحيات.", "All the daily work: selling, buying, stock and reports, without closing and permissions."),
    "accountant": ("الحسابات والتحصيل والدفع والمصروفات والتقارير المالية.", "Accounts, collections, payments, expenses and financial reports."),
    "cashier": ("البيع والتحصيل من العملاء وخزنة اليوم.", "Selling, collecting from customers and the day's cashbox."),
    "stock_keeper": ("المخزون والمخازن والاستلام من الموردين.", "Stock, warehouses and receiving from suppliers."),
    "support": ("الدعم الفني: يشوف الإعدادات من غير ما يغيّر في الأرقام.", "Technical support: sees settings without touching the figures."),
    "waiter": ("الطاولات والطلبات والمطبخ، من غير ما يحاسب أو يشوف الفواتير والخزنة.", "Tables, orders and the kitchen, without billing or seeing invoices and the cashbox."),
    "site_engineer": ("المشاريع والمقايسة، الكميات المنفذة في مستخلص مسودة، وصرف الخامات للموقع.",
                      "Projects and the bill of quantities, quantities done on a draft certificate, materials issued to the site."),
    "doctor": ("يكشف على المرضى: يقرأ ملفاتهم ويسجّل الكشوفات، ويشوف دوره في قائمة الانتظار؛ من غير الفواتير والخزنة والتقارير.",
               "Treats patients: reads their files and records visits, and sees their turn in the waiting list; no invoices, cashbox or reports."),
    "production_worker": ("شاشة العامل: يبدأ مرحلة أمر الإنتاج ويسجّل نهايتها والسليم والمعيب، من غير تكلفة ولا بيع ولا خزنة.",
                          "The floor screen: starts a production order's stage and records its finish with good and defective units; no costs, sales or cash."),
    "attendance_only": ("يسجّل حضوره وانصرافه ويطلب إجازة من شاشة «حضوري وانصرافي» بس؛ مفيش أي شاشة تانية ولا أرقام.",
                        "Clocks in and out and asks for leave from «My attendance» only; no other screen and no figures."),  # HG-157
}


def _role_sections(role, lang, fits=None):
    sections = {}
    fits = {} if fits is None else fits
    for grant in role.rolepermission_set.all():
        permission = grant.permission
        if permission.module not in fits:
            fits[permission.module] = _section_fits(permission.module)
        if not (grant.allow and permission.active and fits[permission.module]):
            continue
        ar, en = PERMISSION_SECTIONS.get(permission.module, (permission.module, permission.module))
        name = (permission.name_en or permission.name_ar) if lang == "en" else permission.name_ar
        sections.setdefault(en if lang == "en" else ar, []).append(name)
    return [{"name": name, "items": sorted(items)} for name, items in sections.items()]


ROLE_WORDS = {
    "ar": {"new_role": "دور جديد", "copy": "انسخه لدور جديد", "edit": "عدّل", "custom": "دور خاص", "users_screen": "المستخدمون",
           "in_use": "{n} مستخدم", "form_new": "دور جديد", "form_edit": "تعديل الدور", "from": "بداية من دور", "from_none": "— من غير —",
           "name_ar": "اسم الدور (عربي)", "name_en": "اسم الدور (إنجليزي)", "about": "الدور ده بيعمل إيه (اختياري)", "active": "الدور شغال",
           "what": "يقدر يعمل إيه", "save": "حفظ الدور", "saved": "اتحفظ الدور «{name}».", "back": "الأدوار",
           "locked_note": "إدارة الأدوار والمستخدمين بتفضل لصاحب الحساب بس، فمش موجودة هنا.",
           "system_note": "الأدوار الأساسية ثابتة عشان كل الشاشات متظبطة عليها. لو محتاج حاجة بينهم، انسخ الأقرب وعدّل فيه.",
           "intro": "كل دور بيقول صاحبه يقدر يعمل إيه. اختار دور جاهز للمستخدم، أو اعمل دور خاص بيك.",
           "role_name_required": "اكتب اسم الدور.", "role_name_taken": "في دور تاني بنفس الاسم.", "role_needs_permissions": "اختار حاجة واحدة على الأقل الدور ده يقدر يعملها.",
           "role_locked_permission": "إدارة الأدوار مش بتتدّى لدور خاص.", "role_unknown_permission": "في صلاحية مش معروفة؛ حدّث الصفحة.",
           "role_beyond_actor": "مينفعش تدّي صلاحية إنت نفسك معندكش.", "role_system_locked": "الأدوار الأساسية مش بتتعدّل؛ انسخها لدور جديد.",
           "role_in_use": "في مستخدمين شغالين على الدور ده؛ غيّر دورهم الأول.", "role_manage_denied": "إدارة الأدوار لصاحب الحساب بس."},
    "en": {"new_role": "New role", "copy": "Copy to a new role", "edit": "Edit", "custom": "Custom role", "users_screen": "Users",
           "in_use": "{n} users", "form_new": "New role", "form_edit": "Edit role", "from": "Start from role", "from_none": "— none —",
           "name_ar": "Role name (Arabic)", "name_en": "Role name (English)", "about": "What this role does (optional)", "active": "Role is active",
           "what": "What it can do", "save": "Save role", "saved": "Role “{name}” saved.", "back": "Roles",
           "locked_note": "Managing roles and users stays with the account owner, so it is not offered here.",
           "system_note": "The built-in roles are fixed because every screen is set up on them. For something in between, copy the closest and change it.",
           "intro": "Each role says what its holder can do. Pick a ready role for a user, or make a role of your own.",
           "role_name_required": "Enter the role's name.", "role_name_taken": "Another role has this name.", "role_needs_permissions": "Tick at least one thing this role can do.",
           "role_locked_permission": "Managing roles cannot go in a custom role.", "role_unknown_permission": "An unknown permission; reload the page.",
           "role_beyond_actor": "You cannot give a permission you do not hold.", "role_system_locked": "Built-in roles are not edited; copy one to a new role.",
           "role_in_use": "Active users have this role; change their role first.", "role_manage_denied": "Managing roles is the account owner's."},
}


#: A permission section that belongs to one activity or module (UI-TRACK F25): a clothes shop is not offered medical files.
SECTION_NEEDS = {"medical": ("activity", "medical"), "restaurant": ("module", "tables_orders"), "projects": ("module", "projects")}
#: TRACK-START S06: a ready-made role whose work is one module's (HG-048) shows only where that module is used.
ROLE_NEEDS = {"waiter": ("module", "tables_orders"), "site_engineer": ("module", "projects"), "doctor": ("activity", "medical"),  # HG-084
              "production_worker": ("module", "manufacturing")}  # HG-140 (Manufacturing F8)


def _section_fits(module, needs=SECTION_NEEDS):
    need = needs.get(module)
    if need is None:
        return True
    from settings_core.models import ClientProfile
    from settings_core.setup_services import usable_modules

    kind, slug = need
    if kind == "module":
        return slug in usable_modules()
    profile = ClientProfile.get_active()
    return getattr(profile, "activity_slug", "") == slug


def _permission_groups(lang, chosen):
    """The role form's ticks, by section. A section this business does not use is left off the
    screen; whatever it already grants is carried in ``kept`` so saving does not take it away."""

    from permissions.role_services import grantable_permissions

    groups = {}
    kept = []
    fits = {}
    for permission in grantable_permissions():
        if permission.module not in fits:
            fits[permission.module] = _section_fits(permission.module)
        if not fits[permission.module]:
            if permission.code in chosen:
                kept.append(permission.code)
            continue
        ar, en = PERMISSION_SECTIONS.get(permission.module, (permission.module, permission.module))
        name = (permission.name_en or permission.name_ar) if lang == "en" else permission.name_ar
        groups.setdefault(en if lang == "en" else ar, []).append({"code": permission.code, "name": name, "on": permission.code in chosen})
    return [{"name": name, "items": sorted(items, key=lambda row: row["name"])} for name, items in groups.items()], kept


@require_permission("settings.view_settings")
def role_list(request):
    from permissions.role_services import copyable, in_use

    can_manage = user_has_permission(request.user, "permissions.manage_roles")
    lang = lang_of(request)
    roles = [role for role in Role.objects.filter(active=True).prefetch_related("rolepermission_set__permission").order_by("-is_system_role", "pk")
             if _section_fits(role.code, ROLE_NEEDS) or in_use(role)]  # S06: no waiter in a clothes shop, unless someone holds it
    fits = {}  # one look at the activity and modules per section, not per permission
    for role in roles:
        role.sections = _role_sections(role, lang, fits)
        about = ROLE_ABOUT.get(role.code)
        role.about = (about[1] if lang == "en" else about[0]) if about else role.description
        role.copyable = copyable(role)
        users = in_use(role) if can_manage else 0
        role.users_label = ROLE_WORDS[lang]["in_use"].format(n=users) if users else ""
    return render(request, "settings_core/roles.html", _context(request, roles=roles, can_manage=can_manage, rw=ROLE_WORDS[lang]))


@require_permission("permissions.manage_roles")
def role_form(request, pk=None):
    """FB-ROLES: a role of the owner's own, made from scratch or as a copy of a ready one."""

    from django.core.exceptions import ValidationError
    from django.shortcuts import get_object_or_404

    from permissions.role_services import create_role, role_codes, update_role

    lang = lang_of(request)
    words = ROLE_WORDS[lang]
    role = get_object_or_404(Role, pk=pk, is_system_role=False) if pk else None
    source = None
    if role is None and (request.GET.get("from") or "").isdigit():
        source = Role.objects.filter(pk=request.GET["from"]).first()
    error = ""
    if request.method == "POST":
        data = {"name_ar": request.POST.get("name_ar", ""), "name_en": request.POST.get("name_en", ""),
                "description": request.POST.get("description", ""), "codes": request.POST.getlist("perm"), "actor": request.user}
        try:
            if role is None:
                saved = create_role(**data)
            else:
                saved = update_role(role, active=request.POST.get("active") == "on", **data)
        except ValidationError as exc:
            error = " ".join(words.get(message, message) for message in exc.messages)
            form = dict(data, active=request.POST.get("active") == "on")
            chosen = set(data["codes"])
        else:
            messages.success(request, words["saved"].format(name=saved.name_ar))
            return redirect(f"{reverse('settings_core:roles')}?lang={lang}")
    else:
        base = role or source
        form = {"name_ar": role.name_ar if role else "", "name_en": role.name_en if role else "",
                "description": role.description if role else "", "active": role.active if role else True}
        chosen = set(role_codes(base)) if base else set()
    groups, kept = _permission_groups(lang, chosen)
    return render(request, "settings_core/role_form.html", _context(
        request, rw=words, role=role, source=source, form=form, groups=groups, kept=kept, error=error,
        title=words["form_edit"] if role else words["form_new"]))


@require_permission("settings.view_settings")
def module_settings(request):
    """SETTINGS-001: switch modules on and off without the admin site."""

    profile = ClientProfile.get_active()
    lang = _lang(request)
    words = STRINGS[lang]
    can_manage = user_has_permission(request.user, "settings.manage_settings")
    if request.method == "POST":
        if not can_manage:
            raise PermissionDenied("Changing modules needs settings.manage_settings.")
        slug = request.POST.get("module", "")
        enabled = request.POST.get("enabled") == "1"
        name = _module_name(profile, lang)
        before = set(caps.enabled_capabilities())
        switched = []
        try:
            changed = set_module_enabled(profile, slug, enabled, user=request.user, switched_modules=switched)
        except ModuleNeeded as refused:
            messages.error(request, words["needed_by"].format(module=name(slug), others=("”, “" if lang == "en" else "»، «").join(name(other) for other in refused.needed_by)))
        except ModuleChangeRefused:
            messages.error(request, words["setup_first"] if profile is None or not profile.setup_is_complete else words["refused"])
        else:
            if changed:
                key = "saved_on" if enabled else "saved_off"
                messages.success(request, words[key].format(module=name(slug)))
                if switched:
                    messages.info(request, words["also_on"].format(modules=(", " if lang == "en" else "، ").join(name(other) for other in switched)))
                paused = [caps.label(cap, lang) for cap in caps.CAPABILITY_SLUGS if cap in before and cap not in caps.enabled_capabilities()]
                if paused:  # SETTINGS-TRACK: expiry dates and serial numbers rest while the store is off
                    messages.info(request, words["paused_now"].format(capabilities=(", " if lang == "en" else "، ").join(paused)))
        return redirect(f"{reverse('settings_core:modules')}?lang={lang}")
    rows = module_settings_rows(profile, lang) if profile is not None else []
    from .setup_services import enabled_modules, module_needs, needed_by

    name, on = _module_name(profile, lang), set(enabled_modules())
    for row in rows:  # SETTINGS-DESIGN: its icon, what it needs and what leans on it
        row["icon"] = MODULE_ICONS.get(row["slug"], "modules")
        row["needs"] = [{"label": name(slug), "on": slug in on} for slug in module_needs(row["slug"])]
        row["needed_by"] = [name(slug) for slug in needed_by(row["slug"], on)]
    return render(
        request,
        "settings_core/modules.html",
        _context(
            request,
            rows=rows,
            groups=_groups(rows, lang),
            activity_name=_activity_name(profile, lang),
            setup_complete=profile is not None and profile.setup_is_complete,
            can_manage=can_manage,
        ),
    )


#: SETTINGS-DESIGN: each module's icon, the same as its place in the menu.
MODULE_ICONS = {"customers": "customers", "suppliers": "suppliers", "items_services": "items", "sales_operations": "operations",
                "purchases": "purchases", "inventory": "inventory", "cashboxes": "cashboxes", "expenses": "expenses", "reports": "reports",
                "pdf_printing": "print", "appointments_visits": "appointments", "employees_technicians": "staff", "tables_orders": "restaurant",
                "projects": "projects", "manufacturing": "manufacturing"}

#: ACT-FIT: how the modules screen groups what fits the activity.
GROUP_TITLES = {
    "ar": {"required": "أساسي لنشاطك", "suggested": "مقترح لنشاطك", "optional": "ممكن تحتاجه", "extra": "مش من أقسام نشاطك (شغال حاليًا)"},
    "en": {"required": "Core for your activity", "suggested": "Suggested for your activity", "optional": "You may need", "extra": "Not one of your activity's modules (on now)"},
}


def _groups(rows, lang):
    titles = GROUP_TITLES["en" if lang == "en" else "ar"]
    return [{"key": key, "title": titles[key], "rows": [row for row in rows if row["group"] == key]}
            for key in ("required", "suggested", "optional", "extra") if any(row["group"] == key for row in rows)]


def _module_name(profile, lang):
    """A module's name in the activity's own words (a clinic's customers are its patients)."""

    from . import activity_fit

    activity, sub_activity = (profile.activity_slug, profile.sub_activity_slug) if profile is not None else ("", "")
    return lambda slug: activity_fit.module_text(activity, sub_activity, slug, lang)[0]


def _activity_name(profile, lang):
    if profile is None or not profile.activity_slug:
        return ""
    name = catalog.activity_label(profile.activity_slug, lang)
    if profile.sub_activity_slug and catalog.is_valid_sub_activity(profile.activity_slug, profile.sub_activity_slug):
        name = f"{name} — {catalog.sub_activity_label(profile.activity_slug, profile.sub_activity_slug, lang)}"
    return name


@require_permission("settings.view_settings")
def capability_settings(request):
    """CAP-001: switch business capabilities on and off after setup."""

    profile = ClientProfile.get_active()
    lang = _lang(request)
    words = STRINGS[lang]
    can_manage = user_has_permission(request.user, "settings.manage_settings")
    if request.method == "POST":
        if not can_manage:
            raise PermissionDenied("Changing capabilities needs settings.manage_settings.")
        slug = request.POST.get("capability", "")
        enabled = request.POST.get("enabled") == "1"
        switched = []
        try:
            changed = caps.set_capability_enabled(profile, slug, enabled, user=request.user, switched_modules=switched)
        except caps.CapabilityChangeRefused:
            messages.error(request, words["setup_first"] if profile is None or not profile.setup_is_complete else words["cap_refused"])
        else:
            if changed:
                key = "cap_saved_on" if enabled else "cap_saved_off"
                messages.success(request, words[key].format(capability=caps.label(slug, lang)))
                if switched:  # SETTINGS-TRACK: the module it rides on came on with it
                    name = _module_name(profile, lang)
                    messages.info(request, words["cap_also_on"].format(modules=(", " if lang == "en" else "، ").join(name(module) for module in switched)))
                note = caps.CAPABILITIES[slug].get(f"note_{lang}")
                if note:
                    messages.warning(request, note)
        return redirect(f"{reverse('settings_core:capabilities')}?lang={lang}")
    from . import activity_fit

    rows = caps.settings_rows(profile, lang)
    joiner = ", " if lang == "en" else "، "
    for row in rows:  # SETTINGS-DESIGN: an option at work opens its own screen from its row
        name = FEATURE_LANDING.get(row["slug"])
        url = reverse(name) if name and row["state"] == "on" else ""
        row["open_url"] = url if url and _opens_for(request.user, url) else ""
        row["wake_text"] = words["wake"].format(module=joiner.join(row["paused_by"])) if row["paused_by"] else ""
    groups = caps.grouped_rows(rows, lang)
    for group in groups:
        group["on_text"] = words["group_on"].format(n=group["on"])
    return render(
        request,
        "settings_core/capabilities.html",
        _context(
            request,
            rows=rows,
            groups=groups,
            suggested_rows=[row for row in rows if row["suggested"]],
            other_rows=[row for row in rows if not row["suggested"]],
            activity_features=activity_fit.features(profile.activity_slug, profile.sub_activity_slug, lang) if profile is not None else [],
            activity_name=_activity_name(profile, lang),
            setup_complete=profile is not None and profile.setup_is_complete,
            can_manage=can_manage,
        ),
    )


@require_permission("settings.view_settings")
def currency_settings(request):
    """SETTINGS-002: the company currency, changeable until money is recorded."""

    profile = ClientProfile.get_active()
    lang = _lang(request)
    words = STRINGS[lang]
    can_manage = user_has_permission(request.user, "settings.manage_settings")
    locked = has_financial_records()
    if request.method == "POST":
        if not can_manage:
            raise PermissionDenied("Changing the currency needs settings.manage_settings.")
        code = request.POST.get("currency", "")
        try:
            changed = change_company_currency(profile, code, user=request.user)
        except CurrencyChangeRefused:
            messages.error(request, words["no_profile"] if profile is None else words["currency_locked"])
        else:
            if changed:
                messages.success(request, words["currency_saved"].format(code=code))
        return redirect(f"{reverse('settings_core:currency')}?lang={lang}")
    return render(
        request,
        "settings_core/currency.html",
        _context(
            request,
            profile=profile,
            choices=currency_choices(lang),
            locked=locked,
            can_change=can_manage and profile is not None and not locked,
        ),
    )
