"""«أكتر من مصروف» (several expenses from one screen) and the expense register filtered by project.

The lines go through the unchanged ``record_expense`` (and ``link_expense`` for a project), one transaction for the lot, on the single screen's
own URL (``/expenses/new/?many=1``) so the custody fence and every permission check are the same."""

from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from cashboxes.models import CashboxDirection, CashboxMovement
from expenses.tests_custody import CustodySetup
from hesba_testing.factories import make_cashbox, make_cashbox_movement
from projects import services
from projects.models import CostHeading, ProjectExpense, ProjectStatus
from projects.tests_contract import TODAY, ContractSetup

from .models import Expense, ExpenseCategory


def lines_data(rows, **header):
    """The POST of the page: header fields, the formset's management form, then one dict of fields per line (a missing field is empty)."""

    data = {"lang": "ar", "many": "1", "lines-TOTAL_FORMS": str(len(rows)), "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0", "lines-MAX_NUM_FORMS": "30"}
    data.update(header)
    for index, row in enumerate(rows):
        for name, value in row.items():
            data[f"lines-{index}-{name}"] = value
    return data


class ManyExpensesTests(ContractSetup):
    def setUp(self):
        super().setUp()
        self.rent = ExpenseCategory.objects.get(code="rent")
        self.other = ExpenseCategory.objects.filter(active=True).exclude(pk=self.rent.pk).first()
        make_cashbox_movement(self.cashbox, CashboxDirection.IN, "5000.00", movement_date=TODAY)
        self.client.force_login(self.owner)
        self.url = reverse("expenses:create") + "?many=1"

    def header(self):
        return {"expense_date": TODAY.isoformat(), "cashbox": str(self.cashbox.pk)}

    def line(self, category=None, amount="100", description="بيان", **extra):
        return {"category": str((category or self.rent).pk), "amount": amount, "description": description, **extra}

    def test_the_page_offers_the_lines_and_the_single_screen_offers_the_way_to_it(self):
        page = self.client.get(self.url)
        self.assertContains(page, "data-expense-lines")
        self.assertContains(page, 'name="lines-0-amount"')
        self.assertNotContains(page, 'name="lines-1-amount"')  # it opens with one line, not a table of empty rows
        self.assertEqual(page.content.decode().count("op-expense-line"), 1)
        self.assertContains(page, "data-add-expense-line")
        self.assertContains(page, "+ مصروف جديد")
        self.assertContains(page, "data-remove-expense-line")  # shipped hidden; the script shows it once there is a second line
        self.assertContains(page, 'name="lines-0-project"')  # an owner may link a project
        self.assertContains(page, "expense_lines.js")
        self.assertContains(self.client.get(reverse("expenses:create")), "data-expense-many")
        self.assertContains(self.client.get(reverse("expenses:list")), "data-expense-many")

    def test_several_lines_are_recorded_each_as_an_ordinary_expense_and_empty_lines_are_skipped(self):
        before = CashboxMovement.objects.count()
        response = self.client.post(self.url, lines_data([
            self.line(self.rent, "1500", "إيجار", payee="المالك"), {}, self.line(self.other, "250.50", "مواصلات")], **self.header()))
        self.assertEqual(response.status_code, 302)
        first, second = Expense.objects.order_by("pk")
        self.assertEqual((first.category, first.amount, first.payee, first.cashbox, first.expense_date), (self.rent, D("1500.00"), "المالك", self.cashbox, TODAY))
        self.assertEqual((second.category, second.amount, second.description), (self.other, D("250.50"), "مواصلات"))
        self.assertTrue(all(e.cashbox_operation.status == "posted" for e in (first, second)))
        self.assertEqual(CashboxMovement.objects.count(), before + 2)  # one movement per expense, out of the cashbox

    def test_a_line_with_a_project_is_linked_to_it_and_the_others_are_not(self):
        response = self.client.post(self.url, lines_data([
            self.line(amount="400", project=str(self.project.pk), project_heading=CostHeading.LABOUR), self.line(amount="60")], **self.header()))
        self.assertEqual(response.status_code, 302)
        link = ProjectExpense.objects.get()
        self.assertEqual((link.project, link.expense.amount, link.heading), (self.project, D("400.00"), CostHeading.LABOUR))
        self.assertEqual(Expense.objects.count(), 2)

    def test_one_bad_line_records_nothing(self):
        before = (Expense.objects.count(), CashboxMovement.objects.count())
        response = self.client.post(self.url, lines_data([self.line(amount="100"), self.line(amount="0", description="غلط"),
                                                          self.line(amount="100")], **self.header()))
        self.assertEqual(response.status_code, 200)
        self.assertEqual((Expense.objects.count(), CashboxMovement.objects.count()), before)

    def test_a_line_the_service_refuses_rolls_the_earlier_lines_back_and_names_the_line(self):
        before = (Expense.objects.count(), CashboxMovement.objects.count())
        response = self.client.post(self.url, lines_data([self.line(amount="100"), self.line(amount="999999")], **self.header()))  # more than the cashbox holds
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "السطر 2")
        self.assertEqual((Expense.objects.count(), CashboxMovement.objects.count()), before)

    def test_a_refused_line_is_named_by_its_place_on_the_screen_even_with_an_empty_line_above_it(self):
        response = self.client.post(self.url, lines_data([{}, self.line(amount="999999")], **self.header()))  # the first line is empty
        self.assertContains(response, "السطر 2")
        self.assertNotContains(response, "السطر 1:")

    def test_the_form_comes_back_with_the_lines_that_were_sent_not_with_extra_empty_ones(self):
        response = self.client.post(self.url, lines_data([self.line(amount="0", description="غلط"), self.line(amount="50")], **self.header()))
        page = response.content.decode()
        self.assertEqual(page.count("op-expense-line"), 2)
        self.assertNotIn('name="lines-2-amount"', page)

    def test_the_script_adds_removes_and_renumbers_lines(self):
        import pathlib

        from django.conf import settings

        script = (pathlib.Path(settings.BASE_DIR) / "static/hesba/js/expense_lines.js").read_text(encoding="utf-8")
        for needle in ("data-remove-expense-line", "function renumber", "function removeLine", "lines-' + index + '-", "total.value = String(all.length)"):
            self.assertIn(needle, script)

    def test_a_project_without_its_heading_is_refused_and_nothing_is_recorded(self):
        response = self.client.post(self.url, lines_data([self.line(project=str(self.project.pk))], **self.header()))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "اختار بند المشروع")
        self.assertEqual(Expense.objects.count(), 0)

    def test_no_line_at_all_is_refused(self):
        response = self.client.post(self.url, lines_data([{}, {}], **self.header()))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "اكتب مصروف واحد على الأقل")
        self.assertEqual(Expense.objects.count(), 0)

    def test_the_single_screen_is_unchanged(self):
        response = self.client.post(reverse("expenses:create"), {
            "expense_date": TODAY.isoformat(), "category": str(self.rent.pk), "cashbox": str(self.cashbox.pk), "amount": "300", "payee": "", "description": "واحد", "lang": "ar"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Expense.objects.get().amount, D("300.00"))

    def test_someone_who_may_not_record_expenses_cannot_use_it(self):
        from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
        from permissions.models import RoleCode

        waiter = make_user(username="many_waiter")
        make_user_profile(user=waiter, role=make_seeded_role(RoleCode.WAITER))
        self.client.force_login(waiter)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, lines_data([self.line()], **self.header())).status_code, 403)
        self.assertEqual(Expense.objects.count(), 0)


class ExpenseRegisterByProjectTests(ContractSetup):
    def setUp(self):
        super().setUp()
        self.rent = ExpenseCategory.objects.get(code="rent")
        make_cashbox_movement(self.cashbox, CashboxDirection.IN, "9000.00", movement_date=TODAY)
        self.second = services.save_project({"name": "فيلا الورد", "customer": self.customer}, self.owner)
        self.client.force_login(self.owner)
        post = lambda **extra: self.client.post(reverse("expenses:create") + "?many=1", lines_data(
            [{"category": str(self.rent.pk), "amount": extra.pop("amount"), "description": extra.pop("description"), **extra}],
            expense_date=TODAY.isoformat(), cashbox=str(self.cashbox.pk)))
        post(amount="1000", description="عمالة العمارة", project=str(self.project.pk), project_heading=CostHeading.LABOUR)
        post(amount="300", description="عمالة الفيلا", project=str(self.second.pk), project_heading=CostHeading.LABOUR)
        post(amount="50", description="مصروف عام")
        self.url = reverse("expenses:list")

    def test_the_register_offers_the_project_filter_and_the_summary_by_project(self):
        page = self.client.get(self.url)
        self.assertContains(page, "data-project-filter")
        self.assertContains(page, f"{self.project.code} · {self.project.name}")
        self.assertContains(page, "data-by-project")
        self.assertContains(page, "المصروفات حسب المشروع")
        self.assertContains(page, "من غير مشروع")

    def test_filtering_by_a_project_lists_its_expenses_only_and_totals_them(self):
        page = self.client.get(self.url, {"project": str(self.project.pk)})
        self.assertContains(page, "عمالة العمارة")
        self.assertNotContains(page, "عمالة الفيلا")
        self.assertNotContains(page, "مصروف عام")
        self.assertEqual(page.context["total"], D("1000.00"))

    def test_a_closed_project_is_still_in_the_filter(self):
        self.second.status = ProjectStatus.DONE
        self.second.save(update_fields=["status"])
        page = self.client.get(self.url, {"project": str(self.second.pk)})
        self.assertContains(page, f"{self.second.code} · {self.second.name}")
        self.assertContains(page, "عمالة الفيلا")
        self.assertNotContains(page, "عمالة العمارة")

    def test_a_project_filter_hides_the_company_wide_notes_and_a_bad_value_is_ignored(self):
        self.assertEqual(self.client.get(self.url, {"project": "999999"}).context["total"], D("1350.00"))
        self.assertNotContains(self.client.get(self.url, {"project": str(self.project.pk)}), "data-expense-outside")

    def test_someone_who_cannot_see_projects_gets_no_project_filter(self):
        from hesba_testing.factories import make_user, make_user_profile
        from permissions.role_services import create_role

        role = create_role(name_ar="مراجع مصروفات", codes=["cashboxes.view_expenses"], actor=self.owner)
        viewer = make_user(username="reg_viewer")
        make_user_profile(user=viewer, role=role)
        self.client.force_login(viewer)
        page = self.client.get(self.url, {"project": str(self.project.pk)})
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "data-project-filter")
        self.assertNotContains(page, "data-by-project")
        self.assertEqual(page.context["total"], D("1350.00"))  # the filter value is ignored, not applied

    def test_the_accountant_gets_the_project_filter_like_the_projects_screens_allow(self):
        from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
        from permissions.models import RoleCode

        accountant = make_user(username="reg_accountant")
        make_user_profile(user=accountant, role=make_seeded_role(RoleCode.ACCOUNTANT))
        self.client.force_login(accountant)
        page = self.client.get(self.url, {"project": str(self.project.pk)})
        self.assertContains(page, "data-project-filter")
        self.assertEqual(page.context["total"], D("1000.00"))

    def test_the_live_total_is_written_with_a_thousands_comma(self):
        import pathlib

        from django.conf import settings

        script = (pathlib.Path(settings.BASE_DIR) / "static/hesba/js/expense_lines.js").read_text(encoding="utf-8")
        self.assertNotIn("toFixed(2);", script.split("function money")[1].split("function sum")[1])  # the total goes through money()
        self.assertIn("textContent = money(all)", script)


class ManyExpensesCustodyTests(CustodySetup):
    """A custody user (fenced to the expenses pages) is the screen's main audience: it must open for them, on their cashbox only."""

    def url(self):
        return reverse("expenses:create") + "?many=1"

    def data(self, rows, box=None):
        return lines_data(rows, expense_date=timezone.localdate().isoformat(), cashbox=str((box or self.custody_box).pk))

    def row(self, amount="100"):
        return {"category": str(self.category.pk), "amount": amount, "description": "نقل"}

    def test_the_custody_user_opens_it_and_records_two_lines_on_their_cashbox(self):
        self.assertEqual(self.client.get(self.url()).status_code, 200)
        before = self.moves()
        response = self.client.post(self.url(), self.data([self.row("100"), self.row("50")]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Expense.objects.filter(cashbox=self.custody_box).count(), 2)
        self.assertEqual(self.moves(), before + 2)

    def test_a_line_on_another_cashbox_rolls_the_whole_batch_back(self):
        before = (Expense.objects.count(), self.moves())
        response = self.client.post(self.url(), self.data([self.row("100"), self.row("50")], box=self.main_box))
        self.assertIn(response.status_code, (200, 403))
        self.assertEqual((Expense.objects.count(), self.moves()), before)
