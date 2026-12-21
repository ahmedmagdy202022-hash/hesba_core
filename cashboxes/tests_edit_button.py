"""The «تعديل» button on the cashbox list and the cashbox page: the way to the edit form (and its «مين بيستخدم الخزنة دي» section).

Shown to whoever may manage cashboxes (the owner and the manager) and to nobody else. The form itself is the existing master-data one."""

from django.test import TestCase
from django.urls import reverse

from hesba_testing.factories import make_cashbox, make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode
from reports.tests_dashboard import prepared_client


def person(role, username):
    user = make_user(username=username)
    make_user_profile(user=user, role=make_seeded_role(role))
    return user


class CashboxEditButtonTests(TestCase):
    def setUp(self):
        prepared_client()
        self.box = make_cashbox(cashbox_code="CB-EDIT", name_ar="خزنة التعديل")
        self.edit_url = reverse("master_data:edit", kwargs={"entity": "cashboxes", "pk": self.box.pk})

    def pages(self):
        return {
            "list": self.client.get(reverse("cashboxes:list")),
            "detail": self.client.get(reverse("cashboxes:detail", args=[self.box.pk])),
        }

    def test_the_owner_and_the_manager_get_the_button_on_both_screens(self):
        for role in (RoleCode.OWNER, RoleCode.MANAGER):
            with self.subTest(role=role):
                self.client.force_login(person(role, f"eb_{role}"))
                for name, response in self.pages().items():
                    self.assertEqual(response.status_code, 200)
                    page = response.content.decode()
                    self.assertIn("data-edit-cashbox", page, name)
                    self.assertIn(self.edit_url, page, name)

    def test_someone_who_cannot_manage_cashboxes_gets_no_button(self):
        self.client.force_login(person(RoleCode.CASHIER, "eb_cashier"))
        for name, response in self.pages().items():
            self.assertEqual(response.status_code, 200, name)
            self.assertNotIn("data-edit-cashbox", response.content.decode(), name)
            self.assertNotIn(self.edit_url, response.content.decode(), name)

    def test_the_button_opens_the_form_with_the_users_section(self):
        self.client.force_login(person(RoleCode.MANAGER, "eb_manager"))
        response = self.client.get(self.edit_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "مين بيستخدم الخزنة دي")
        self.assertContains(response, "خزنة التعديل")

    def test_the_button_is_english_when_the_page_is(self):
        self.client.force_login(person(RoleCode.OWNER, "eb_owner_en"))
        page = self.client.get(reverse("cashboxes:detail", args=[self.box.pk]) + "?lang=en").content.decode()
        self.assertIn("data-edit-cashbox", page)
        self.assertIn("Edit</a>", page)
