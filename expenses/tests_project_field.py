"""«تسجيل مصروف» with an optional project: the unchanged record_expense, then the project page's own link_expense, both or neither."""

from decimal import Decimal as D
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from cashboxes.models import CashboxDirection, CashboxOperation
from entities.current import SESSION_KEY
from entities.models import Entity
from entities.services import main_entity
from hesba_testing.factories import make_cashbox, make_cashbox_movement
from permissions.models import RoleCode
from projects import costs, services
from projects.models import CostHeading, ProjectExpense, ProjectStatus
from projects.tests_contract import TODAY, ContractSetup, person

from .models import Expense, ExpenseCategory


class ExpenseProjectFieldTests(ContractSetup):
    def setUp(self):
        super().setUp()
        self.category = ExpenseCategory.objects.get(code="rent")
        make_cashbox_movement(self.cashbox, CashboxDirection.IN, "5000.00", movement_date=TODAY)
        self.client.force_login(self.owner)
        self.url = reverse("expenses:create")

    def data(self, **extra):
        return {"expense_date": TODAY.isoformat(), "category": str(self.category.pk), "cashbox": str(self.cashbox.pk), "amount": "1500.00",
                "payee": "", "description": "يومية نقاشين", "lang": "ar", **extra}

    def test_the_form_offers_the_project_and_its_heading(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'name="project"')
        self.assertContains(page, 'name="project_heading"')
        self.assertContains(page, "المشروع (اختياري)")
        self.assertContains(page, f"{self.project.code} · {self.project.name}")
        english = self.client.get(self.url, {"lang": "en"})
        self.assertContains(english, "Project (optional)")
        self.assertContains(english, "Project cost heading")

    def test_an_expense_with_a_project_is_linked_and_counted_in_its_cost(self):
        response = self.client.post(self.url, self.data(project=str(self.project.pk), project_heading=CostHeading.LABOUR))
        self.assertEqual(response.status_code, 302)
        expense = Expense.objects.get()
        link = ProjectExpense.objects.get()
        self.assertEqual((link.project, link.expense, link.heading, link.created_by), (self.project, expense, CostHeading.LABOUR, self.owner))
        self.assertEqual(costs.actual_by_heading(self.project)[CostHeading.LABOUR], D("1500.00"))
        self.assertEqual(services.summary(self.project)["expenses"], D("1500.00"))
        # the expense itself is the unchanged one: paid out of the cashbox, no other effect
        self.assertEqual((expense.amount, expense.cashbox, expense.cashbox_operation.status), (D("1500.00"), self.cashbox, "posted"))

    def test_an_expense_without_a_project_is_as_before(self):
        response = self.client.post(self.url, self.data())
        self.assertEqual(response.status_code, 302)
        self.assertEqual((Expense.objects.count(), ProjectExpense.objects.count()), (1, 0))

    def test_a_chosen_project_needs_its_heading(self):
        response = self.client.post(self.url, self.data(project=str(self.project.pk)))
        self.assertEqual(response.status_code, 200)
        self.assertIn("project_heading", response.context["form"].errors)
        self.assertEqual((Expense.objects.count(), CashboxOperation.objects.filter(reason__contains="يومية").count()), (0, 0))
        english = self.client.post(self.url + "?lang=en", self.data(project=str(self.project.pk), lang="en"))
        self.assertContains(english, "Choose the project cost heading.")

    def test_a_refused_link_leaves_no_expense_behind(self):
        refusal = ValidationError("refused")
        with patch("projects.services.link_expense", side_effect=refusal):
            response = self.client.post(self.url, self.data(project=str(self.project.pk), project_heading=CostHeading.OTHER))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "refused")
        self.assertEqual((Expense.objects.count(), ProjectExpense.objects.count(), CashboxOperation.objects.count()), (0, 0, 0))

    def test_a_finished_project_is_not_offered_or_accepted(self):
        self.project.status = ProjectStatus.DONE
        self.project.save()
        self.assertNotContains(self.client.get(self.url), f"{self.project.code} · {self.project.name}")
        response = self.client.post(self.url, self.data(project=str(self.project.pk), project_heading=CostHeading.OTHER))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Expense.objects.count(), 0)

    def test_without_the_projects_permission_the_field_is_hidden_and_ignored(self):
        accountant = person(RoleCode.ACCOUNTANT, "cf5_accountant")  # records expenses, may not manage projects
        other = Client()
        other.force_login(accountant)
        page = other.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="project"')
        response = other.post(self.url, self.data(project=str(self.project.pk), project_heading=CostHeading.OTHER))
        self.assertEqual(response.status_code, 302)
        self.assertEqual((Expense.objects.count(), ProjectExpense.objects.count()), (1, 0))

    def test_with_the_projects_module_off_the_field_is_hidden(self):
        from settings_core.models import FeatureFlag
        from settings_core.setup_services import module_flag_code

        FeatureFlag.objects.filter(code=module_flag_code("projects")).update(enabled=False)
        self.assertNotContains(self.client.get(self.url), 'name="project"')

    def test_only_this_entitys_cashboxes_can_carry_a_project_expense(self):
        other = Entity.objects.create(code="E2", name_ar="شركة تانية")
        foreign = make_cashbox(cashbox_code="FAR", entity=other)
        session = self.client.session
        session[SESSION_KEY] = main_entity().pk  # working in the main entity
        session.save()
        response = self.client.post(self.url, self.data(cashbox=str(foreign.pk), project=str(self.project.pk), project_heading=CostHeading.OTHER))
        self.assertEqual(response.status_code, 200)
        self.assertIn("cashbox", response.context["form"].errors)
        self.assertEqual((Expense.objects.count(), ProjectExpense.objects.count()), (0, 0))
