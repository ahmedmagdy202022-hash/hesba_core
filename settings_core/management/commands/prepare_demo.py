"""DEMO-001: turn an empty database into a showcase shop, once.

Only runs when DEMO_MODE is on. Creates the client and the demo logins
(owner, manager, cashier, stock keeper, accountant), finishes setup as a
retail shop with every module on, posts sample trade through the real
services (seed_demo_business), and adds what that kind of business also
uses: tables, appointments, patient files, projects, production orders or
expiry dates (R2-5). Names and prices follow the chosen activity
(reports.demo_catalogs).

Running it again on a filled database only tops up today's trade
(seed_demo_business does that idempotently), so the "today" cards are never
all zero the day after the demo was prepared.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management import call_command
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone


class Command(BaseCommand):
    help = "Fill an empty demo database with a sample shop (DEMO_MODE only)."

    def handle(self, *args, **options):
        if not settings.DEMO_MODE:
            raise CommandError("prepare_demo only runs with DEMO_MODE=True; it writes sample data and known passwords.")
        from settings_core.models import ClientProfile

        if ClientProfile.get_active() is not None:
            # DEMO-FIRST-RUN: the owner's shift is dated today too (a shift from deploy day is closed at its expected
            # cash, nothing posted), before today's trade goes into it.
            from config.demo_templates import top_up_current_db

            top_up_current_db()
            from settings_core.setup_services import usable_modules

            self._fit_users(set(usable_modules()))  # Codex #233: a demo made before F26 loses its waiter too
            self.stdout.write("Demo data already present; today's trade topped up.")
            return
        password = settings.DEMO_PASSWORD
        call_command("bootstrap_client", display_name="حِسبة للتجارة (تجريبي)", client_code="DEMO", password=password, verbosity=0)
        from settings_core import setup_catalog as catalog
        from settings_core.setup_services import complete_setup

        profile = ClientProfile.get_active()
        # The ready-made shop also shows employees and reps (FEEDBACK-R1 ties reps to that module).
        from settings_core import capabilities as caps

        # DEMO-NEW: the showcase shop also has the market-parity features on, each with its own sample.
        # DEMO-CAPS: quotations and the e-invoice / e-receipt are off by default for a retail shop; the demo turns them on
        # so testers see them. Demo-only: the setup wizard and real installs keep the preset.
        # AI demo (HG-078 dev. 7): the three AI features too, on the mock (no key, no call out), labelled as samples.
        from settings_core.demo_ai import CAPABILITIES as AI_CAPABILITIES

        showcase = tuple(dict.fromkeys(caps.default_selection("commercial", "retail") + (
            "promotions", "loyalty", "shipping", "online_store", "quotations", "e_invoice", "e_receipt") + AI_CAPABILITIES))
        complete_setup(profile, "commercial", "retail", ",".join(catalog.default_modules("commercial") + ("employees_technicians",)),
                       capabilities_raw=",".join(showcase))
        call_command("seed_demo_users", password=password, force=True, verbosity=0)
        self._history()
        call_command("seed_demo_business", username="owner", force=True, verbosity=0)
        self._spread_sale_times()
        self._extras()
        # DEMO-FIRST-RUN: the dashboard greets a person, and the owner's till works on the first tap.
        from config.demo_templates import name_the_demo_owner, open_owner_shift

        name_the_demo_owner("commercial", "retail")
        open_owner_shift()
        self.stdout.write(self.style.SUCCESS(f"Demo shop ready. Sign in as owner / {password}"))

    #: (days ago, customer index, ((item index, quantity), ...), share paid now)
    #: A month of uneven trade so the charts, weekdays and peak hours have a
    #: shape. Item 5 is never touched: it must stay out of stock for the alert.
    HISTORY_SALES = (
        (27, 0, ((0, 2),), 1), (26, 3, ((1, 1), (2, 2)), 1), (24, 1, ((3, 1),), 0.5),
        (23, 0, ((2, 3),), 1), (21, 3, ((0, 3), (1, 2)), 0.5), (20, 0, ((2, 2),), 1),
        (19, 1, ((0, 1), (3, 1)), 1), (17, 3, ((1, 3),), 0), (16, 0, ((2, 4),), 1),
        (14, 0, ((0, 2), (2, 1)), 1), (13, 3, ((3, 2),), 0.5), (12, 1, ((1, 1),), 1),
        (10, 0, ((0, 4),), 1), (9, 3, ((2, 5), (1, 1)), 0.5), (7, 0, ((3, 1),), 1),
        (6, 1, ((0, 2), (2, 2)), 1), (5, 3, ((1, 2),), 0), (3, 0, ((2, 3),), 1),
        (1, 3, ((0, 3), (3, 1)), 0.5),
    )

    def _history(self):
        """Sales across the last four weeks, through the real posting services."""

        from django.contrib.auth import get_user_model

        from reports.management.commands.seed_demo_business import Command as Seed

        seed = Seed()
        owner = get_user_model().objects.get(username="owner")
        master = seed._seed_master_data()
        self._kitchen(master, owner)
        today = timezone.localdate()
        self._date_openings(today - timedelta(days=30))
        need = {}
        for _, _, lines, _ in self.HISTORY_SALES:
            for index, quantity in lines:
                need[index] = need.get(index, 0) + quantity
        seed.stock_in(master, "DEMO-PI-HIST", today - timedelta(days=29), master["suppliers"][0], sorted(need.items()), Decimal("0.00"), owner)
        for n, (days_ago, customer, lines, share) in enumerate(self.HISTORY_SALES, start=1):
            seed.sell(master, f"DEMO-SH-{n:03d}", today - timedelta(days=days_ago), customer, lines, owner, share=share)
        self._walk_ins(seed, master, owner, today)

    #: DEMO-SCALE: the sample month's walk-in trade is bought a week at a time, from the suppliers in turn, most of it paid.
    WEEK_STARTS = (29, 22, 15, 8)

    def _walk_ins(self, seed, master, owner, today):
        """DEMO-SCALE (Ahmed, 26 Oct: «الارقام ... قليله جدا كقيمة»): the till's own trade across the month, sized for the
        business (reports.demo_catalogs.TRADE): each week's baskets bought at the week's start, then sold day by day to
        the walk-in customer through the real posting services."""

        from reports.demo_catalogs import walk_in_baskets

        for n, start in enumerate(self.WEEK_STARTS):
            end = self.WEEK_STARTS[n + 1] if n + 1 < len(self.WEEK_STARTS) else 0
            days = [(back, walk_in_baskets(master["catalog"], today - timedelta(days=back))) for back in range(start, end, -1)]
            need = seed.walk_in_need([basket for _, baskets in days for basket in baskets])
            if not need:
                continue
            seed.stock_in(master, f"DEMO-PI-WK{n + 1}", today - timedelta(days=start), master["suppliers"][n % 2], sorted(need.items()),
                          None, owner, scale=False, paid_share="0.7")
            for back, baskets in days:
                day = today - timedelta(days=back)
                # A kitchen cooks the day's plates in one run per dish, not one run per order.
                seed._cook(master, [(master["items"][index], Decimal(quantity)) for index, quantity in seed.walk_in_need(baskets).items()], day, owner)
                for number, basket in enumerate(baskets, start=1):
                    seed.sell_walk_in(master, f"DEMO-WI-{day:%Y%m%d}-{number:02d}", day, basket, owner)

    @staticmethod
    def _dishes(master):
        """The menu's dishes (made to order, not bought), in catalog order."""

        return [item for item, product in zip(master["items"], master["catalog"].items) if not product.stock][:3]

    def _kitchen(self, master, owner):
        """W16: a restaurant demo's dishes are made in the kitchen (RESTO-004, HG-044 C1).

        Before anything is sold, each dish gets its ingredients and is switched to "made in the kitchen", so every
        plate sold in the sample month is cooked from stock through the manufacturing engine. The dashboard's margin
        is then the dish-costing screen's, not 98% from dishes that cost nothing."""

        from restaurant import insights, kitchen

        raw = master["raw"]
        if not (master["catalog"].key.startswith("restaurants.") and raw):
            return
        for n, dish in enumerate(self._dishes(master)):
            if kitchen.is_kitchen_made(dish):
                continue
            lines = [(raw[n % len(raw)], "0.250")]
            if raw[-1].pk != raw[n % len(raw)].pk:
                lines.append((raw[-1], "0.100"))
            insights.save_ingredients(dish, lines, owner)
            kitchen.make_in_kitchen(dish, owner)
            dish.refresh_from_db(fields=["is_stock_tracked"])  # switched in place: nothing has sold it yet

    @staticmethod
    def _date_openings(day):
        """UI-TRACK F28: the opening balances count from before the month of history, not from today.

        The general ledger dates an opening balance on the day its record was made; the demo makes
        its records today and then backfills four weeks of trade, so the cash ledger used to start
        in the red. The sample records are dated a day before the first sample document instead.
        """

        from datetime import datetime, time

        from cashboxes.models import Cashbox
        from master_data.models import Customer, Supplier

        moment = timezone.make_aware(datetime.combine(day, time(9, 0)))
        for model in (Cashbox, Customer, Supplier):
            model.objects.filter(created_at__gt=moment).update(created_at=moment)

    def _spread_sale_times(self):
        """Past invoices were all created this second; give them shop hours so
        the peak-hours chart shows a working day instead of one bar at "now"."""

        from sales.models import SalesInvoice

        today = timezone.localdate()
        hours = (10, 12, 13, 19, 20, 18, 11, 21, 17, 14, 19, 20)
        for n, invoice in enumerate(SalesInvoice.objects.filter(invoice_date__lt=today).order_by("pk")):
            stamp = timezone.make_aware(datetime.combine(invoice.invoice_date, time(hours[n % len(hours)], (n * 17) % 60)))
            SalesInvoice.objects.filter(pk=invoice.pk).update(created_at=stamp)

    def _extras(self):
        """What this kind of business also shows, beyond buying and selling (R2-5):
        tables for a restaurant, appointments and patient files for a clinic,
        projects for a builder, production orders for a factory, expiry dates
        for a pharmacy."""

        from django.contrib.auth import get_user_model

        from reports.demo_catalogs import active_catalog
        from reports.management.commands.seed_demo_business import Command as Seed
        from staff.services import save_employee

        from batches.services import batches_enabled
        from settings_core.setup_services import usable_modules

        owner = get_user_model().objects.get(username="owner")
        catalog = active_catalog()
        master = Seed()._seed_master_data(catalog)
        # DEMO-FIT: an extra whose module (or option) was switched off in setup is left out.
        modules = set(usable_modules())
        extras = {extra for extra in catalog.extras if self.EXTRA_MODULES.get(extra, "") in modules | {""}}
        if not (batches_enabled() and "inventory" in modules):
            extras.discard("batches")
        if "tables" in extras:
            from restaurant import services as tables

            for name in ("1", "2", "3", "4", "5", "6"):
                tables.save_table({"name": name, "seats": 4}, owner)
            self._floor(master, catalog, owner)
        staff = None
        if extras & {"appointments", "patients", "orders", "projects", "workorders"}:
            staff = save_employee({"name": catalog.staff[0], "title": catalog.staff[1], "commission_percent": "10"}, owner)
        if "appointments" in extras and not self._is_education():
            self._appointments(master, staff, owner)  # an education demo's teachers have classes, not the shop customers' bookings
        if "patients" in extras:
            self._patients(master, staff, owner)
        if "students" in extras:
            self._students(master, staff, owner)
        if "animals" in extras:
            self._vet(master, staff, owner, timezone.localdate())
        if "projects" in extras:
            self._projects(master, owner)
        if "contracts" in extras:
            self._contracts(master, owner)
        if "packages" in extras:
            self._packages(master, owner)
        if "hours" in extras:
            self._hours(master, owner)
        from manufacturing import demo as manufacturing_demo

        factory = "orders" in extras and manufacturing_demo.seeds(catalog)
        if factory:
            manufacturing_demo.seed_routing(master, catalog, owner)  # Manufacturing F14: work centres and routings before any order is opened, so the orders are routed
        if "orders" in extras:
            self._orders(master, owner)
        if "batches" in extras:
            self._batches(master, owner)
        if "workorders" in extras:
            self._workorders(master, staff, owner)
        self._options(master, owner, modules)
        if catalog.shelf:
            self._shelf(master, catalog, owner, modules, "batches" in extras)
        from settings_core.capabilities import capability_enabled

        if capability_enabled("drugs"):
            self._drugs(master, owner, modules)  # T10: after the shelf, whose brands are the alternatives
        if "cashboxes" in modules:
            self._banking(master, owner)  # DEMO-NEW: a bank account and cheques
            if "projects" in extras:
                from projects import demo as project_demo

                project_demo.seed_bank_side(master, owner)  # Contracting C13 (C9, C4): cheques on the project and letters of guarantee, once the bank is there
        if "tables" in extras:
            self._restaurant_close_out(master, catalog, owner)  # Restaurants close-out: after the shop's own samples (offers, couriers, the bank) are made
        if "employees_technicians" in modules:
            self._shop_staff(owner)  # DEMO-NEW: a shop's cashier and storekeeper, on the payroll too
            self._attendance(owner)  # T11: three weeks of attendance, a leave taken and one waiting
            self._payroll(master, owner)  # DEMO-NEW: last month's payroll, net pay paid
        if factory:
            manufacturing_demo.seed_features(master, catalog, owner, staff)  # Manufacturing F14: after the payroll, so the production worker is not on it
        self._services_showcase(master, staff, owner, catalog, extras)  # DEMO-SVC: after payroll, so the new technicians are not paid by it
        self._clinic_booking(master, staff, owner, catalog, extras)  # M4: after payroll too, for the same reason (the second doctor)
        self._online_consult(master, staff, owner, catalog, extras)  # M10 (HG-096): two online bookings today, after the second doctor exists
        self._inpatient(master, staff, owner, catalog, extras)  # M8 (HG-088): beds, a patient in one and a stay with its draft bill
        from settings_core import demo_ai

        demo_ai.seed(master, owner, modules)  # AI demo: the invoice photo's supplier and parts, and yesterday's collection
        if "expenses" in modules:
            self._expenses(master, owner)  # last: a share of the whole month's sales, the shelf's included
        self._fit_users(modules)

    @staticmethod
    def _services_showcase(master, staff, owner, catalog, extras):
        """DEMO-SVC: the workshop's and the salon's own sample: technicians on commission, extra services, work orders with
        customer links, a calendar of appointments and a campaign draft. Services only; nothing for any other activity."""

        from settings_core import demo_services

        if demo_services.applies(catalog):
            demo_services.seed(master, staff, owner, catalog, extras)

    @staticmethod
    def _clinic_booking(master, staff, owner, catalog, extras):
        """M4: the clinic's public booking page, set up and open with two doctors. The clinic only; nothing for any other activity."""

        from settings_core import demo_clinic

        if demo_clinic.applies(catalog):
            demo_clinic.seed(master, staff, owner, catalog, extras)

    @staticmethod
    def _online_consult(master, staff, owner, catalog, extras):
        """M10 (HG-096): two online bookings today (one with a call link inside its window, one without a link yet). The clinic only."""

        from settings_core import demo_online

        if demo_online.applies(catalog):
            demo_online.seed(master, staff, owner, catalog, extras)

    @staticmethod
    def _inpatient(master, staff, owner, catalog, extras):
        """M8 (HG-088): two wards, a patient in a bed and a discharged stay with its draft bill, where «الإقامة والأسرّة» is on."""

        from settings_core import demo_inpatient

        if demo_inpatient.applies(catalog):
            demo_inpatient.seed(master, staff, owner, catalog, extras)

    #: T11: when each demo employee came in, in minutes after their start, by day (a few late, one absent day).
    ARRIVALS = (-5, 3, 25, -10, 0, 40, 8, -2, 12, 55, 1, -8, 6, 30)

    def _attendance(self, owner):
        """T11: three weeks of days for every demo employee, a public holiday, a leave already taken and one waiting."""

        from datetime import time as clock

        from attendance import services as attendance
        from attendance.models import AttendanceDay, DayStatus, Holiday, WorkSchedule
        from staff.models import Employee

        employees = list(Employee.objects.filter(active=True).order_by("pk")[:8])
        if not employees or AttendanceDay.objects.exists():
            return
        today = timezone.localdate()
        if today.month == 10 and today.day > 6:
            Holiday.objects.get_or_create(date=today.replace(day=6), defaults={"name": "عيد القوات المسلحة"})
        for n, employee in enumerate(employees):
            late_shift = n % 3 == 2
            WorkSchedule.objects.update_or_create(employee=employee, defaults={
                "start_time": clock(10, 0) if late_shift else clock(9, 0), "end_time": clock(18, 0) if late_shift else clock(17, 0),
                "days_off": "4,5" if late_shift else "4", "device_id": str(n + 1)})
        # DEMO-NEW: since the first of last month, so last month's payroll counts real absences, not missing days.
        span = (today - (today.replace(day=1) - timedelta(days=1)).replace(day=1)).days
        Employee.objects.filter(pk__in=[employee.pk for employee in employees]).update(created_at=timezone.now() - timedelta(days=span + 10))
        moment = timezone.localtime()
        holidays = attendance.holidays_between(today - timedelta(days=span), today)
        for n, employee in enumerate(employees):
            schedule = attendance.schedule_for(employee)
            for back in range(span, -1, -1):
                day = today - timedelta(days=back)
                if day.weekday() in schedule.off_weekdays() or day in holidays:
                    continue
                if n == 1 and back == 9:  # one day away without leave
                    AttendanceDay.objects.create(employee=employee, date=day, status=DayStatus.ABSENT, note="من غير إذن", recorded_by=owner)
                    continue
                shift = self.ARRIVALS[(back + n * 3) % len(self.ARRIVALS)]
                start = datetime.combine(day, schedule.start_time) + timedelta(minutes=shift)
                end = datetime.combine(day, schedule.end_time) + timedelta(minutes=(back * 7 + n * 11) % 50 - 10)
                if back == 0:
                    if timezone.make_aware(start) > moment or n >= 3:
                        continue  # today: the later ones have not come in yet
                    end = None
                AttendanceDay.objects.create(employee=employee, date=day, check_in=start.time(), check_out=end.time() if end else None,
                                             source="device" if n % 2 else "self", recorded_by=owner)
        if len(employees) > 1:
            # Three days a few days back. A leave never crosses New Year (each year has its own balance) and must hold a working
            # day, so in the first days of January the window slides back to the nearest one that does.
            leave_schedule = attendance.schedule_for(employees[-1])
            leave_end = today - timedelta(days=4)
            while (leave_end - timedelta(days=2)).year != leave_end.year or attendance.working_days(
                    leave_schedule, leave_end - timedelta(days=2), leave_end) <= 0:
                leave_end -= timedelta(days=1)
            taken = attendance.request_leave(employees[-1], {"kind": "annual", "start_date": leave_end - timedelta(days=2), "end_date": leave_end,
                                                             "reason": "إجازة سنوية", "approve": "1"}, owner)
            AttendanceDay.objects.filter(employee=employees[-1], date__gte=taken.start_date, date__lte=taken.end_date).delete()
            schedule, wanted = attendance.schedule_for(employees[0]), today + timedelta(days=3)
            while wanted.weekday() in schedule.off_weekdays() or Holiday.objects.filter(date=wanted).exists():
                wanted += timedelta(days=1)  # a working day, whatever day the demo is prepared on (Codex on #263)
            attendance.request_leave(employees[0], {"kind": "casual", "start_date": wanted, "end_date": wanted, "reason": "ظرف عائلي"}, owner)

    #: DM2 (W06): the month's running costs, as a share of the month's sales, and how many days ago each was paid.
    MONTH_EXPENSES = (("rent", "0.08", 17, "إيجار المقر — الشهر الحالي"), ("utilities", "0.03", 9, "فاتورة الكهرباء والمياه"),
                      ("internet_phone", "0.015", 12, "باقة الإنترنت والتليفون"), ("supplies", "0.02", 5, "أدوات نظافة وتغليف"))

    def _expenses(self, master, owner):
        """DM2 (W06): a month without rent or electricity made net profit the same as gross profit. Paid from the
        main cashbox, never more than it holds, inside this month."""

        from django.db.models import Sum

        from cashboxes.services import get_cashbox_balance
        from expenses.models import Expense, ExpenseCategory
        from expenses.services import record_expense
        from sales.models import SalesInvoice

        # Codex #277: only the running costs themselves say they are there (a courier's fee is an expense too).
        if Expense.objects.filter(category__code__in=[code for code, *_ in self.MONTH_EXPENSES]).exists():
            return
        today = timezone.localdate()
        first = today.replace(day=1)
        sales = SalesInvoice.objects.filter(status="posted", invoice_date__gte=first).aggregate(total=Sum("total_amount"))["total"] or Decimal("0")
        cashbox = master["cashboxes"][0]
        for code, share, days_ago, description in self.MONTH_EXPENSES:
            category = ExpenseCategory.objects.filter(code=code, active=True).first()
            amount = (sales * Decimal(share)).quantize(Decimal("1"))
            if category is None or amount <= 0 or amount > get_cashbox_balance(cashbox):
                continue
            record_expense(category=category, cashbox=cashbox, amount=amount, expense_date=max(first, today - timedelta(days=days_ago)),
                           description=description, user=owner)

    #: AN7 (G06): (days ago, ((shelf item number, quantity), ...)) of walk-in sales from the shelf, so the
    #: till's buttons and the reports have the weighed goods and the everyday packs selling.
    SHELF_SALES = (
        (13, ((7, 2), (30, Decimal("1.5")), (14, 6), (26, 1))), (11, ((32, 2), (35, Decimal("0.5")), (8, 2), (21, 3))),
        (10, ((7, 1), (31, 2), (33, 1), (15, 4))), (8, ((1, 3), (34, Decimal("1.5")), (8, 1), (13, 1))),
        (7, ((7, 2), (36, 2), (22, 2), (12, 1))), (5, ((30, Decimal("2.5")), (32, 1), (9, 4), (14, 6))),
        (4, ((7, 3), (33, Decimal("1.5")), (3, 2), (28, 1))), (3, ((35, 1), (31, 1), (16, 1), (23, 2))),
        (2, ((7, 2), (32, 2), (8, 2), (21, 2))), (1, ((30, 2), (34, 1), (36, Decimal("0.5")), (14, 6))),
    )

    @staticmethod
    def _shelf_sales(count):
        """W05: ten walk-in sales over two weeks, three shelf items each, one of a kind; every item sells at
        most twice, well inside what was bought."""

        return tuple((13 - n, tuple(((n * 3 + k * 7) % count + 1, 1) for k in range(3))) for n in range(10))

    def _shelf(self, master, catalog, owner, modules, batches):
        """AN7 (G06, Ahmed approved): the rest of a supermarket's shelf, in sections; packs scan, weighed goods
        do not; some are bought by the carton and the fresh ones are kept by batch. Bought once on credit from
        the wholesaler (so the cashbox never goes below zero) and sold to walk-in customers over two weeks."""

        from barcode.symbology import internal_ean13
        from master_data.models import Category, Item
        from reports.management.commands.seed_demo_business import Command as Seed
        from sales.pos import walk_in_customer
        from settings_core.capabilities import enabled_capabilities
        from units.models import ItemUnit

        if Item.objects.filter(item_code="DEMO-SH-01").exists():
            return
        on = set(enabled_capabilities())
        today = timezone.localdate()
        base_category = master["items"][0].category
        shelf, number = [], 0
        for code, name_ar, name_en, products in catalog.shelf:
            category = base_category if code is None else Category.objects.update_or_create(
                category_code=code, defaults={"name_ar": name_ar, "name_en": name_en, "active": True})[0]
            for product in products:
                number += 1
                item = Item.objects.create(item_code=f"DEMO-SH-{number:02d}", item_name=product.name, category=category, unit=product.unit,
                                           default_sale_price=product.sale, default_purchase_price=product.purchase, min_stock=Decimal("0"),
                                           is_stock_tracked=True, active=True, import_batch_id="DEMO-BUSINESS")
                if product.barcode and "barcode" in on:
                    Item.objects.filter(pk=item.pk).update(barcode=internal_ean13(item.pk))
                if product.carton and "units" in on:
                    name, name_en_unit, factor = product.carton
                    ItemUnit.objects.create(item=item, name_ar=name, name_en=name_en_unit, factor=Decimal(factor),
                                            sale_price=(product.sale * factor).quantize(Decimal("0.01")),
                                            purchase_price=(product.purchase * factor).quantize(Decimal("0.01")))
                shelf.append((item, product))
        if "purchases" not in modules:
            return
        seed = Seed()
        received = today - timedelta(days=16)
        seed._post_purchase("DEMO-PI-SHELF", received, master["suppliers"][1], master["location"], master["cashboxes"][0],
                            [(item, product.quantity) for item, product in shelf], Decimal("0.00"), owner)
        if batches:
            from batches.services import register_batch

            for item, product in shelf:
                if product.expires:
                    register_batch(item=item, location=master["location"], batch_no=f"LOT-{item.item_code[-2:]}{received:%y%m%d}",
                                   expiry_date=today + timedelta(days=product.expires), quantity=product.quantity, received_on=received, user=owner)
        walk_in = walk_in_customer()
        sales = self.SHELF_SALES if catalog.key == "commercial.grocery" else self._shelf_sales(len(shelf))
        for n, (days, lines) in enumerate(sales, start=1):
            sold = [(shelf[index - 1][0], Decimal(quantity)) for index, quantity in lines]
            total = sum(((item.default_sale_price * quantity).quantize(Decimal("0.01")) for item, quantity in sold), Decimal("0.00"))
            seed._post_sale(f"DEMO-SI-SH-{n:02d}", today - timedelta(days=days), walk_in, master["location"], master["cashboxes"][0],
                            sold, total, owner)
        self._spread_sale_times()

    #: A demo login whose role only makes sense with one module (HG-048): a clothes shop has no waiter.
    ROLE_MODULES = {"waiter": "tables_orders", "engineer": "projects", "worker": "manufacturing"}

    def _fit_users(self, modules):
        """UI-TRACK F26: the users screen of a shop lists only the people a shop has."""

        from django.contrib.auth import get_user_model
        from django.db.models import ProtectedError

        for username, module in self.ROLE_MODULES.items():
            if module in modules:
                continue
            user = get_user_model().objects.filter(username=username).first()
            if user is None:
                continue
            try:
                user.delete()
            except ProtectedError:  # already used for something: keep it, switched off
                user.is_active = False
                user.save(update_fields=["is_active"])

    #: The module a catalog extra belongs to; an extra not listed here belongs to the activity itself.
    EXTRA_MODULES = {"tables": "tables_orders", "appointments": "appointments_visits", "projects": "projects", "orders": "manufacturing"}

    def _options(self, master, owner, modules):
        """DEMO-FIT: each option switched on in setup gets something of its own to show, unless the
        activity's extras already gave it some: a credit sale on instalments with one overdue, a
        wholesale price list, a carton unit, sizes and colours in stock, serial numbers on the shelf,
        expiry dates, two sales with VAT, an asset depreciating, barcodes on the goods and an open shift."""

        from settings_core.capabilities import enabled_capabilities

        on = set(enabled_capabilities())
        goods = [item for item in master["items"] if item.is_stock_tracked]
        steps = (
            ("barcode", self._barcodes), ("installments", self._instalments), ("price_lists", self._price_list),
            ("units", self._units), ("variants", self._variants), ("serials", self._serials),
            ("batches_expiry", self._batches_option), ("vat", self._vat), ("fixed_assets", self._asset), ("pos", self._shift),
            ("quotations", self._quotations),
            # DEMO-NEW: the market-parity features, each with its own month to show.
            ("promotions", self._promotions), ("loyalty", self._loyalty), ("shipping", self._shipping), ("online_store", self._store),
        )
        for slug, step in steps:
            if slug in on:
                step(master, goods, owner, modules)
        from settings_core.models import ClientProfile

        profile = ClientProfile.get_active()
        if "purchases" in modules and getattr(profile, "activity_slug", "") == "commercial":  # T2: a trader's sample, not the clinic's or the factory's
            self._purchase_orders(master, goods, owner, modules)

    # ---- DEMO-NEW: the market-parity features ----

    @staticmethod
    def _restock(master, owner, number, day, lines):
        """Buy back, paid in full, what a feature's sample sells, so the shelf (and its planted alerts) stay as they were."""

        from reports.management.commands.seed_demo_business import Command as Seed

        if lines:
            Seed().stock_in(master, number, day, master["suppliers"][0], lines, None, owner, scale=False, paid_share="1")

    @staticmethod
    def _ready(master, owner, day, lines):
        """Codex #277: a kitchen's dishes are cooked on the sale's day before they are sold, as the month's sales are."""

        from reports.management.commands.seed_demo_business import Command as Seed

        Seed()._cook(master, [(line["item"], line["quantity"]) for line in lines], day, owner)

    @staticmethod
    def _till_total(lines, discount=Decimal("0")):
        """Codex #277: what the till charges for ``lines``, VAT included when it is on, as sales.pos.checkout works it out."""

        from config.money import money_round
        from taxes.services import compute_lines, vat_enabled

        subtotal = money_round(sum((money_round(line["quantity"] * line["unit_sale_price"] - (line.get("line_discount_amount") or 0)) for line in lines), Decimal("0")))
        tax = money_round(sum((line_tax for *_, line_tax in compute_lines(lines)), Decimal("0"))) if vat_enabled() else Decimal("0.00")
        return money_round(subtotal - money_round(discount) + tax)

    @staticmethod
    def _line(item, quantity):
        return {"item": item, "quantity": Decimal(quantity), "unit_sale_price": Decimal(item.default_sale_price),
                "line_discount_amount": Decimal("0"), "description": ""}

    def _promotions(self, master, goods, owner, modules):
        """A month's offer on the section, buy-two-get-one on an item, a coupon, and three till sales that used them."""

        from promotions import services as promos
        from promotions.models import Promotion
        from sales.pos import checkout, walk_in_customer

        if Promotion.objects.exists():
            return
        today = timezone.localdate()
        items = master["items"]
        category = items[0].category
        window = {"starts_on": (today - timedelta(days=12)).isoformat(), "ends_on": (today + timedelta(days=18)).isoformat(), "active": "1"}
        promos.save({"name": f"خصم 10% على {category.name_ar}", "kind": "percent", "percent": "10", "category": str(category.pk), **window}, owner)
        promos.save({"name": f"اشتري 2 {items[2].item_name} والثالثة هدية", "kind": "buy_get", "buy_quantity": "2", "get_quantity": "1",
                     "item": str(items[2].pk), **window}, owner)
        floor = max(Decimal("500"), (items[1].default_sale_price * 2).quantize(Decimal("1")))
        off = (floor * Decimal("0.15")).quantize(Decimal("10"))  # more than the section's 10%, so the coupon is the best offer
        promos.save({"name": f"كوبون HESBA: {off:,.0f} جنيه خصم على {floor:,.0f} وأكتر", "kind": "amount_over", "amount": str(off), "min_total": str(floor),
                     "coupon_code": "HESBA", "active": "1"}, owner)
        # Codex #277: the coupon's basket reaches its minimum whatever the item costs (2 x price <= floor < 3 x price at most).
        enough = int((floor / items[1].default_sale_price).to_integral_value(rounding="ROUND_CEILING")) if items[1].default_sale_price else 2
        sales = ((9, ((0, 2),), ""), (5, ((2, 3),), ""), (2, ((1, max(enough, 2)),), "HESBA"))
        need = {}
        for _, lines, _ in sales:
            for index, quantity in lines:
                need[index] = need.get(index, 0) + quantity
        self._restock(master, owner, "DEMO-PI-PROMO", today - timedelta(days=10), sorted(need.items()))
        walk_in = walk_in_customer()
        for days, lines, coupon in sales:
            day = today - timedelta(days=days)
            filled, promotion, off = promos.apply([self._line(items[i], q) for i, q in lines],
                                                 now=timezone.make_aware(datetime.combine(day, time(13, 0))), coupon=coupon)
            self._ready(master, owner, day, filled)
            checkout(lines=filled, customer=walk_in, location=master["location"], cashbox=master["cashboxes"][0], discount=Decimal("0"),
                     tendered=self._till_total(filled), user=owner, sale_date=day, notes="POS", promotion=(promotion, off, coupon) if promotion else None)

    def _loyalty(self, master, goods, owner, modules):
        """The named customers earned their points on the month's invoices; one spends some of them at the till."""

        from loyalty import services as loyalty
        from loyalty.models import PointsEntry
        from sales.pos import checkout

        if PointsEntry.objects.filter(kind="spend").exists():
            return
        settings_row = loyalty.rules()
        customer = max(master["customers"][:2], key=lambda row: loyalty.balance(row)["points"])
        have = loyalty.balance(customer)["points"]
        item = master["items"][1]
        line = self._line(item, 1)
        points = min(have, int(item.default_sale_price / 2 / settings_row.point_value)) if settings_row.point_value else 0
        if points < settings_row.min_points:
            return
        day = timezone.localdate() - timedelta(days=1)
        self._restock(master, owner, "DEMO-PI-POINTS", day, [(1, 1)])
        points, off = loyalty.redeem(customer, str(points), loyalty.lines_total([line]))
        self._ready(master, owner, day, [line])
        checkout(lines=[line], customer=customer, location=master["location"], cashbox=master["cashboxes"][0], discount=off,
                 tendered=self._till_total([line], off), user=owner, sale_date=day, notes="POS", points=(points, off))

    #: (name, phone, days ago shipped, ((item index, quantity), ...)): three cash-on-delivery orders.
    PARCELS = (("منة الله سامي", "01001112201", 6, ((0, 1), (2, 2))), ("كريم عادل", "01001112202", 4, ((1, 1),)),
               ("نورهان فتحي", "01001112203", 1, ((0, 2),)))

    def _shipping(self, master, goods, owner, modules):
        """A courier, three cash-on-delivery parcels: one delivered and settled less its fee, one delivered and still
        held by the courier, one still out."""

        from master_data.models import Customer
        from reports.management.commands.seed_demo_business import Command as Seed
        from shipping import services as couriers
        from shipping.models import Courier

        if Courier.objects.exists():
            return
        today = timezone.localdate()
        courier = couriers.save_courier({"name": "شركة التوصيل السريع", "phone": "01000000301", "fee_per_parcel": "45"}, owner)
        need = {}
        for *_, lines in self.PARCELS:
            for index, quantity in lines:
                need[index] = need.get(index, 0) + quantity
        self._restock(master, owner, "DEMO-PI-SHIP", today - timedelta(days=7), sorted(need.items()))
        seed, shipped = Seed(), []
        for n, (name, phone, days, lines) in enumerate(self.PARCELS, start=1):
            customer, _ = Customer.objects.get_or_create(customer_code=f"DEMO-WEB-{n:02d}", defaults={
                "name": name, "phone": phone, "whatsapp": phone, "active": True, "import_batch_id": "DEMO-BUSINESS"})
            day = today - timedelta(days=days)
            sold = [(master["items"][i], Decimal(q)) for i, q in lines]
            seed._cook(master, sold, day, owner)  # Codex #277: a kitchen's dishes, cooked before they go out
            invoice = seed._post_sale(f"DEMO-SHP-{n:03d}", day, customer, master["location"], master["cashboxes"][0], sold, Decimal("0.00"), owner)
            shipped.append((couriers.ship(invoice, courier, owner, {"shipped_on": day.isoformat(), "tracking_number": f"SHP{day:%m%d}{n:03d}"}), day))
        first, second = shipped[0], shipped[1]
        couriers.deliver(first[0], owner, day=(first[1] + timedelta(days=1)).isoformat())
        couriers.deliver(second[0], owner, day=(second[1] + timedelta(days=1)).isoformat())
        couriers.settle([first[0]], master["cashboxes"][0], owner, {"settled_on": (first[1] + timedelta(days=3)).isoformat()})

    def _store(self, master, goods, owner, modules):
        """Two orders from the online store, uploaded with the store template, waiting as drafts to be checked."""

        from onlinestore import services as store
        from onlinestore.models import StoreOrder

        if StoreOrder.objects.exists() or "sales_operations" not in modules:
            return
        items, today = master["items"], timezone.localdate()
        rows = [("order", "date", "customer", "phone", "address", "sku", "quantity", "price"),
                ("W-1201", today.isoformat(), "يوسف حمدي", "01001112301", "مدينة نصر، القاهرة", items[0].item_code, "2", items[0].default_sale_price),
                ("W-1201", today.isoformat(), "يوسف حمدي", "01001112301", "مدينة نصر، القاهرة", items[2].item_code, "1", items[2].default_sale_price),
                ("W-1202", today.isoformat(), "دينا مجدي", "01001112302", "سموحة، الإسكندرية", items[1].item_code, "1", items[1].default_sale_price)]
        text = "\n".join(",".join(str(cell) for cell in row) for row in rows) + "\n"
        store.import_orders(text.encode("utf-8"), master["location"], owner, "ar")

    def _banking(self, master, owner):
        """DEMO-NEW: the shop's bank account, the drawer's takings deposited in it twice, a bank fee, a customer's cheque
        waiting in hand, one deposited and cleared, and a cheque issued to the supplier for next week."""

        from datetime import datetime as moment_of

        from cashboxes.models import Cashbox, CashboxKind, CashboxOperationType
        from cashboxes.services import create_cashbox_operation, get_cashbox_balance
        from cheques import services as cheques
        from reports.services import get_customer_balance, get_supplier_balance

        if Cashbox.objects.filter(kind=CashboxKind.BANK).exists():
            return
        today = timezone.localdate()
        main = master["cashboxes"][0]
        bank = Cashbox.objects.create(cashbox_code="DEMO-BANK-01", name_ar="حساب البنك — الجاري", name_en="Bank current account",
                                      kind=CashboxKind.BANK, bank_name="بنك تجريبي", account_number="1903-0123456-001",
                                      opening_balance=Decimal("25000.00"), currency=main.currency, entity=main.entity, import_batch_id="DEMO-BUSINESS")
        # As the other sample records (F28): the opening counts from before the month of history.
        Cashbox.objects.filter(pk=bank.pk).update(created_at=timezone.make_aware(moment_of.combine(today - timedelta(days=31), time(9, 0))))
        for n, days in enumerate((6, 2), start=1):
            amount = (get_cashbox_balance(main) * Decimal("0.2")).quantize(Decimal("100"))
            if amount > 0:
                create_cashbox_operation(f"DEMO-DEP-{n}", today - timedelta(days=days), CashboxOperationType.TRANSFER, amount,
                                         "إيداع إيراد الخزنة في البنك", owner, source_cashbox=main, destination_cashbox=bank)
        create_cashbox_operation("DEMO-FEE-1", today - timedelta(days=1), CashboxOperationType.BANK_FEE, Decimal("35.00"),
                                 "مصاريف كشف حساب", owner, source_cashbox=bank)
        # Never the customer planted past their limit (index 2): a cheque from them would bring them back under it.
        company = master["customers"][3]
        person = max(master["customers"][:2], key=get_customer_balance)
        due_company, due_person = get_customer_balance(company), get_customer_balance(person)
        if due_company > 0:
            cheques.receive(company, {"number": "100245", "bank_name": "بنك (1)", "due_date": (today + timedelta(days=10)).isoformat(),
                                      "amount": str((due_company * Decimal("0.5")).quantize(Decimal("1"))), "received_on": (today - timedelta(days=3)).isoformat()}, owner)
        if due_person > 0:
            cheque = cheques.receive(person, {"number": "553810", "bank_name": "بنك (2)", "due_date": (today - timedelta(days=2)).isoformat(),
                                              "amount": str((due_person * Decimal("0.6")).quantize(Decimal("1"))), "received_on": (today - timedelta(days=8)).isoformat()}, owner)
            cheques.deposit(cheque, bank, owner, on=today - timedelta(days=2))
            cheques.clear(cheque, owner, on=today)
        supplier = master["suppliers"][0]
        owed = get_supplier_balance(supplier)
        if owed > 0:
            cheques.issue(supplier, bank, {"number": "000781", "due_date": (today + timedelta(days=9)).isoformat(),
                                           "amount": str((min(owed, get_cashbox_balance(bank)) * Decimal("0.5")).quantize(Decimal("1"))),
                                           "received_on": (today - timedelta(days=1)).isoformat()}, owner)

    def _shop_staff(self, owner):
        from settings_core.models import ClientProfile
        from staff.models import Employee
        from staff.services import save_employee

        if getattr(ClientProfile.get_active(), "activity_slug", "") != "commercial" or Employee.objects.filter(code__startswith="DEMO-STAFF-").exists():
            return
        for n, (name, title) in enumerate((("نادر سعيد", "كاشير"), ("شيماء حسن", "مسؤولة المخزن")), start=1):
            employee = save_employee({"name": name, "title": title, "commission_percent": "0"}, owner)
            Employee.objects.filter(pk=employee.pk).update(code=f"DEMO-STAFF-{n}")

    def _payroll(self, master, owner):
        """DEMO-NEW: last month's payroll for the staff, posted, and the net pay paid from the main cashbox early this month;
        the insurance and the tax are still owed."""

        from payroll import services as payroll
        from payroll.models import PayrollRun
        from staff.models import Employee

        if PayrollRun.objects.exists():
            return
        staff = list(Employee.objects.filter(active=True).order_by("pk")[:8])
        if not staff:
            return
        for n, employee in enumerate(staff):
            payroll.save_salary(employee, {"basic": str(6000 + 1500 * (n % 4)), "allowances": str(500 + 250 * (n % 3)), "insured": "1", "taxed": "1"}, owner)
        today = timezone.localdate()
        last_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        run = payroll.prepare(last_month.strftime("%Y-%m"), owner)
        payroll.post(run, owner)  # on the month's last day
        from cashboxes.services import get_cashbox_balance

        main = master["cashboxes"][0]
        net = payroll.owed(run)["net"]["left"]
        if 0 < net <= get_cashbox_balance(main):
            payroll.pay(run, "net", main, "", owner, paid_on=today.replace(day=min(3, today.day)).isoformat())

    def _purchase_orders(self, master, goods, owner, modules):
        """T2: an order sent to a supplier, and one confirmed and partly received on a purchase invoice."""

        from orders import purchasing as po
        from orders.models import PurchaseOrder, PurchaseStatus
        from purchases.services import post_purchase_invoice
        from taxes.services import create_purchase_draft_with_tax

        suppliers = master.get("suppliers") or []
        if PurchaseOrder.objects.exists() or not suppliers or len(goods) < 2:
            return
        today = timezone.localdate()
        sent = po.create_order({"supplier": suppliers[0], "order_date": today - timedelta(days=1), "terms": "التوريد في المخزن الرئيسي."}, owner)
        for item, quantity in ((goods[0], "24"), (goods[1], "12")):
            po.add_line(sent, item, owner, quantity=quantity)
        po.move(sent, PurchaseStatus.SENT, owner)
        order = po.create_order({"supplier": suppliers[-1], "order_date": today - timedelta(days=8), "expected_on": today - timedelta(days=2),
                                 "terms": "الدفع بعد 30 يوم من الاستلام."}, owner)
        for item, quantity in ((goods[1], "20"), (goods[0], "10")):
            po.add_line(order, item, owner, quantity=quantity, discount_percent="2")
        order = po.move(order, PurchaseStatus.CONFIRMED, owner)
        first = order.lines.order_by("pk").first()
        half = first.quantity / 2
        invoice = create_purchase_draft_with_tax({"invoice_number": "DEMO-PO-001", "invoice_date": today - timedelta(days=3), "supplier": order.supplier,
                                                  "receiving_location": master["location"], "paid_now": Decimal("0"), "notes": f"أمر شراء {order.number}"},
                                                 [{"item": first.item, "quantity": half, "unit_purchase_price": first.unit_price,
                                                   "line_discount_amount": first.discount_for(half)}], owner)
        po.link_receipt(order, invoice, owner)
        post_purchase_invoice(invoice.pk, user=owner)

    def _barcodes(self, master, goods, owner, modules):
        from barcode.symbology import internal_ean13
        from master_data.models import Item

        for item in goods:
            if not item.barcode:
                Item.objects.filter(pk=item.pk).update(barcode=internal_ean13(item.pk))

    def _instalments(self, master, goods, owner, modules):
        """The oldest credit sale is put on four monthly instalments starting a week after it, so one is already late."""

        from installments.models import InstalmentPlan
        from installments.services import create_plan
        from sales.models import SalesInvoice

        if InstalmentPlan.objects.exists() or "customers" not in modules:
            return
        invoice = (SalesInvoice.objects.filter(status="posted", remaining_due__gt=0, customer__isnull=False, project_certificate__isnull=True)
                   .order_by("invoice_date", "pk").first())
        if invoice is not None:
            create_plan(invoice, 4, invoice.invoice_date + timedelta(days=7), owner, notes="تقسيط على 4 شهور")

    def _price_list(self, master, goods, owner, modules):
        from pricing.models import PriceList
        from pricing.services import assign_customers, save_price_list

        if PriceList.objects.exists():
            return
        wholesale = save_price_list(user=owner, code="WHOLESALE", name_ar="سعر الجملة", name_en="Wholesale", adjust_percent=Decimal("-10"))
        assign_customers(wholesale, [master["customers"][3]], owner)  # the big account buys at wholesale

    def _units(self, master, goods, owner, modules):
        from units.models import ItemUnit

        if ItemUnit.objects.exists() or not goods:
            return
        ItemUnit.objects.create(item=goods[0], name_ar="كرتونة", name_en="Carton", factor=Decimal("12"))

    #: sub-activity -> (code, name, sizes, colours, unit) of the one demo model
    VARIANT_MODELS = {
        "": ("TSHIRT", "تيشيرت قطن بياقة", ["S", "M", "L"], ["أسود", "كحلي"], "unit"),
        "cafe": ("LATTE", "لاتيه", ["صغير", "وسط", "كبير"], ["ساخن", "مثلج"], "كوب"),
    }

    def _variants(self, master, goods, owner, modules):
        """A model in three sizes and two colours, some of it bought in (when purchases are on)."""

        from reports.management.commands.seed_demo_business import Command as Seed
        from settings_core.models import ClientProfile
        from variants.models import VariantGroup
        from variants.services import create_group

        if VariantGroup.objects.exists() or "inventory" not in modules:
            return
        sale = Decimal(goods[0].default_sale_price if goods else "300")
        # UI-TRACK F27: a real model of this trade, so the first thing seen under sizes & colours is not "sample model".
        profile = ClientProfile.get_active()
        code, name, sizes, colors, unit = self.VARIANT_MODELS.get(getattr(profile, "sub_activity_slug", ""), self.VARIANT_MODELS[""])
        _, items = create_group(code=code, name=name, sizes=sizes, colors=colors, unit=unit,
                                sale_price=sale, purchase_price=(sale * Decimal("0.6")).quantize(Decimal("0.01")), user=owner,
                                category=master["items"][0].category)
        if "purchases" in modules:
            Seed()._post_purchase("DEMO-PI-VAR", timezone.localdate() - timedelta(days=3), master["suppliers"][0], master["location"],
                                  master["cashboxes"][0], [(item, Decimal(n % 3 + 2)) for n, item in enumerate(items)], Decimal("0.00"), owner)

    def _serials(self, master, goods, owner, modules):
        """A good the daily trade never sells (items 2 and 4) is tracked by serial, one serial for each unit on
        the shelf; the fewer units the better (a phone shop, not a warehouse of screws)."""

        from batches.services import stock_on_hand
        from serials.models import SerialNumber, SerialSetting
        from serials.services import register_serials

        candidates = [item for item in (master["items"][3], master["items"][1]) if item.is_stock_tracked]
        if SerialNumber.objects.exists() or not candidates:
            return
        on_hand = stock_on_hand([item.pk for item in candidates])
        shelf = sorted((quantity, item.pk, item) for item in candidates if 0 < (quantity := on_hand.get(item.pk) or 0) <= 30)
        if not shelf:
            return
        quantity, _, item = shelf[0]
        SerialSetting.objects.update_or_create(item=item, defaults={"tracked": True, "warranty_months": 12})
        register_serials(item, [f"SN{item.pk:03d}{n:04d}" for n in range(1, int(quantity) + 1)], timezone.localdate() - timedelta(days=20), owner,
                         note="Demo")

    def _batches_option(self, master, goods, owner, modules):
        from batches.models import Batch

        if not Batch.objects.exists() and "inventory" in modules:
            self._batches(master, owner)

    def _vat(self, master, goods, owner, modules):
        """Two paid sales with VAT on them (three days ago and today), so the month's tax report has figures."""

        from sales.models import SalesInvoice
        from sales.services import post_sales_invoice
        from taxes.services import compute_lines, create_sales_draft_with_tax

        if SalesInvoice.objects.filter(status="posted", tax_amount__gt=0).exists():
            return
        item = master["items"][0]  # never the good planted low or sold out
        today = timezone.localdate()
        for n, day in enumerate((today - timedelta(days=3), today), start=1):
            line = {"item": item, "quantity": Decimal("1"), "unit_sale_price": Decimal(item.default_sale_price)}
            paid = sum((taxable + tax for *_, taxable, tax in compute_lines([line])), Decimal("0.00"))  # paid in full, tax included
            draft = create_sales_draft_with_tax({"invoice_number": f"DEMO-TAX-{n:03d}", "invoice_date": day, "customer": master["customers"][0],
                                                 "selling_location": master["location"], "cashbox": master["cashboxes"][0], "paid_now": paid},
                                                [line], owner)
            post_sales_invoice(draft.id, user=owner)

    def _asset(self, master, goods, owner, modules):
        from fixed_assets.models import FixedAsset
        from fixed_assets.services import register_asset

        if FixedAsset.objects.exists():
            return
        started = (timezone.localdate().replace(day=1) - timedelta(days=100)).replace(day=1)
        register_asset(name="أجهزة كمبيوتر وطابعة", category="computers", in_service_on=started, cost=Decimal("36000"), salvage_value=Decimal("0"),
                       useful_months=36, user=owner, notes="Demo")

    def _shift(self, master, goods, owner, modules):
        """The cashier's shift is open this morning with a float in the drawer."""

        from django.contrib.auth import get_user_model

        from shifts.models import Shift
        from shifts.services import open_shift

        if Shift.objects.exists() or "cashboxes" not in modules:
            return
        cashier = get_user_model().objects.filter(username="cashier").first() or owner
        open_shift(cashier, master["cashboxes"][0], Decimal("500"))
        # AN8: the till takes cards too; what is paid by card lands in the card machine's account.
        from cashboxes.models import Cashbox
        from sales.pos_buttons import card_cashbox, save_card_cashbox

        if card_cashbox() is None:
            machine, _ = Cashbox.objects.get_or_create(cashbox_code="DEMO-CASH-CARD", defaults={
                "name_ar": "ماكينة الدفع بالكارت", "name_en": "Card machine", "currency": "EGP", "opening_balance": Decimal("0.00"),
                "import_batch_id": "DEMO-BUSINESS"})
            save_card_cashbox(machine)

    def _quotations(self, master, goods, owner, modules):
        """T1: a draft quotation, one sent and waiting, and an accepted order already half invoiced and delivered."""

        from batches.services import stock_on_hand
        from orders import services as quotes
        from orders.models import SalesOrder, Status
        from sales.services import post_sales_invoice
        from taxes.services import create_sales_draft_with_tax

        customers = [customer for customer in master["customers"] if customer.customer_code != "WALK-IN"]
        on_hand = stock_on_hand([item.pk for item in goods])
        stocked = [item for item in goods if (on_hand.get(item.pk) or 0) >= 6]
        if SalesOrder.objects.exists() or len(customers) < 3 or len(stocked) < 2:
            return
        today = timezone.localdate()
        draft = quotes.create_quote({"customer": customers[1], "quote_date": today, "terms": "الأسعار شاملة النقل داخل المحافظة."}, owner)
        for item, quantity in ((stocked[0], "10"), (stocked[1], "5")):
            quotes.add_line(draft, item, owner, quantity=quantity)
        sent = quotes.create_quote({"customer": customers[2], "quote_date": today - timedelta(days=4), "terms": "التسليم خلال 7 أيام من الموافقة."}, owner)
        for item, quantity in ((stocked[1], "8"), (stocked[0], "12")):
            quotes.add_line(sent, item, owner, quantity=quantity, discount_percent="5")
        quotes.move(sent, Status.SENT, owner)
        order = quotes.create_quote({"customer": customers[0], "quote_date": today - timedelta(days=9), "terms": "50% مقدم والباقي عند التسليم."}, owner)
        for item, quantity in ((stocked[0], "6"), (stocked[1], "6")):
            quotes.add_line(order, item, owner, quantity=quantity, discount_percent="3")
        order = quotes.move(quotes.move(order, Status.SENT, owner), Status.CONFIRMED, owner)
        first = order.lines.order_by("pk").first()
        half = first.quantity / 2
        invoice = create_sales_draft_with_tax({"invoice_number": "DEMO-SO-001", "invoice_date": today - timedelta(days=2), "customer": order.customer,
                                               "selling_location": master["location"], "paid_now": Decimal("0"), "notes": f"أمر بيع {order.order_number}"},
                                              [{"item": first.item, "quantity": half, "unit_sale_price": first.unit_price,
                                                "line_discount_amount": first.discount_for(half)}], owner)
        quotes.link_invoice(order, invoice, owner)
        post_sales_invoice(invoice.pk, user=owner)

    #: T10: what the pharmacy shelf's drugs are made of: (active ingredient, strength, form, prescription only).
    DRUGS = {
        "باراسيتامول 500 مجم": ("Paracetamol", "500 mg", "tablet", False), "بنادول 500 مجم": ("Paracetamol", "500 mg", "tablet", False),
        "شراب خافض حرارة للأطفال": ("Paracetamol", "120 mg/5 ml", "syrup", False), "أقراص برد ورشح": ("Paracetamol + Pseudoephedrine", "", "tablet", False),
        "أموكسيسيلين 500 مجم": ("Amoxicillin", "500 mg", "capsule", True), "أموكسيل 500 مجم": ("Amoxicillin", "500 mg", "capsule", True),
        "إيبوبروفين 400 مجم": ("Ibuprofen", "400 mg", "tablet", False), "أسبرين 81 مجم": ("Acetylsalicylic acid", "81 mg", "tablet", False),
        "فيتامين سي 1000 فوار": ("Vitamin C", "1000 mg", "tablet", False), "فيتامين د 50000 وحدة": ("Cholecalciferol", "50000 IU", "capsule", False),
        "شراب كحة للأطفال 100 مل": ("Dextromethorphan", "", "syrup", False), "زنك 50 مجم": ("Zinc", "50 mg", "tablet", False),
        "حديد وفوليك": ("Iron + Folic acid", "", "capsule", False), "أوميجا 3 (30 كبسولة)": ("Omega 3", "1000 mg", "capsule", False),
        "بخاخ أنف": ("Xylometazoline", "0.1%", "spray", False),
    }

    def _drugs(self, master, owner, modules):
        """T10: drug data on the shelf, one prescription waiting with a drug running short (its alternative is in stock),
        and a chronic one dispensed thirteen days ago, due for its refill in two."""

        from batches.services import stock_on_hand
        from master_data.models import Item
        from pharmacy import services as pharmacy
        from pharmacy.models import DrugInfo, Prescription
        from sales.pos import walk_in_customer
        from sales.services import post_sales_invoice
        from taxes.services import compute_lines, create_sales_draft_with_tax, vat_enabled

        if DrugInfo.objects.exists() or "inventory" not in modules:
            return
        items = {item.item_name: item for item in Item.objects.filter(active=True, item_name__in=list(self.DRUGS))}
        for name, (ingredient, strength, form, rx_only) in self.DRUGS.items():
            if name in items:
                pharmacy.save_drug(items[name], {"active_ingredient": ingredient, "strength": strength, "form": form,
                                                 "prescription_only": rx_only}, owner)
        amoxicillin, paracetamol = items.get("أموكسيسيلين 500 مجم"), items.get("باراسيتامول 500 مجم")
        aspirin, omega = items.get("أسبرين 81 مجم"), items.get("أوميجا 3 (30 كبسولة)")
        if Prescription.objects.exists() or not all((amoxicillin, paracetamol, aspirin, omega)):
            return
        today = timezone.localdate()
        short = (stock_on_hand([amoxicillin.pk]).get(amoxicillin.pk) or Decimal("0")).to_integral_value() + 1
        waiting = pharmacy.create_prescription({"patient_name": "سعاد علي", "patient_phone": "01001234567", "doctor_name": "د. أحمد فؤاد"}, owner)
        pharmacy.add_line(waiting, {"item": amoxicillin, "quantity": min(short, Decimal("10")), "dosage": "كبسولة كل 8 ساعات لمدة 5 أيام"}, owner)
        pharmacy.add_line(waiting, {"item": paracetamol, "quantity": "1", "dosage": "قرص عند اللزوم، بحد أقصى 4 في اليوم"}, owner)
        chronic = pharmacy.create_prescription({"patient_name": "محمود عبد الله", "patient_phone": "01112345678", "doctor_name": "د. هالة سمير",
                                                "issued_on": today - timedelta(days=13), "refill_days": "15", "notes": "مريض قلب — تُصرف كل 15 يوم"}, owner)
        pharmacy.add_line(chronic, {"item": aspirin, "quantity": "1", "dosage": "قرص يوميًا بعد الغداء"}, owner)
        pharmacy.add_line(chronic, {"item": omega, "quantity": "1", "dosage": "كبسولة يوميًا"}, owner)
        customer = walk_in_customer()
        lines = [{"item": line.item, "quantity": line.quantity, "unit_sale_price": Decimal(line.item.default_sale_price)} for line in chronic.lines.all()]
        if vat_enabled():  # paid in full, tax included when the shop charges it
            paid = sum((taxable + tax for *_, taxable, tax in compute_lines(lines)), Decimal("0.00"))
        else:
            paid = sum(((line["unit_sale_price"] * line["quantity"]).quantize(Decimal("0.01")) for line in lines), Decimal("0.00"))
        invoice = create_sales_draft_with_tax({"invoice_number": "DEMO-RX-001", "invoice_date": today - timedelta(days=13), "customer": customer,
                                               "selling_location": master["location"], "cashbox": master["cashboxes"][0], "paid_now": paid,
                                               "notes": f"روشتة {chronic.number}"}, lines, owner)
        pharmacy.link_dispense(chronic, invoice, owner)
        post_sales_invoice(invoice.pk, user=owner)

    def _workorders(self, master, staff, owner):
        """SVC-001: a workshop's week: devices in, on the bench, waiting for approval, ready, delivered, and one back under warranty."""

        from datetime import timedelta

        from django.utils import timezone

        from workorders import services as wo
        from workorders.models import Status, WorkOrder

        if not wo.is_workshop():
            return
        parts = [item for item in master["items"] if item.is_stock_tracked]
        labour = [item for item in master["items"] if not item.is_stock_tracked]
        customers = [customer for customer in master["customers"] if customer.customer_code != "WALK-IN"]
        if not (parts and labour and customers):
            return
        cashbox = next((box for box in master["cashboxes"] if box.is_default), master["cashboxes"][0]) if master["cashboxes"] else None
        today, now = timezone.localdate(), timezone.now()
        plan = (
            ("غسالة توشيبا 7 كيلو", "مش بتعصر وبتعمل صوت عالي", None, 0, ()),
            ("تكييف شارب 1.5 حصان", "مش بيبرّد", (Status.DIAGNOSED, Status.QUOTED), 3, ((labour[0], 1), (parts[0], 1))),
            ("ثلاجة كريازي", "الفريزر بيعمل ثلج زيادة", (Status.IN_REPAIR,), 7, ((labour[-1], 1),)),
            ("غسالة أطباق بوش", "مش بتسحب مياه", (Status.DIAGNOSED, Status.APPROVED, Status.IN_REPAIR, Status.READY), 2, ((labour[-1], 1), (parts[-1], 1))),
            ("ميكروويف شارب", "مش بيسخّن", (Status.IN_REPAIR, Status.READY), 10, ((labour[0], 1), (parts[0], 1))),
        )
        orders = []
        for n, (device, problem, path, days_ago, lines) in enumerate(plan):
            order = wo.receive({"customer": customers[n % len(customers)], "device": device, "problem": problem, "technician": staff if path else None,
                                "promised_on": today + timedelta(days=2 - days_ago // 2), "warranty_days": "30", "serial": f"SN-{4710 + n}"}, owner)
            WorkOrder.objects.filter(pk=order.pk).update(received_at=now - timedelta(days=days_ago))
            for item, quantity in lines:
                wo.add_line(order, item, owner, quantity=str(quantity))
            for status in path or ():
                wo.move(order, status, owner)
            orders.append(order)
        # The microwave went home ten days ago, paid in cash; the dishwasher is waiting at the counter.
        delivered = orders[-1]
        try:
            paid = wo.totals(delivered)["total"]
            wo.deliver(delivered, owner, paid_now=str(paid) if cashbox else "0", cashbox=cashbox)
            WorkOrder.objects.filter(pk=delivered.pk).update(delivered_at=now - timedelta(days=8), warranty_until=today + timedelta(days=22))
            delivered.refresh_from_db()
            back = wo.receive({"warranty_of": delivered, "device": delivered.device, "serial": delivered.serial, "problem": "رجع نفس العطل",
                               "technician": staff}, owner)
            wo.add_line(back, parts[0], owner, quantity="1", is_warranty=True)
        except ValidationError:
            pass  # a part out of stock: the demo keeps it ready instead

    def _floor(self, master, catalog, owner):
        """RESTO-002: a week of paid orders at different hours, and one waste adjustment. The dishes' ingredients come from _kitchen."""

        from datetime import datetime as _dt

        from inventory.services import adjust_stock
        from restaurant import services as floor
        from restaurant.models import DiningTable, Order
        from staff.services import save_employee

        dishes = self._dishes(master)
        raw = master["raw"]
        if not dishes or not raw:
            return
        self._kitchen(master, owner)  # already done before the month's sales; here for a demo filled without them
        waiter = save_employee({"name": catalog.staff[0], "title": catalog.staff[1]}, owner)
        cashbox = master["cashboxes"][0]
        tables = list(DiningTable.objects.order_by("sort_order", "name"))
        today = timezone.localdate()
        plan = ((1, 13, 0, 2, (0, 1)), (1, 14, 1, 4, (0, 2)), (2, 20, 2, 3, (1,)), (3, 21, 0, 2, (0, 0, 2)), (4, 13, None, 1, (2,)),
                (5, 20, 3, 5, (0, 1, 1)), (6, 21, None, 1, (1,)), (0, 13, 1, 2, (0,)))
        for days, hour, table, guests, picks in plan:
            if table is None:
                order = floor.open_order(owner, kind="takeaway", waiter=waiter)
            else:
                order = floor.open_order(owner, table=tables[table], guests=guests, waiter=waiter)
            for pick in picks:
                floor.add_item(order, dishes[pick % len(dishes)], owner)
            floor.pay(order, owner, cashbox=cashbox, tendered=Decimal("100000"))  # paid in cash
            closed = self._closing_moment(today, days, hour, timezone.now())
            Order.objects.filter(pk=order.pk).update(opened_at=closed - timedelta(minutes=40 + 5 * guests), closed_at=closed)
        # RS-05: the demo opens with a table in service: an open order, one part already with the kitchen and one still to send.
        from restaurant import demo as kitchen_demo

        kitchen_demo.seed_stations(catalog, owner)  # R4: the kitchen and the bar, so the kitchen screen has cards to show
        drink = master["items"][catalog.bar[0]] if catalog.bar else None
        live = floor.open_order(owner, table=tables[3], guests=3, waiter=waiter)
        floor.add_item(live, dishes[0], owner)
        floor.add_item(live, dishes[1 % len(dishes)], owner, 2)
        if drink is not None:
            floor.add_item(live, drink, owner, 3)
        floor.send_to_kitchen(live, owner)
        floor.add_item(live, dishes[2 % len(dishes)], owner)
        Order.objects.filter(pk=live.pk).update(opened_at=timezone.now() - timedelta(minutes=25))
        if drink is not None:  # a second table in service: older, so its card is red, with a dish voided after it went to the kitchen
            kitchen_demo.age_tickets(live, {"المطبخ": 11, "المشروبات": 4})
            second = floor.open_order(owner, table=tables[1], guests=2, waiter=waiter)
            floor.add_item(second, dishes[0], owner)
            floor.add_item(second, dishes[2 % len(dishes)], owner)
            floor.add_item(second, drink, owner, 2)
            floor.send_to_kitchen(second, owner)
            kitchen_demo.mark_ready(second, drink)
            kitchen_demo.void_after_firing(second, dishes[2 % len(dishes)], owner, "العميل غيّر الطلب")
            kitchen_demo.age_tickets(second, {"المطبخ": 17, "المشروبات": 7})
            Order.objects.filter(pk=second.pk).update(opened_at=timezone.now() - timedelta(minutes=30))
        adjust_stock(f"DEMO-WASTE-{today:%m%d}", today - timedelta(days=2), raw[0], master["location"], "out", "1", "هالك — تلف في الثلاجة", owner)
        driver = save_employee({"name": "محمود سعيد", "title": "مندوب توصيل"}, owner)  # RESTO-003: a delivery out with its driver and fee
        order = floor.open_order(owner, kind="delivery", customer=master["customers"][0], address="شارع النصر 12، مدينة نصر", delivery_fee="20")
        floor.add_item(order, dishes[0], owner, 2)
        floor.dispatch(order, driver, owner)
        floor.pay(order, owner, cashbox=cashbox, tendered=Decimal("100000"))
        closed = timezone.make_aware(_dt.combine(today - timedelta(days=1), time(21, 40)))
        Order.objects.filter(pk=order.pk).update(opened_at=closed - timedelta(minutes=55), dispatched_at=closed - timedelta(minutes=30), closed_at=closed)
        kitchen_demo.seed_modifiers(catalog, dishes, owner)  # R1a: last, so every order above is placed exactly as before
        kitchen_demo.seed_combo(catalog, dishes, master["items"], owner)  # R1b: after every order too, so no seeded figure moves

    def _restaurant_close_out(self, master, catalog, owner):
        """Restaurants close-out: every merged restaurant feature the floor above does not show, with a few records each
        (``restaurant.demo.seed_features``, through the services their screens use). Skipped when the kitchen or the tables are not there."""

        from restaurant import demo as restaurant_demo

        dishes = self._dishes(master)
        if dishes and master["raw"]:
            restaurant_demo.seed_features(master, catalog, dishes, owner)

    @staticmethod
    def _closing_moment(today, days, hour, now):
        """RS-04: when a seeded order was closed: ``days`` ago at ``hour``:15. Today's is never later than half an hour before
        ``now`` (the demo is prepared at any hour); if that falls before midnight it is dated yesterday at its own hour."""

        planned = timezone.make_aware(datetime.combine(today - timedelta(days=days), time(hour, 15)))
        if planned <= now - timedelta(minutes=30):
            return planned
        latest = now - timedelta(minutes=30)
        if timezone.localtime(latest).date() < today:
            return timezone.make_aware(datetime.combine(today - timedelta(days=1), time(hour, 15)))
        return latest

    #: Video finding 8: how long ago today's appointment started, and the earliest hour it is moved to.
    TODAY_APPOINTMENT_STARTED_MINUTES = 45
    WORKING_DAY_OPENS = 10

    def _appointments(self, master, staff, owner):
        from appointments.services import book
        from master_data.models import Item
        from medical import queue

        service = next((item for item in master["items"] if not item.is_stock_tracked), None)
        if service is None:
            service, _ = Item.objects.get_or_create(item_code="SRV-01", defaults={"item_name": "خدمة تركيب", "default_sale_price": 150, "is_stock_tracked": False})
        today, now = timezone.localdate(), timezone.localtime()
        # Video finding 8: where reception works a queue, the day's own appointment started a while ago, so checking it
        # in says «جاري» truthfully (it used to sit at 17:00 and still read «جاري» at nine in the morning). The clock,
        # not a fixed hour, decides, and before the working day opens it waits at the opening hour. Everywhere else
        # (a dentist, a lab, a vet, a centre, a school) nothing checks it in, so it stays the afternoon booking it was.
        started = now - timedelta(minutes=self.TODAY_APPOINTMENT_STARTED_MINUTES)
        if timezone.localtime(started).date() != today or started.hour < self.WORKING_DAY_OPENS:
            started = timezone.make_aware(datetime.combine(today, time(self.WORKING_DAY_OPENS)))
        for days, hour, customer in ((0, 17, 0), (1, 10, 1), (1, 13, 2), (2, 11, 3)):
            starts = timezone.make_aware(datetime.combine(today + timedelta(days=days), time(hour)))
            if days == 0 and queue.has_queue():
                starts = started
            book({"customer": master["customers"][customer], "employee": staff, "service": service,
                  "starts_at": starts, "duration_minutes": 60}, owner)

    def _patients(self, master, doctor, owner):
        from medical.services import file_for, save_profile, save_visit

        today = timezone.localdate()
        cards = (
            ({"date_of_birth": "1978-03-14", "gender": "male", "blood_type": "A+", "chronic_conditions": "ضغط مرتفع", "current_medications": "كونكور 5 مجم"},
             {"complaint": "صداع ودوخة", "blood_pressure": "150/95", "pulse": "84", "diagnosis": "ارتفاع ضغط الدم", "treatment": "متابعة الضغط يوميًا وتقليل الملح"}),
            ({"date_of_birth": "1990-11-02", "gender": "female", "blood_type": "O+", "allergies": "بنسلين"},
             {"complaint": "كحة وسخونية", "temperature": "38.2", "diagnosis": "التهاب حلق", "treatment": "مضاد حيوي بديل للبنسلين وراحة"}),
            ({"date_of_birth": "2015-06-20", "gender": "male", "blood_type": "B+"},
             {"complaint": "متابعة دورية", "weight": "32", "height": "135", "diagnosis": "حالة عامة جيدة", "treatment": "لا يوجد"}),
        )
        first = master["customers"][0]
        save_visit(first, {"complaint": "كشف أول مرة", "blood_pressure": "160/100", "diagnosis": "ارتفاع ضغط الدم", "treatment": "كونكور 5 مجم",
                           "visit_date": (today - timedelta(days=45)).isoformat(), "doctor": doctor}, owner)  # MED-002: a returning patient
        for customer, (profile, visit) in zip(master["customers"], cards):
            save_profile(file_for(customer), profile, owner)
            save_visit(customer, {**visit, "visit_date": (today - timedelta(days=7)).isoformat(),
                                  "follow_up_date": (today + timedelta(days=7)).isoformat(), "doctor": doctor}, owner)
        self._clinic_month(master, doctor, owner, today)
        self._dental(master, doctor, owner, today)
        self._lab(master, owner, today)
        self._physio(master, doctor, owner, today)
        self._queue(master, doctor, owner, today)

    def _queue(self, master, doctor, owner, today):
        """MED-007: a clinic's waiting list has today's booked patient in, one called and one waiting.

        Video finding 8: each situation of the day belongs to its own patient. The third customer is the walk-in with
        the doctor; the first is waiting, checked in for the appointment of his that already started (so the agenda's
        «جاري» is true); and the fourth is the one in a bed. Nobody is in three places at once."""

        from appointments.models import Appointment
        from medical import queue

        if not queue.has_queue():
            return
        # Only an appointment that has already started: a demo built before the day opens leaves it «محجوز» rather
        # than marking it «جاري» hours early (video finding 8).
        booked = Appointment.objects.filter(starts_at__date=today, starts_at__lte=timezone.now(),
                                            customer=master["customers"][0]).first()
        first = queue.check_in(master["customers"][2], owner, doctor=doctor)
        queue.check_in(master["customers"][0], owner, appointment=booked)
        queue.move(first, "called", owner)

    def _vet(self, master, doctor, owner, today):
        """MED-006: a vet's first customer owns a dog and a cat; the dog came twice."""

        from medical import vet
        from medical.services import save_visit

        if not vet.is_vet():
            return
        owner_customer = master["customers"][0]
        dog = vet.save_animal(owner_customer, {"name": "روكي", "species": "dog", "breed": "جيرمن شيبرد", "sex": "male",
                                               "date_of_birth": (today - timedelta(days=3 * 365)).isoformat(), "colour": "أسود وبني",
                                               "microchip": "956000012345678", "neutered": True}, owner)
        cat = vet.save_animal(owner_customer, {"name": "مشمش", "species": "cat", "breed": "شيرازي", "sex": "female",
                                         "date_of_birth": (today - timedelta(days=300)).isoformat(), "allergies": "بنسلين"}, owner)
        yearly = save_visit(owner_customer, {"animal": dog, "doctor": doctor, "visit_date": (today - timedelta(days=60)).isoformat(), "complaint": "تطعيم سنوي",
                                             "weight": "31", "diagnosis": "حالة عامة جيدة", "treatment": "تطعيم سعار + تطعيم خماسي"}, owner)
        save_visit(owner_customer, {"animal": dog, "doctor": doctor, "visit_date": (today - timedelta(days=5)).isoformat(), "complaint": "عرج في الرجل الشمال",
                                    "weight": "32", "diagnosis": "التواء بسيط", "treatment": "راحة 5 أيام ومسكن",
                                    "follow_up_date": (today + timedelta(days=5)).isoformat()}, owner)
        self._vaccinations(master, doctor, owner, today, dog, cat, yearly)

    def _vaccinations(self, master, doctor, owner, today, dog, cat, yearly):
        """M7 (HG-090): two vaccines and four doses: the dog's rabies shot of the yearly visit, the kitten's first FVRCP, a second owner's
        dog a week overdue for rabies and her cat due this week. Nothing is billed or posted."""

        from master_data.models import Item
        from medical import vaccines, vet

        item = Item.objects.filter(item_name="تطعيم سنوي", is_stock_tracked=False).first()
        rabies = vaccines.save_vaccine({"name_ar": "سعار", "name_en": "Rabies", "interval_days": "365", "item": item}, owner)
        trio = vaccines.save_vaccine({"name_ar": "ثلاثي القطط", "name_en": "FVRCP", "species": "cat", "interval_days": "365"}, owner)
        second = master["customers"][1]
        rex = vet.save_animal(second, {"name": "ريكس", "species": "dog", "breed": "روت وايلر", "sex": "male", "date_of_birth": (today - timedelta(days=5 * 365)).isoformat()}, owner)
        bella = vet.save_animal(second, {"name": "بيلا", "species": "cat", "breed": "سيامي", "sex": "female", "date_of_birth": (today - timedelta(days=4 * 365)).isoformat()}, owner)
        for animal, vaccine, days_ago, visit in ((dog, rabies, 60, yearly), (cat, trio, 30, None), (rex, rabies, 372, None), (bella, trio, 361, None)):
            vaccines.record(animal, {"vaccine": vaccine, "given_on": today - timedelta(days=days_ago), "given_by": doctor, "visit": visit,
                                     "batch": f"LOT-{vaccine.pk}{days_ago}"}, owner)

    def _physio(self, master, therapist, owner, today):
        """MED-005: a physiotherapy centre's first patient bought ten sessions and used three."""

        from medical import physio
        from sales.services import post_sales_invoice

        if not physio.is_physio():
            return
        session = next((item for item in master["items"] if not item.is_stock_tracked), None)
        if session is None:
            return
        package = physio.sell(master["customers"][0], {"service": session, "sessions": 10, "price": "3000", "notes": "خشونة ركبة"}, owner)
        post_sales_invoice(package.invoice.pk, owner)
        for days in (14, 10, 7):
            physio.use(package, owner, used_on=today - timedelta(days=days), therapist=therapist)

    def _lab(self, master, owner, today):
        """MED-004: a lab has its tests with normal ranges, and two days of results for its first patient."""

        from medical import lab

        if not lab.is_lab():
            return
        services = {item.item_name: item for item in master["items"] if not item.is_stock_tracked}
        tests = {}
        codes = {"هيموجلوبين": "HB", "سكر صائم": "GLU"}  # M9 (HG-092): two tests carry the analyzer's code, so the sample label shows them short
        for position, (name, unit, low, high, service) in enumerate((
                ("هيموجلوبين", "g/dL", "12", "16", "صورة دم كاملة"), ("كرات دم بيضاء", "×10³/µL", "4", "11", "صورة دم كاملة"),
                ("سكر صائم", "mg/dL", "70", "100", ""), ("إنزيم ALT", "U/L", "7", "56", "وظائف كبد"), ("فصيلة الدم", "", "", "", ""))):
            tests[name] = lab.save_test({"name": name, "code": codes.get(name, ""), "unit": unit, "low": low, "high": high, "service": services.get(service), "position": position}, owner)
        patient = master["customers"][0]
        lab.record_results(patient, today - timedelta(days=30), {tests["هيموجلوبين"]: ("11.2", ""), tests["سكر صائم"]: ("132", "")}, owner)
        lab.record_results(patient, today - timedelta(days=1), {tests["هيموجلوبين"]: ("12.8", ""), tests["كرات دم بيضاء"]: ("7.5", ""),
                                                                tests["سكر صائم"]: ("118", ""), tests["إنزيم ALT"]: ("31", ""),
                                                                tests["فصيلة الدم"]: ("", "A+")}, owner)

    def _dental(self, master, doctor, owner, today):
        """MED-003: a dental clinic's first patient has a chart and a plan in two stages, one step done."""

        from medical import dental

        if not dental.is_dental():
            return
        services = [item for item in master["items"] if not item.is_stock_tracked]
        if len(services) < 3:
            return
        checkup, root_canal, cleaning = services[:3]
        patient = master["customers"][0]
        for tooth, condition, notes in ((16, "caries", "تسوّس عميق"), (26, "filled", ""), (36, "root_canal", ""), (46, "missing", "خُلعت 2024"),
                                        (11, "crown", "")):
            dental.set_tooth(patient, tooth, condition, owner, notes)
        first = dental.plan_step(patient, {"service": cleaning, "stage": 1, "doctor": doctor}, owner)
        dental.plan_step(patient, {"service": root_canal, "tooth": 16, "stage": 2, "doctor": doctor}, owner)
        dental.plan_step(patient, {"service": checkup, "stage": 3, "doctor": doctor, "notes": "متابعة بعد العلاج"}, owner)
        dental.complete_step(first, owner, done_on=today - timedelta(days=7))

    def _clinic_month(self, master, doctor, owner, today):
        """MED-002: billed visits for the clinic report, and a follow-up that was missed."""

        from appointments.services import bill, book, set_status
        from medical.services import file_for, save_profile, save_visit
        from sales.pos_customers import quick_add_customer
        from sales.services import post_sales_invoice

        service = next((item for item in master["items"] if not item.is_stock_tracked), None)
        if service is not None:
            for days, customer in ((7, 0), (7, 1), (7, 2)):
                appointment = book({"customer": master["customers"][customer], "employee": doctor, "service": service,
                                    "starts_at": timezone.make_aware(datetime.combine(today - timedelta(days=days), time(10 + customer))),
                                    "duration_minutes": 30}, owner)
                set_status(appointment, "arrived", owner)
                post_sales_invoice(bill(appointment, owner).pk, owner)
            self._insured_visit(service, doctor, owner, today)
        missed, _ = quick_add_customer("سلمى حسن", "01000000105", owner)
        save_profile(file_for(missed), {"gender": "female", "date_of_birth": "1985-01-09", "chronic_conditions": "سكر"}, owner)
        save_visit(missed, {"complaint": "متابعة السكر", "diagnosis": "سكر من النوع الثاني", "treatment": "جلوكوفاج 500 مجم",
                            "visit_date": (today - timedelta(days=21)).isoformat(), "follow_up_date": (today - timedelta(days=6)).isoformat(),
                            "doctor": doctor}, owner)

    def _insured_visit(self, service, doctor, owner, today):
        """MED-008: an insurance company, an insured patient, and one visit billed as two invoices (posted, so it shows on the claim)."""

        from appointments.services import book, set_status
        from medical import insurance
        from sales.pos_customers import quick_add_customer
        from sales.services import post_sales_invoice

        if not insurance.is_insurance_install():
            return
        contract = insurance.save_contract({"name": "مصر للتأمين الصحي", "phone": "0223456789", "coverage_percent": "80", "claim_day": "5"}, owner)
        insured, _ = quick_add_customer("كريم فؤاد", "01000000106", owner)
        insurance.set_cover(insured, {"contract": contract, "member_number": "MI-204518"}, owner)
        appointment = book({"customer": insured, "employee": doctor, "service": service,
                            "starts_at": timezone.make_aware(datetime.combine(today - timedelta(days=3), time(12))), "duration_minutes": 30}, owner)
        set_status(appointment, "arrived", owner)
        bill = insurance.bill_insured(appointment, owner)
        for invoice in (bill.patient_invoice, bill.insurer_invoice):
            if invoice is not None:
                post_sales_invoice(invoice.pk, owner)

    #: CONTRACT-002: a bill of quantities per contracting sub-activity (code, item, unit, quantity, rate).
    BOQ = {
        "contracting.general": (("1", "خرسانة عادية للأساسات", "م³", "120", "1800"), ("2", "خرسانة مسلحة للهيكل", "م³", "450", "3200"),
                                ("3", "مباني طوب أحمر", "م²", "2200", "260"), ("4", "لياسة داخلية وخارجية", "م²", "5200", "95"),
                                ("5", "عزل أسطح", "م²", "600", "180")),
        "contracting.finishing": (("1", "معجون ودهانات بلاستيك", "م²", "3800", "85"), ("2", "أرضيات بورسلين", "م²", "900", "620"),
                                  ("3", "أسقف جبس بورد", "م²", "700", "380"), ("4", "سيراميك حوائط حمامات ومطابخ", "م²", "450", "420")),
        "contracting.electromechanical": (("1", "تأسيس كهرباء (نقطة)", "نقطة", "650", "450"), ("2", "تأسيس سباكة (نقطة)", "نقطة", "180", "900"),
                                          ("3", "توريد وتركيب تكييفات", "جهاز", "24", "24500"), ("4", "لوحات توزيع كهرباء", "لوحة", "12", "8500")),
        "contracting.infrastructure": (("1", "حفر وردم", "م³", "6000", "45"), ("2", "طبقة أساس سن", "م³", "2400", "420"),
                                       ("3", "رصف أسفلت", "م²", "9000", "140"), ("4", "توريد وتركيب بلدورة", "م.ط", "1800", "190")),
    }
    #: TRACK-ACTS W19: the children's stage fits the place (a nursery has no prep-school pupils).
    STAGES = {"nursery": "كي جي 1", "tutoring_center": "الصف الثالث الإعدادي", "private_tutor": "الصف الثالث الإعدادي"}
    #: Education video finding 9: a training or language centre's students are at the level of their group, not «خريجين» (graduates) in a current group.
    LEVEL_STAGES = ("المستوى الأول", "المستوى الثاني")
    LEVEL_STAGES_FOR = ("training", "languages")

    @staticmethod
    def _is_education():
        from education import services as edu

        return edu.is_education_install()

    def _students(self, master, teacher, owner):
        """EDU-001: courses from the catalog's services, three groups, parents with their children enrolled."""

        from education import services as edu
        from master_data.models import Customer
        from staff.services import save_employee

        if not edu.is_education_install():
            return  # the same catalog also serves a services business, which has no student files
        today = timezone.localdate()
        # Two courses, the ones that have groups. The catalog's third service (a placement test, a short course, a single class) stays an item:
        # it used to be made a monthly course too, with no group, and a language centre listed its 200-pound placement test as a monthly course.
        courses = [edu.save_course({"name": item.item_name, "fee": item.default_sale_price, "basis": "monthly", "item": item}, owner)
                   for item in [item for item in master["items"] if not item.is_stock_tracked][:2]]
        if not courses:
            return
        second = save_employee({"name": "أ. نادية فوزي", "title": teacher.title or "مدرسة"}, owner)
        # EDU-004: each group says how its teacher is paid: per class, a share of the fees, or a fixed month.
        plan = (
            (courses[0], "مجموعة السبت والثلاثاء", teacher, "قاعة 1", "sat,tue", time(16), 12, "percent", "40"),
            (courses[0], "مجموعة الأحد والأربعاء", second, "قاعة 2", "sun,wed", time(18), 12, "session", "120"),
            (courses[-1], "مجموعة الاثنين والخميس", teacher, "قاعة 1", "mon,thu", time(17), 10, "monthly", "800"),
        )
        groups = [edu.save_group({"course": course, "name": name, "teacher": who, "room": room, "days": days, "start_time": start,
                                  "duration_minutes": "90", "capacity": str(capacity), "starts_on": today - timedelta(days=40),
                                  "teacher_pay": pay_basis, "teacher_rate": rate}, owner)
                  for course, name, who, room, days, start, capacity, pay_basis, rate in plan]
        families = (
            ("محمد السيد (ولي أمر)", "01001234501", "الأب", ("يوسف محمد", "مريم محمد")),
            ("هالة عبد الرحمن (ولية أمر)", "01101234502", "الأم", ("عمر خالد",)),
            ("طارق فهمي (ولي أمر)", "01201234503", "الأب", ("سلمى طارق", "آدم طارق")),
            ("نجلاء حسن (ولية أمر)", "01501234504", "الأم", ("ليلى أحمد",)),
            ("إبراهيم سالم (ولي أمر)", "01001234505", "الأب", ("حمزة إبراهيم",)),
        )
        from education import demo as education_demo
        from settings_core.models import ClientProfile

        sub = getattr(ClientProfile.get_active(), "sub_activity_slug", "")
        stage = self.STAGES.get(sub, "الصف الثالث الإعدادي")
        students = []
        for parent, phone, relation, children in families:
            payer = Customer.objects.filter(phone=phone).first()
            for child in children:
                # A training or language centre's students sit at the level of the group they start in (groups[n % 2]: levels 1 and 2, set by
                # ``_levels`` below); everywhere else the kind of centre has one stage. Every student has a birth date that fits the centre.
                data = {"name": child, "stage": self.LEVEL_STAGES[len(students) % 2] if sub in self.LEVEL_STAGES_FOR else stage, "relation": relation,
                        "date_of_birth": education_demo.birth_date(sub, len(students), today)}
                data.update({"payer": payer} if payer else {"payer_name": parent, "payer_phone": phone})
                student = edu.save_student(data, owner)
                payer = student.payer
                students.append(student)
        for n, student in enumerate(students):
            # Brothers and sisters get 10% off; the first two groups share the students, the third takes a few.
            sibling = sum(1 for other in students if other.payer_id == student.payer_id) > 1
            edu.enroll(student, groups[n % 2], owner, start_date=today - timedelta(days=35), discount_percent="10" if sibling else "0")
            if n < 4:
                edu.enroll(student, groups[2], owner, start_date=today - timedelta(days=20))
        # ED-02: the scan screen only accepts a student from 30 minutes before their class until it ends, and the three classes
        # above meet at 16:00 to 18:00 on certain days, so a visitor at any other time only ever saw «ما لوش حصة دلوقتي». A group
        # with no start time is open all day and never late (``education.scan.in_window``), so a study hall like that, open every
        # day with every student enrolled, gives any card a class to scan into at any hour, whenever the demo is built or visited.
        # It is free (fee 0: billing skips it) and has no teacher or room, so nothing clashes with it. While one of the three
        # classes is on, a scan asks which of the two the student is at.
        hall = edu.save_group({"course": courses[0], "name": "قاعة المذاكرة (مفتوحة طوال اليوم)", "days": "sat,sun,mon,tue,wed,thu,fri", "capacity": "0",
                               "fee": "0", "starts_on": today - timedelta(days=40)}, owner)
        for student in students:
            edu.enroll(student, hall, owner, start_date=today - timedelta(days=35))
        # EDU-002: four weeks of attendance, with a few absences and late arrivals.
        from education import attendance

        for group in groups:
            for days_ago in range(28, -1, -1):
                day = today - timedelta(days=days_ago)
                if attendance.weekday(day) not in group.weekdays:
                    continue
                roster = list(attendance.roster_on(group, day))
                marks = {}
                for k, row in enumerate(roster):
                    if (k + days_ago) % 9 == 0:
                        marks[str(row.student_id)] = "absent"
                    elif (k + days_ago) % 11 == 0:
                        marks[str(row.student_id)] = "late"
                if roster:
                    attendance.take(group, owner, day, marks)
        # EDU-003: last month billed and mostly paid, this month billed; two parents still owe.
        from config.numbering import next_in_series
        from education import billing
        from sales.models import CustomerPayment
        from sales.services import record_customer_payment

        last_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        cashbox = next((box for box in master["cashboxes"] if box.is_default), master["cashboxes"][0]) if master["cashboxes"] else None
        for month, day in ((last_month, min(last_month + timedelta(days=2), today)), (today.replace(day=1), today)):
            try:
                invoices = billing.bill_month(month, owner, post=True, invoice_date=day)
            except ValidationError:
                continue  # nothing running that month
            if month == last_month and cashbox is not None:
                for invoice in invoices[:-2]:
                    record_customer_payment(next_in_series(CustomerPayment, "payment_number", "CP-"), day + timedelta(days=3), invoice.customer, cashbox,
                                            invoice.total_amount, owner, notes="مصروفات الشهر")
        # EDU-004: last month's teachers paid out of the cashbox; this month still owed.
        from education import pay

        if cashbox is not None:
            for row in pay.teacher_rows(last_month):
                if row["remaining"] > 0:
                    try:
                        pay.pay(row["teacher"], last_month, row["remaining"], cashbox, owner)
                    except ValidationError:
                        pass  # the cashbox cannot cover it: the demo shows it owed
        self._nursery_day(students, owner)
        self._levels(groups, students, owner)
        from education import demo as education_demo

        education_demo.seed_exams(groups, owner)  # E2: two exams with marks, in their own module
        education_demo.seed_showcase(groups, students, owner)  # E0: a certificate, group content and makeup seats (same module; never money)

    def _levels(self, groups, students, owner):
        """EDU-006: a language centre's groups teach levels 1 and 2 of the first course, and two students sat a placement test."""

        from education import levels
        from education.models import StudyGroup

        if not levels.is_levels_install():
            return
        StudyGroup.objects.filter(pk=groups[0].pk).update(level=1)
        StudyGroup.objects.filter(pk=groups[1].pk).update(level=2)
        StudyGroup.objects.filter(pk=groups[2].pk).update(level=1)
        course = groups[0].course
        levels.record_placement(students[0], {"course": course, "level": "1", "score": "18", "out_of": "50", "notes": "مبتدئ"}, owner)
        levels.record_placement(students[1], {"course": course, "level": "2", "score": "36", "out_of": "50", "notes": "مستوى محادثة جيد"}, owner)

    def _nursery_day(self, students, owner):
        """EDU-005: a nursery's door this morning — who may pick each child up, most children in, one already gone home.

        Each pickup person has a real full name and the relation in the relation field; the other parent is of the other gender. The
        arrivals are spread over the morning (``education_demo.arrival_time``) and never in the future."""

        from education import demo as education_demo
        from education import nursery

        if not nursery.is_nursery():
            return
        now = timezone.now()
        for n, student in enumerate(students):
            parent = student.payer
            nursery.save_person(student, {"name": parent.name.split(" (")[0], "relation": student.relation or "ولي الأمر", "phone": parent.phone}, owner)
            other_name, other_relation = education_demo.other_pickup_person(student, n)
            nursery.save_person(student, {"name": other_name, "relation": other_relation, "phone": f"0122{n:07d}"}, owner)
            if n == len(students) - 1:
                continue  # one child is not here yet
            arrived = education_demo.arrival_time(n, len(students) - 1, now)
            nursery.check_in(student, owner, brought_by=student.relation, at=arrived)
            if n == 0 and now - arrived > timedelta(hours=2):
                nursery.check_out(student, nursery.allowed(student).first(), owner, at=arrived + timedelta(hours=2))

    def _projects(self, master, owner):
        """CONTRACT-002: one project with a bill of quantities, terms, an advance,
        two certificates (one posted and collected, one draft), a subcontractor
        and a budget; one lump-sum project with a draft bill."""

        from projects import contract, costs
        from projects.models import ProjectPaymentKind
        from projects.services import bill_progress, issue_materials, save_project
        from purchases.services import post_purchase_invoice
        from sales.services import post_sales_invoice

        today = timezone.localdate()
        # Site materials: a well-stocked item (not the two kept short for the alerts), else a supply.
        stocked = [item for item in master["items"][:3] if item.is_stock_tracked] + master["raw"]
        boq = self.BOQ.get(master["catalog"].key)
        rows = (
            (3, "عمارة سكنية - التجمع", "التجمع الخامس، القاهرة الجديدة", "2500000", 60),
            (2, "مبنى مدرسة - المرحلة الأولى", "مدينة نصر", "1200000", 25),
        )
        made = []
        for n, (customer, name, site, value, started) in enumerate(rows):
            project = save_project({"name": name, "customer": master["customers"][customer], "site": site, "contract_value": value,
                                    "start_date": today - timedelta(days=started), "end_date": today + timedelta(days=180)}, owner)
            made.append(project)
            if stocked:
                issue_materials(project, owner, item=stocked[0], location=master["location"], quantity=5 - 2 * n,
                                operation_date=today - timedelta(days=3))
            if n == 0 and boq:
                lines = [contract.save_boq_line(project, owner, {"code": code, "description": text, "unit": unit, "quantity": qty, "rate": rate})
                         for code, text, unit, qty, rate in boq]
                contract.save_terms(project, owner, retention_rate="5", advance_recovery_rate="10")
                total = contract.boq_total(project)
                contract.receive_payment(project, owner, kind=ProjectPaymentKind.ADVANCE, cashbox=master["cashboxes"][0],
                                         amount=(total * Decimal("0.15")).quantize(Decimal("1")), payment_date=today - timedelta(days=started))
                first = contract.create_certificate(project, owner, certificate_date=today - timedelta(days=started), description="أعمال الشهر الأول",
                                                    quantities={line.pk: (line.quantity * Decimal("0.25")).quantize(Decimal("1")) for line in lines[:2]})
                post_sales_invoice(first.invoice_id, user=owner)
                contract.receive_payment(project, owner, kind=ProjectPaymentKind.COLLECTION, cashbox=master["cashboxes"][0],
                                         amount=contract.net_payable(first), payment_date=today - timedelta(days=started - 10))
                # CONTRACT-003: the second certificate is posted and still unpaid past the credit days, so it shows as overdue.
                second = contract.create_certificate(project, owner, certificate_date=today - timedelta(days=40), description="أعمال الشهر الثاني",
                                                     quantities={line.pk: (line.quantity * Decimal("0.45")).quantize(Decimal("1")) for line in lines[:3]})
                post_sales_invoice(second.invoice_id, user=owner)
                contract.create_certificate(project, owner, certificate_date=today, description="أعمال الشهر الثالث",
                                            quantities={line.pk: (line.quantity * Decimal("0.60")).quantize(Decimal("1")) for line in lines[:3]})
                if master["suppliers"]:
                    subcontract = costs.save_subcontract(project, owner, {"supplier": master["suppliers"][-1], "scope": f"مقاولة باطن: {lines[-1].description}",
                                                                          "value": contract.line_amount(lines[-1]) * Decimal("0.8"), "retention_rate": "5"})
                    bill = costs.bill_subcontract(subcontract, owner, amount=(contract.line_amount(lines[-1]) * Decimal("0.2")).quantize(Decimal("1")),
                                                  description="مستخلص 1", bill_date=today - timedelta(days=10))
                    post_purchase_invoice(bill.invoice_id, owner)
                costs.save_budget(project, owner, {"materials": (total * Decimal("0.35")).quantize(Decimal("1")),
                                                   "subcontract": (total * Decimal("0.15")).quantize(Decimal("1")),
                                                   "labour": (total * Decimal("0.2")).quantize(Decimal("1")),
                                                   "equipment": (total * Decimal("0.05")).quantize(Decimal("1"))})
                continue
            invoice = bill_progress(project, owner, amount=Decimal(value) * Decimal("0.2"), description="مستخلص رقم 1")
            if n == 0:
                post_sales_invoice(invoice.id, user=owner)
        from projects import demo

        won = demo.seed_tenders(owner, master["customers"])  # Contracting C13 (C8): a tender won (it makes a third project) and one lost
        if won is not None:
            made.append(won)  # last, so the variation order still goes on the project with the contract's bill of quantities
        self._project_files(made, owner)
        demo.seed_site_life(master, owner, made)  # Contracting C13: schedule, materials back from site, subcontract by quantities, requests, labour, equipment

    @staticmethod
    def _project_files(projects, owner):
        """Contracting C2a / C2b (HG-095) and C1 (HG-103): three documents, four days of daily reports and one approved
        variation order on the demo's projects, so «المستندات» و«اليوميات» و«أوامر التغيير» are not empty."""

        from projects import demo

        demo.seed(projects, owner)
        demo.seed_variations(projects, owner)  # Contracting C1 (HG-103): one approved variation order on the project with a bill of quantities

    def _contracts(self, master, owner):
        """SVC-002: a monthly contract billed for its past months (two posted, one still a draft) and a
        quarterly one with a visit a period that is due, so "bill what is due" has work to do."""

        from agreements.services import add_months, bill_due, save_contract
        from sales.services import post_sales_invoice

        today = timezone.localdate()
        services = [item for item in master["items"] if not item.is_stock_tracked]
        if not services:
            return
        monthly = next((item for item in services if "شهر" in item.item_name), services[-1])
        first = save_contract({"customer": master["customers"][3], "service": monthly, "amount": monthly.default_sale_price, "every": "month",
                               "starts_on": add_months(today, -2).replace(day=1)}, owner)
        for bill in bill_due(owner, contracts=[first])[:2]:
            post_sales_invoice(bill.invoice.id, user=owner)
        visited = master["customers"][2]
        if not visited.address:  # SVC-004: its visits are booked at the customer's address
            visited.address = "14 شارع مصدق، الدقي، الجيزة"
            visited.save(update_fields=["address"])
        save_contract({"customer": visited, "service": services[0], "amount": Decimal(services[0].default_sale_price) * 2,
                       "every": "quarter", "visits_per_period": 1, "description": "عقد زيارات دورية",
                       "starts_on": today - timedelta(days=10)}, owner)

    def _packages(self, master, owner):
        """SVC-003: a posted package with two sessions used, and one still on a draft invoice."""

        from agreements.packages import sell_package, use_session
        from sales.services import post_sales_invoice
        from staff.models import Employee

        today = timezone.localdate()
        services = [item for item in master["items"] if not item.is_stock_tracked]
        if not services:
            return
        staff = Employee.objects.filter(active=True).order_by("pk").first()
        first = sell_package({"customer": master["customers"][0], "service": services[0], "sessions": 6,
                              "price": (Decimal(services[0].default_sale_price) * 6 * Decimal("0.85")).quantize(Decimal("0.01")),
                              "expires_on": today + timedelta(days=90), "notes": "خصم 15% على الباقة"}, owner)
        post_sales_invoice(first.invoice.id, user=owner)
        for days in (9, 2):
            use_session(first, owner, used_on=today - timedelta(days=days), employee=staff)
        sell_package({"customer": master["customers"][1], "service": services[-1], "sessions": 4}, owner)

    def _hours(self, master, owner):
        """SVC-003: a week of hours for two customers; one customer's are billed on a draft invoice, one more hour after it."""

        from agreements.hours import bill_hours, log_time
        from staff.models import Employee

        today = timezone.localdate()
        services = [item for item in master["items"] if not item.is_stock_tracked]
        if not services:
            return
        staff = Employee.objects.filter(active=True).order_by("pk").first()
        work = ((6, 0, "2", "مراجعة المستندات"), (5, 1, "1.5", "اجتماع مع العميل"), (4, 0, "3", "إعداد التقرير"),
                (3, 1, "2.5", "تعديلات مطلوبة"), (2, 0, "1", "متابعة"))
        for days, customer, hours, description in work:
            log_time({"customer": master["customers"][customer], "service": services[0], "employee": staff, "hours": hours,
                      "worked_on": today - timedelta(days=days), "description": description}, owner)
        bill_hours(master["customers"][0], owner)
        log_time({"customer": master["customers"][0], "service": services[0], "employee": staff, "hours": "1", "worked_on": today,
                  "description": "مكالمة متابعة"}, owner)

    def _orders(self, master, owner):
        from manufacturing import orders
        from manufacturing.models import Recipe

        today = timezone.localdate()
        recipes = list(Recipe.objects.filter(product__in=master["items"], active=True).order_by("product__item_code"))
        for n, recipe in enumerate(recipes[:3]):
            order = orders.create_order({"recipe": recipe, "location": master["location"], "quantity": str(10 + 5 * n),
                                         "customer": master["customers"][3] if n == 0 else None, "due_date": today + timedelta(days=5 + n * 3),
                                         "labor_cost": "500", "overhead_cost": "200"}, owner)
            for _ in range(2 - n):  # two stages in, one stage in, not started
                try:  # HG-036: starting issues the materials; a short one stays planned (a real shortage on the board)
                    orders.advance(order, owner)
                except ValidationError:
                    break

    def _batches(self, master, owner):
        from batches.models import Batch
        from batches.services import register_batch, stock_on_hand

        today = timezone.localdate()
        on_hand = stock_on_hand([item.pk for item in master["items"]])
        # Two run out soon, so the expiry alerts have something true to say.
        for item, days in zip(master["items"], (25, 45, 300, 200, 400)):
            quantity = on_hand.get(item.pk) or Decimal("0")
            if Batch.objects.filter(item=item, production_run__isnull=False).exists():
                continue  # Manufacturing F14: a product made in the factory has the lots of its runs (F3), never one registered by hand
            if quantity > 0:
                register_batch(item=item, location=master["location"], batch_no=f"LOT-{item.item_code[-2:]}{today:%y%m}",
                               expiry_date=today + timedelta(days=days), quantity=quantity, received_on=today - timedelta(days=20), user=owner)
