"""HG-155: «الموظفين على المشاريع» has its own entry in the menu (it was only a button inside the payroll screen)."""

from django.test import TestCase
from django.urls import reverse

from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode
from reports.tests_dashboard import prepared_client

LINK = 'href="%s' % reverse("payroll:assignments")
WITH = "customers,suppliers,items_services,sales_operations,purchases,inventory,cashboxes,expenses,employees_technicians,reports"
WITHOUT = "customers,suppliers,items_services,sales_operations,purchases,inventory,cashboxes,expenses,reports"


def person(role, username):
    user = make_user(username=username)
    make_user_profile(user=user, role=make_seeded_role(role))
    return user


class MenuEntryTests(TestCase):
    def shown_to(self, user, modules):
        prepared_client("commercial", "fashion", modules=modules)
        self.client.force_login(user)
        return LINK in self.client.get(reverse("expenses:list") + "?lang=ar").content.decode()

    def test_the_owner_and_the_manager_see_it_when_the_module_is_on(self):
        self.assertTrue(self.shown_to(person(RoleCode.OWNER, "nav_owner"), WITH))

    def test_the_manager_sees_it_too(self):
        self.assertTrue(self.shown_to(person(RoleCode.MANAGER, "nav_manager"), WITH))

    def test_a_cashier_does_not_see_it(self):
        self.assertFalse(self.shown_to(person(RoleCode.CASHIER, "nav_cashier"), WITH))

    def test_nobody_sees_it_when_the_module_is_off(self):
        self.assertFalse(self.shown_to(person(RoleCode.OWNER, "nav_owner_off"), WITHOUT))
