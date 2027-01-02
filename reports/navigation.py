"""The one list of sections every signed-in screen can navigate to.

The dashboard and the app shell (sidebar, phone tab bar) both read it, so a
section a user cannot open — module switched off, permission not held — is
hidden the same way everywhere. Hiding is only a courtesy: each view still
enforces its own permission.
"""

from django.urls import reverse
from django.utils.module_loading import import_string

from permissions.services import user_has_permission

from settings_core.capabilities import capability_enabled
from settings_core.vocabulary import BASE as BASE_TERMS, active_vocabulary, term

# ACT-PROFILE-001: sections whose name follows the activity's own words.
NAV_TERMS = {"operations": "operations", "customers": "customers", "suppliers": "suppliers", "items": "items", "staff": "staff", "appointments": "appointments"}
TAB_TERMS = {"operations": "operations_short", "customers": "customers_short", "items": "items_short", "appointments": "appointments",
             "education": "students_short"}

# ACT-PROFILE-002: the section an activity works from comes right after the
# dashboard, in the sidebar and on the phone tab bar.
ACTIVITY_LEAD = {
    "restaurants": ("restaurant", "counter", "pos"),
    "medical": ("appointments", "medical"),
    "education": ("education", "classes", "appointments"),
    "services": ("my_day", "workorders", "appointments", "packages", "hours", "contracts"),
    "manufacturing": ("floor", "manufacturing"),  # F8 (HG-140): a production worker's own screen comes first; nobody else has it in the menu
    "contracting": ("projects", "tenders"),  # C8 (HG-126): the tenders sit right after the projects (the tab bar takes the first only)
}


def _activity():
    from entities.current import effective_activity

    return effective_activity()[0] or ""


#: ENT-002: sections that belong to one activity. While working in an entity
#: that has its own activity, the others' sections step aside (the whole-group
#: view keeps every enabled section).
ACTIVITY_OWNED = {"manufacturing": "manufacturing", "floor": "manufacturing", "projects": "contracting", "guarantees": "contracting", "tenders": "contracting", "restaurant": "restaurants", "counter": "restaurants"}


def _hidden_for_entity(key):
    from entities.current import current_entity

    entity = current_entity()
    owner = ACTIVITY_OWNED.get(key)
    return bool(owner and entity is not None and entity.activity_slug and entity.activity_slug != owner)


def _lead_first(keys, activity):
    lead = [key for key in ACTIVITY_LEAD.get(activity, ()) if key in keys]
    head = [key for key in keys if key == "dashboard"]
    return head + lead + [key for key in keys if key not in lead and key != "dashboard"]


NAV_ITEMS = (
    {"key": "dashboard", "ar": "لوحة القيادة", "en": "Dashboard", "url_name": "dashboard_snapshot", "module": None},
    {"key": "operations", "ar": "عمليات البيع", "en": "Sales operations", "url_name": "sales:list", "module": "sales_operations", "permission": "sales.view_sales_invoices"},
    # T1: quotations that become sales orders, invoiced on the ordinary invoice form.
    {"key": "quotes", "ar": "عروض الأسعار والأوامر", "en": "Quotations & orders", "url_name": "orders:list", "module": "sales_operations", "capability": "quotations",
     "permission": "sales.view_sales_invoices"},
    # T13: the online store by file — the catalogue out, the orders in as drafts.
    {"key": "store", "ar": "المتجر الأونلاين", "en": "Online store", "url_name": "onlinestore:board", "module": "sales_operations", "capability": "online_store",
     "permission": "master_data.view_master_data"},
    # T14: couriers and cash on delivery — parcels out, collected, and settled by the courier.
    {"key": "shipping", "ar": "الشحن والتحصيل", "en": "Shipping & COD", "url_name": "shipping:board", "module": "sales_operations", "capability": "shipping",
     "permission": "sales.view_sales_invoices"},
    # T8: e-receipts for till sales (B2C), chained per device and queued for 24 hours.
    {"key": "ereceipt", "ar": "الإيصال الإلكتروني", "en": "E-receipts", "url_name": "ereceipt:board", "module": "sales_operations", "capability": "e_receipt",
     "permission": "sales.view_sales_invoices"},
    # T5: promotions and coupons, filled into the line discounts on the invoice and at the till.
    {"key": "promotions", "ar": "العروض", "en": "Promotions", "url_name": "promotions:list", "module": "sales_operations", "capability": "promotions",
     "permission": "master_data.view_master_data"},
    # T6: loyalty points, earned on posted invoices and spent as a discount.
    {"key": "loyalty", "ar": "نقاط الولاء", "en": "Loyalty points", "url_name": "loyalty:home", "module": "sales_operations", "capability": "loyalty",
     "permission": "sales.view_sales_invoices"},
    # S6 (HG-071): gift cards, sold as a liability and spent as a payment.
    {"key": "giftcards", "ar": "كروت الهدايا", "en": "Gift cards", "url_name": "giftcards:list", "module": "sales_operations", "capability": "gift_cards",
     "permission": "giftcards.sell"},
    {"key": "pos", "ar": "الكاشير", "en": "Point of sale", "url_name": "sales:pos", "module": "sales_operations", "capability": "pos", "permission": "sales.create_sales_invoice"},
    {"key": "purchases", "ar": "المشتريات", "en": "Purchases", "url_name": "purchases:list", "module": "purchases", "permission": "purchases.view_purchase_invoices"},
    {"key": "inventory", "ar": "المخزون", "en": "Inventory", "url_name": "inventory:stock", "module": "inventory", "permission": "inventory.view_stock"},
    # T10: a pharmacy finds a drug by name or active ingredient, sees its alternatives in stock, and dispenses prescriptions.
    {"key": "drugs", "ar": "الأدوية والبدائل", "en": "Drugs & alternatives", "url_name": "pharmacy:lookup", "module": "inventory", "capability": "drugs",
     "permission": "master_data.view_master_data"},
    {"key": "warehouses", "ar": "المخازن", "en": "Warehouses", "url_name": "inventory:warehouses", "module": "inventory", "permission": "inventory.view_stock",
     "also": ("/master-data/locations/",)},  # R2-7: the warehouses hub; adding or editing one is still master data
    {"key": "customers", "ar": "العملاء", "en": "Customers", "url_name": "master_data:customers", "module": "customers", "permission": "master_data.view_master_data",
     "allow": "reports.navigation.sees_customers"},
    {"key": "suppliers", "ar": "الموردون", "en": "Suppliers", "url_name": "master_data:suppliers", "module": "suppliers", "permission": "master_data.view_suppliers"},
    {"key": "items", "ar": "الأصناف والخدمات", "en": "Items & services", "url_name": "master_data:items", "module": "items_services",
     "permission": "master_data.view_master_data"},  # HG-048: a waiter or site engineer does not hold it
    {"key": "cashboxes", "ar": "الخزن", "en": "Cashboxes", "url_name": "cashboxes:list", "module": "cashboxes", "permission": "cashboxes.view_cashboxes"},
    # T3: bank accounts and matching their statements.
    {"key": "banks", "ar": "البنوك", "en": "Banks", "url_name": "banking:list", "module": "cashboxes", "permission": "cashboxes.view_finance"},
    # T4: cheques received and issued, and what falls due.
    {"key": "cheques", "ar": "الشيكات", "en": "Cheques", "url_name": "cheques:register", "module": "cashboxes",
     "permission": ("cashboxes.view_finance", "sales.receive_customer_payment", "purchases.pay_supplier")},
    # C4 (HG-123): letters of guarantee and their renewal dates, with the projects module (owner question 11's managers).
    {"key": "guarantees", "ar": "خطابات الضمان", "en": "Letters of guarantee", "url_name": "guarantees:list", "module": "projects",
     "permission": ("cashboxes.manage_cashboxes", "sales.create_sales_invoice")},
    # Manufacturing F8 (HG-140): the production worker's floor screen, in the menu only of someone whose work is the floor
    # (``allow``: a supervisor, who holds inventory.adjust_stock, reaches it from the orders board and keeps their menu).
    {"key": "floor", "ar": "شغلي", "en": "My work", "url_name": "manufacturing:floor", "module": "manufacturing", "permission": "manufacturing.record_stage",
     "allow": "manufacturing.floor.in_menu"},
    {"key": "manufacturing", "ar": "التصنيع", "en": "Manufacturing", "url_name": "manufacturing:home", "module": "manufacturing", "permission": "inventory.view_stock"},
    {"key": "projects", "ar": "المشاريع", "en": "Projects", "url_name": "projects:list", "module": "projects",
     "permission": ("sales.view_sales_invoices", "projects.view_projects")},
    # C8 (HG-126): the tender study, for the project office (the site engineer does not open it).
    {"key": "tenders", "ar": "العطاءات", "en": "Tenders", "url_name": "tenders:list", "module": "projects", "permission": "sales.create_sales_invoice"},
    {"key": "restaurant", "ar": "الطاولات", "en": "Tables", "url_name": "restaurant:board", "module": "tables_orders",
     "permission": ("sales.view_sales_invoices", "restaurant.take_orders")},
    # R-COUNTER-001: «كاشير سريع», the counter's fast screen, next to the tables (anyone who takes orders: a cashier or a waiter).
    {"key": "counter", "ar": "كاشير سريع", "en": "Quick cashier", "url_name": "restaurant:counter", "module": "tables_orders",
     "permission": ("sales.create_sales_invoice", "restaurant.take_orders")},
    {"key": "education", "ar": "الطلاب والمجموعات", "en": "Students & groups", "url_name": "education:students", "module": "customers", "activity": "education",
     "permission": "master_data.view_master_data"},
    # EDU-002: a teacher without the school's records still reaches the attendance of their own groups.
    {"key": "classes", "ar": "حصص مجموعاتي", "en": "My classes", "url_name": "education:today", "module": "customers", "activity": "education",
     "allow": "education.attendance.teaches_only"},
    # SVC-001: a workshop works from its work orders (a technician who has orders sees them too).
    {"key": "workorders", "ar": "أوامر الشغل", "en": "Work orders", "url_name": "workorders:list", "module": "sales_operations", "activity": "services",
     "allow": "workorders.services.sees_work_orders"},
    # S9: a technician who does not run the counter lands on their own jobs of the day.
    {"key": "my_day", "ar": "شغلي النهارده", "en": "My jobs today", "url_name": "staff:my_day", "module": "employees_technicians", "activity": "services",
     "allow": "staff.myday.sees_my_day"},
    {"key": "medical", "ar": "الملفات الطبية", "en": "Patient files", "url_name": "medical:patients", "module": "customers", "activity": "medical", "allow": "medical.services.can_view"},
    {"key": "appointments", "ar": "المواعيد", "en": "Appointments", "url_name": "appointments:agenda", "module": "appointments_visits", "permission": "sales.view_sales_invoices"},
    # MED-007: reception's waiting list, for clinics and medical centres.
    {"key": "queue", "ar": "قائمة الانتظار", "en": "Waiting list", "url_name": "medical:queue", "module": "appointments_visits", "activity": "medical",
     "allow": "medical.queue.can_use"},
    # M8 (HG-088): the bed board, where the business switched «الإقامة والأسرّة» on.
    {"key": "beds", "ar": "الأسرّة", "en": "Beds", "url_name": "medical:beds", "module": "customers", "activity": "medical", "capability": "inpatient",
     "allow": "medical.inpatient.can_see_board"},
    {"key": "contracts", "ar": "عقود الخدمة", "en": "Service contracts", "url_name": "agreements:list", "module": None, "allow": "agreements.services.can_view"},
    {"key": "packages", "ar": "باكدجات الجلسات", "en": "Session packages", "url_name": "agreements:packages", "module": None, "allow": "agreements.packages.can_view"},
    {"key": "hours", "ar": "ساعات العمل", "en": "Hours worked", "url_name": "agreements:hours", "module": None, "allow": "agreements.hours.can_view"},
    # T9: the day's messages to customers (amounts due, instalments, appointments, refills), sent through WhatsApp.
    {"key": "messages", "ar": "رسائل العملاء", "en": "Customer messages", "url_name": "messaging:outbox", "module": "customers",
     "allow": "reports.navigation.sees_customers"},
    {"key": "staff", "ar": "الموظفون", "en": "Employees", "url_name": "staff:list", "module": "employees_technicians", "allow": "reports.navigation.sees_staff"},
    # T11: who came in today, the month's sheet and leave; and each employee's own check-in button.
    {"key": "attendance", "ar": "الحضور والإجازات", "en": "Attendance & leave", "url_name": "attendance:today", "module": "employees_technicians",
     "allow": "reports.navigation.sees_staff"},
    {"key": "my_attendance", "ar": "حضوري وانصرافي", "en": "My attendance", "url_name": "attendance:me", "module": "employees_technicians",
     "allow": "reports.navigation.checks_in_only"},
    # T12: the month's payroll — salaries, insurance and income tax, posted as debts and paid from a cashbox.
    {"key": "payroll", "ar": "المرتبات", "en": "Payroll", "url_name": "payroll:list", "module": "employees_technicians", "permission": "cashboxes.view_expenses"},
    # HG-155: which project each employee is on, one click from the menu (it was a button inside the payroll screen only).
    {"key": "payroll_projects", "ar": "الموظفين على المشاريع", "en": "Employees on projects", "url_name": "payroll:assignments", "module": "employees_technicians",
     "permission": "cashboxes.view_expenses"},
    {"key": "expenses", "ar": "المصروفات", "en": "Expenses", "url_name": "expenses:list", "module": "expenses", "permission": "cashboxes.view_expenses"},
    # CUSTOMER-006: a role that may record expenses but not open the register (a site keeper) still needs a way in to the entry form.
    {"key": "expense_entry", "ar": "تسجيل مصروف", "en": "Record an expense", "url_name": "expenses:create", "module": "expenses",
     "allow": "expenses.custody.records_without_register"},
    # HG-146: the shareholders and their withdrawals, the owner and the accountant.
    {"key": "shareholders", "ar": "المساهمين", "en": "Shareholders", "url_name": "shareholders:index", "module": "cashboxes", "allow": "shareholders.services.can_manage"},
    # R2: features switched on in Settings -> Features get their own place in the menu.
    {"key": "taxes", "ar": "الضرائب", "en": "Taxes", "url_name": "taxes:settings", "module": None, "capability": "vat", "permission": "master_data.view_master_data",
     "allow": "reports.navigation.sees_staff"},
    {"key": "einvoice", "ar": "الفاتورة الإلكترونية", "en": "E-invoicing", "url_name": "einvoice:issuer", "module": None, "capability": "e_invoice", "permission": "settings.view_settings"},
    {"key": "assets", "ar": "الأصول والإهلاك", "en": "Assets & depreciation", "url_name": "fixed_assets:list", "module": None, "capability": "fixed_assets", "permission": "cashboxes.view_expenses"},
    {"key": "reports", "ar": "التقارير", "en": "Reports", "url_name": "report_hub", "module": "reports"},
    {"key": "ledger", "ar": "الحسابات العامة", "en": "Accounting", "url_name": "ledger:summary", "module": None, "permission": "accounting.view_ledger"},
    {"key": "closing", "ar": "إقفال الفترات", "en": "Period closing", "url_name": "closing:list", "module": None, "permission": "closing.run_closing"},
    {"key": "profile", "ar": "ملفي", "en": "My profile", "url_name": "accounts:profile", "module": None},
    {"key": "settings", "ar": "الإعدادات", "en": "Settings", "url_name": "settings_core:overview", "module": None, "permission": "settings.view_settings"},
    # One door to the master-data hub (customers, suppliers, items, warehouses, cashboxes): it had no place in the menu,
    # so a cashbox's edit page was only reachable by luck. The hub lists only what this user may open.
    {"key": "master_data", "ar": "البيانات الأساسية", "en": "Master data", "url_name": "master_data:hub", "module": None,
     "permission": "master_data.view_master_data"},
)

# UX Wave 1: the sidebar and the phone's «المزيد» drawer show the sections in groups, in this order. Grouping is only
# presentation: which sections a user sees is decided by nav_items' filters above, exactly as before. The dashboard and
# the activity's own lead sections (ACTIVITY_LEAD) stay on top, outside any group. Niche, switch-on modules wait in a
# final «إضافات» group.
NAV_GROUPS = (
    {"key": "sales", "ar": "البيع", "en": "Sales",
     "keys": ("pos", "operations", "quotes", "restaurant", "counter", "workorders", "appointments", "queue", "beds", "projects", "tenders", "contracts", "packages", "hours")},
    {"key": "stock", "ar": "المخزون", "en": "Stock",
     "keys": ("items", "inventory", "warehouses", "purchases", "suppliers", "drugs", "floor", "manufacturing")},
    {"key": "people", "ar": "الناس", "en": "People",
     "keys": ("customers", "education", "classes", "medical", "messages", "staff", "attendance", "my_attendance", "my_day")},
    {"key": "money", "ar": "الفلوس", "en": "Money",
     "keys": ("cashboxes", "expenses", "expense_entry", "shareholders", "banks", "cheques", "guarantees", "payroll", "payroll_projects", "assets", "taxes", "ledger", "closing")},
    {"key": "reports", "ar": "التقارير", "en": "Reports", "keys": ("reports",)},
    {"key": "settings", "ar": "الإعدادات", "en": "Settings", "keys": ("master_data", "settings", "profile")},
    {"key": "extras", "ar": "إضافات", "en": "Add-ons",
     "keys": ("store", "shipping", "ereceipt", "einvoice", "promotions", "loyalty", "giftcards")},
)
NAV_GROUP_OF = {key: group["key"] for group in NAV_GROUPS for key in group["keys"]}
TOP_GROUP = "top"  # the dashboard and the activity's lead sections: no heading


def _grouped(keys, activity):
    """The order the sidebar shows: the dashboard and the activity's lead sections, then each group in NAV_GROUPS order."""

    lead = ACTIVITY_LEAD.get(activity, ())
    top = _lead_first([key for key in keys if key == "dashboard" or key in lead], activity)
    rest = set(keys) - set(top)
    order = list(top)
    for group in NAV_GROUPS:
        order += [key for key in group["keys"] if key in rest]
    order += [key for key in keys if key not in order]  # a section added without a group still shows, last
    return order, set(top)


#: UX Wave 1: the shortcuts people reach for most. The phone drawer's «الأكثر استخداماً» row and the dashboard's
#: quick-actions row read them through shortcut_actions(), gated like the dashboard's quick actions (module, permission,
#: never a door into a switched-off module); the till also needs its own section in this user's menu.
SHORTCUTS = {
    "pos": {"ar": "الكاشير", "en": "Point of sale", "dash_ar": "بيع من الكاشير", "dash_en": "Sell at the till", "url_name": "sales:pos",
            "icon": "pos", "section": "pos"},
    "new_sale": {"ar": "فاتورة جديدة", "en": "New invoice", "url_name": "sales:create", "icon": "operations", "module": "sales_operations",
                 "permission": "sales.create_sales_invoice"},
    "collect": {"ar": "تحصيل", "en": "Collect", "url_name": "sales:payment_create", "icon": "cashboxes", "module": "customers",
                "permission": "sales.receive_customer_payment"},
    "new_item": {"ar": "صنف جديد", "en": "New item", "url_name": "master_data:item_create", "icon": "items", "module": "items_services",
                 "permission": "master_data.manage_items"},
    # CUSTOMER-006: only for a user who may record but not open the register: everyone else already has «المصروفات» in the menu, so their row is unchanged.
    "new_expense": {"ar": "تسجيل مصروف", "en": "Record an expense", "url_name": "expenses:create", "icon": "expenses", "module": "expenses",
                    "allow": "expenses.custody.records_without_register"},
    "new_purchase": {"ar": "فاتورة شراء", "en": "Purchase invoice", "url_name": "purchases:create", "icon": "purchases", "module": "purchases",
                     "permission": "purchases.create_purchase_invoice"},
    # WATCH1B (CL-09): a clinic's two daily jobs. Booking opens the agenda at its new-booking form (the same permission and module as the
    # form); a visit needs a patient, so it opens the patient list, where every file has «+ كشف جديد» (only for those who may record one).
    # Neither hides the «ابدأ من هنا» row that leads to the same screen (dedupe False): the agenda stays listed there.
    "new_booking": {"ar": "حجز جديد", "en": "New booking", "url_name": "appointments:agenda", "fragment": "#new-appointment", "icon": "appointments",
                    "module": "appointments_visits", "section": "appointments", "permission": "sales.create_sales_invoice", "dedupe": False},
    "new_visit": {"ar": "سجّل كشف", "en": "Record a visit", "url_name": "medical:patients", "icon": "medical", "module": "customers",
                  "section": "medical", "allow": "medical.services.can_write", "dedupe": False},
}
#: The activity's words for a shortcut (a school's «كورس جديد», a clinic's «تحصيل من مريض»), read through term() as the
#: dashboard's quick actions read QUICK_ACTION_TERMS, so «ابدأ من هنا» and these rows say the same thing. Only an activity
#: that has its own word changes a chip: otherwise it keeps its short label («تحصيل», not the base «تحصيل من عميل»).
SHORTCUT_TERMS = {"new_sale": "new_sale", "collect": "collect", "new_item": "new_item"}
DRAWER_SHORTCUTS = ("pos", "new_sale", "collect", "new_item")
DASHBOARD_SHORTCUTS = ("pos", "collect", "new_item", "new_purchase", "new_expense")
#: WATCH1B (CL-09): what an activity does all day leads its row; the shop's chips follow unchanged. A lab books but records no visit.
ACTIVITY_DASHBOARD_SHORTCUTS = {"medical": ("new_booking", "new_visit")}


def dashboard_shortcut_keys(activity, sub_activity=""):
    lead = ACTIVITY_DASHBOARD_SHORTCUTS.get(activity, ())
    if activity == "medical" and sub_activity == "lab":
        lead = ("new_booking",)
    return lead + DASHBOARD_SHORTCUTS


def shortcut_actions(user, lang, modules, sections, keys=DRAWER_SHORTCUTS, dashboard=False):
    from settings_core.module_gate import closed_module

    words = active_vocabulary()
    rows = []
    for key in keys:
        spec = SHORTCUTS[key]
        if spec.get("section") and spec["section"] not in sections:
            continue
        if spec.get("module") and spec["module"] not in modules:
            continue
        if spec.get("permission") and not user_has_permission(user, spec["permission"]):
            continue
        if spec.get("allow") and not import_string(spec["allow"])(user):
            continue
        url = reverse(spec["url_name"])
        if closed_module(url) is not None:
            continue
        label = spec.get(f"dash_{lang}", spec[lang]) if dashboard else spec[lang]
        if key in SHORTCUT_TERMS:
            word = term(SHORTCUT_TERMS[key], lang, words)
            if word != BASE_TERMS[SHORTCUT_TERMS[key]]["en" if lang == "en" else "ar"]:  # this activity has its own word
                label = word
        rows.append({"key": key, "label": label, "url": url, "url_name": spec["url_name"], "icon": spec["icon"], "fragment": spec.get("fragment", ""),
                     "dedupe": spec.get("dedupe", True)})
    return rows


# The phone tab bar has room for four short labels plus "More"; these are the
# sections a counter clerk reaches for first, in order. Whatever a user cannot
# see is skipped and the next one moves up.
TAB_PRIORITY = ("dashboard", "floor", "operations", "inventory", "customers", "purchases", "items", "cashboxes", "reports")
TAB_COUNT = 4
TAB_LABELS = {
    "dashboard": {"ar": "الرئيسية", "en": "Home"},
    "operations": {"ar": "البيع", "en": "Sales"},
    "pos": {"ar": "الكاشير", "en": "POS"},
    "purchases": {"ar": "الشراء", "en": "Purchases"},
    "inventory": {"ar": "المخزون", "en": "Stock"},
    "customers": {"ar": "العملاء", "en": "Customers"},
    "items": {"ar": "الأصناف", "en": "Items"},
    "cashboxes": {"ar": "الخزن", "en": "Cash"},  # UX Wave 2 glossary: «الخزن» everywhere
    "expenses": {"ar": "المصروفات", "en": "Expenses"},
    "reports": {"ar": "التقارير", "en": "Reports"},
    "restaurant": {"ar": "الطاولات", "en": "Tables"},
    "counter": {"ar": "كاشير سريع", "en": "Quick"},
    "manufacturing": {"ar": "التصنيع", "en": "Production"},
    "floor": {"ar": "شغلي", "en": "My work"},
    "projects": {"ar": "المشاريع", "en": "Projects"},
    "medical": {"ar": "الملفات", "en": "Files"},
    "education": {"ar": "الطلاب", "en": "Students"},
    "classes": {"ar": "حصصي", "en": "Classes"},
    "workorders": {"ar": "الأوامر", "en": "Orders"},
    "my_day": {"ar": "شغلي", "en": "My jobs"},
    "quotes": {"ar": "العروض", "en": "Quotes"},
    "store": {"ar": "المتجر", "en": "Store"},
    "shipping": {"ar": "الشحن", "en": "Shipping"},
    "ereceipt": {"ar": "الإيصالات", "en": "Receipts"},
    "promotions": {"ar": "الخصومات", "en": "Promos"},
    "loyalty": {"ar": "النقاط", "en": "Points"},
    "giftcards": {"ar": "الكروت", "en": "Gift cards"},
    "drugs": {"ar": "الأدوية", "en": "Drugs"},
    "attendance": {"ar": "الحضور", "en": "Attendance"},
    "messages": {"ar": "الرسائل", "en": "Messages"},
    "my_attendance": {"ar": "حضوري", "en": "Check in"},
    "payroll": {"ar": "المرتبات", "en": "Payroll"},
    "banks": {"ar": "البنوك", "en": "Banks"},
    "cheques": {"ar": "الشيكات", "en": "Cheques"},
    "guarantees": {"ar": "الضمانات", "en": "Guarantees"},
    "tenders": {"ar": "العطاءات", "en": "Tenders"},
    "contracts": {"ar": "العقود", "en": "Contracts"},
    "packages": {"ar": "الباكدجات", "en": "Packages"},
    "hours": {"ar": "الساعات", "en": "Hours"},
}

SHELL_WORDS = {
    "ar": {
        "main_nav": "التنقل الرئيسي",
        "menu": "القائمة",
        "close_menu": "إغلاق القائمة",
        "more": "المزيد",
        "skip": "انتقل إلى المحتوى",
        "logout": "تسجيل الخروج",
        "language": "English",
        "home": "حِسبة — لوحة القيادة",
        "collapse": "طي القائمة",
        "expand": "توسيع القائمة",
        "language_short": "EN",
        "search": "بحث",
        "search_placeholder": "بحث… ( / )",
        "shortcuts": "الأكثر استخداماً",
        "install": "نزّل أيقونة حسبة",
        "install_hint": "من زرار المشاركة ⬆️ اختار \"إضافة إلى الشاشة الرئيسية\"",
    },
    "en": {
        "main_nav": "Main navigation",
        "menu": "Menu",
        "close_menu": "Close menu",
        "more": "More",
        "skip": "Skip to content",
        "logout": "Log out",
        "language": "العربية",
        "home": "Hesba — Dashboard",
        "collapse": "Collapse menu",
        "expand": "Expand menu",
        "language_short": "ع",
        "search": "Search",
        "search_placeholder": "Search… ( / )",
        "shortcuts": "Most used",
        "install": "Install Hesba icon",
        "install_hint": "Tap the Share button ⬆️ then choose \"Add to Home Screen\"",
    },
}


#: AUDIT-2: who works with customers (patients, students...) and who sees the
#: staff list. A stock keeper never needs the customer list, and in a clinic or
#: a school that list is patients and students; a cashier or stock keeper never
#: needs the staff list. The same office audience sees the tax settings.
CUSTOMER_AUDIENCE = ("sales.view_sales_invoices", "sales.receive_customer_payment", "reports.view_customer_report")
STAFF_AUDIENCE = ("settings.view_settings", "accounting.view_ledger")


def sees_customers(user):
    return any(user_has_permission(user, code) for code in CUSTOMER_AUDIENCE)


def sees_staff(user):
    return any(user_has_permission(user, code) for code in STAFF_AUDIENCE)


def checks_in_only(user):
    """T11: an employee who does not manage the team gets "my attendance" in the menu (managers reach it from the attendance tabs)."""

    from attendance.services import is_linked_employee

    return not sees_staff(user) and is_linked_employee(user)


def nav_items(user, lang, modules):
    from expenses.custody import fence_of

    words = active_vocabulary()
    items = []
    from attendance.only import is_attendance_only

    fenced = fence_of(user) is not None  # a custody user's menu is the expenses register alone (expenses.custody)
    clock_only = is_attendance_only(user)  # HG-157: the «حضور وانصراف فقط» role's menu is «حضوري وانصرافي» alone
    for item in NAV_ITEMS:
        if fenced and item["key"] != "expenses":
            continue
        if clock_only and item["key"] != "my_attendance":
            continue
        if item["module"] is not None and item["module"] not in modules:
            continue
        if _hidden_for_entity(item["key"]):
            continue
        if item.get("capability") and not capability_enabled(item["capability"]):
            continue
        permission = item.get("permission")
        # A tuple is any one of them (HG-048: the floor for a waiter, the projects for a site engineer).
        if permission and not any(user_has_permission(user, code) for code in ((permission,) if isinstance(permission, str) else permission)):
            continue
        if item.get("activity") and item["activity"] != _activity():
            continue
        if item.get("allow") and not import_string(item["allow"])(user):
            continue
        label = term(NAV_TERMS[item["key"]], lang, words) if item["key"] in NAV_TERMS else item[lang]
        items.append({"key": item["key"], "label": label, "url_name": item["url_name"], "also": item.get("also", ()),
                      "group": NAV_GROUP_OF.get(item["key"], "extras")})
    order, top = _grouped([item["key"] for item in items], _activity())
    for item in items:
        if item["key"] in top:
            item["group"] = TOP_GROUP
    position = {key: index for index, key in enumerate(order)}
    return sorted(items, key=lambda item: position[item["key"]])


def current_key(items, path):
    """The section the page at `path` belongs to: the longest matching URL prefix.

    /sales/12/ belongs to sales, /master-data/items/new/ to items. A page outside
    every section marks nothing; the master-data hub's own pages (a cashbox's edit page, say) mark «البيانات الأساسية».
    """

    best, best_len = None, 0
    for item in items:
        for prefix in (item["url"], *item.get("also", ())):
            if path.startswith(prefix) and len(prefix) > best_len:
                best, best_len = item["key"], len(prefix)
    return best


#: UX Wave 4: the tab that sells; on the phone tab bar it is the raised teal circle in the middle.
SELL_TABS = ("operations", "pos")


def tab_bar(tabs):
    """The phone tab bar's display order. ``tabs`` keeps its priority order (the sidebar and the tests read it);
    here the selling tab moves to the middle of the five slots (four tabs and «المزيد») and is marked ``raised``.
    The markup follows this order, so reading and keyboard order match what the eye sees. Without a selling tab,
    or with too few tabs to have a middle, the bar is the plain list."""
    bar = [dict(tab, raised=False) for tab in tabs]
    sell = next((i for i, tab in enumerate(bar) if tab["key"] in SELL_TABS), None)
    if sell is None or len(bar) < 3:
        return bar
    middle = (len(bar) + 1) // 2  # slots = tabs + «المزيد»; with four tabs the third slot
    tab = bar.pop(sell)
    bar.insert(middle, dict(tab, raised=True))
    return bar


def display_name(user):
    profile = getattr(user, "hesba_profile", None)
    if profile is not None and profile.display_name:
        return profile.display_name
    return user.get_short_name() or user.get_username()


def app_shell(user, lang, modules, path):
    items = [dict(item, url=reverse(item["url_name"])) for item in nav_items(user, lang, modules)]
    current = current_key(items, path)
    for item in items:
        item["current"] = item["key"] == current

    by_key = {item["key"]: item for item in items}
    words = active_vocabulary()
    lead = [key for key in ACTIVITY_LEAD.get(_activity(), ()) if key in by_key][:1]
    priority = ["dashboard"] + lead + [key for key in TAB_PRIORITY if key not in lead and key != "dashboard"]
    tabs = [dict(by_key[key], label=term(TAB_TERMS[key], lang, words) if key in TAB_TERMS else TAB_LABELS[key][lang])
            for key in priority if key in by_key][:TAB_COUNT]
    tab_keys = {tab["key"] for tab in tabs}
    # UX Wave 1: the till is selling, so on the tab bar it lights «البيع» (the sidebar still marks «الكاشير»).
    tab_current = "operations" if current == "pos" and "pos" not in tab_keys and "operations" in tab_keys else current
    for tab in tabs:
        tab["current"] = tab["key"] == tab_current
    groups = []
    for item in items:
        if not groups or groups[-1]["key"] != item["group"]:
            spec = next((group for group in NAV_GROUPS if group["key"] == item["group"]), None)
            groups.append({"key": item["group"], "label": spec[lang] if spec else "", "items": []})
        groups[-1]["items"].append(item)
    return {
        "items": items,
        "groups": groups,
        "tabs": tabs,
        "tab_bar": tab_bar(tabs),
        "shortcuts": shortcut_actions(user, lang, modules, set(by_key)),
        # "More" lights up when the current page lives behind it.
        "more_current": tab_current is not None and tab_current not in tab_keys,
        "words": SHELL_WORDS[lang],
        "user_name": display_name(user),
    }
