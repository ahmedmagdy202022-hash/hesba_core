"""HG-155 (Ahmed's decision): a manager fences the people under them only. Not themselves, not another manager, not the owner; the owner fences anyone."""

from django.core.exceptions import ValidationError

from cashboxes import access
from hesba_testing.factories import make_seeded_role, make_user, make_user_profile
from permissions.models import RoleCode

from . import custody
from .models import ExpenseCustody
from .tests_custody import CustodySetup


def person(role, username):
    user = make_user(username=username)
    make_user_profile(user=user, role=make_seeded_role(role))
    return user


class ManagerLevelTests(CustodySetup):
    def setUp(self):
        super().setUp()
        custody.take_back(ExpenseCustody.objects.get().pk, self.owner)
        self.manager = person(RoleCode.MANAGER, "lvl_manager")
        self.other_manager = person(RoleCode.MANAGER, "lvl_manager2")
        self.clerk = person(RoleCode.CASHIER, "lvl_clerk")

    def test_a_manager_fences_the_people_under_them(self):
        custody.give(self.clerk, self.main_box, self.manager)
        self.assertTrue(ExpenseCustody.objects.filter(user=self.clerk).exists())
        custody.take_back(ExpenseCustody.objects.get(user=self.clerk).pk, self.manager)
        self.assertFalse(ExpenseCustody.objects.filter(user=self.clerk).exists())

    def test_a_manager_cannot_fence_themselves_or_another_manager(self):
        for target in (self.manager, self.other_manager):
            with self.assertRaises(ValidationError):
                custody.give(target, self.main_box, self.manager)
        self.assertFalse(ExpenseCustody.objects.exists())

    def test_the_owner_fences_a_manager_and_only_the_owner_takes_it_back(self):
        custody.give(self.other_manager, self.main_box, self.owner)
        with self.assertRaises(ValidationError):
            custody.take_back(ExpenseCustody.objects.get().pk, self.manager)
        self.assertTrue(ExpenseCustody.objects.exists())
        custody.take_back(ExpenseCustody.objects.get().pk, self.owner)
        self.assertFalse(ExpenseCustody.objects.exists())

    def test_the_cashbox_form_follows_the_same_rule(self):
        added, _ = access.set_users(self.main_box, [self.clerk], self.manager)
        self.assertEqual(added, [self.clerk])
        for target in (self.manager, self.other_manager):
            with self.assertRaises(ValidationError):
                access.set_users(self.main_box, [self.clerk, target], self.manager)
        self.assertEqual(access.users_of(self.main_box), [self.clerk])
        access.set_users(self.main_box, [self.clerk, self.other_manager], self.owner)  # the owner may
        with self.assertRaises(ValidationError):  # a manager cannot unlink another manager either
            access.set_users(self.main_box, [self.clerk], self.manager)
        access.set_users(self.main_box, [self.clerk, self.other_manager], self.manager)  # untouched links are no change

    def test_the_custody_page_offers_a_manager_only_the_people_under_them(self):
        self.client.force_login(self.manager)
        page = self.client.get("/expenses/custody/?lang=ar")
        users = [u.username for u in page.context["users"]]
        self.assertIn("lvl_clerk", users)
        self.assertNotIn("lvl_manager", users)
        self.assertNotIn("lvl_manager2", users)
        self.client.post("/expenses/custody/", {"user": self.other_manager.pk, "cashbox": self.main_box.pk, "lang": "ar"})
        self.assertFalse(ExpenseCustody.objects.exists())
        self.client.force_login(self.owner)
        users = [u.username for u in self.client.get("/expenses/custody/?lang=ar").context["users"]]
        self.assertIn("lvl_manager2", users)
