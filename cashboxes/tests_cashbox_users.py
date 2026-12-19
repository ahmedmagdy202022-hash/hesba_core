"""HG-154: the users linked to a cashbox (set on the cashbox's own form) see and pay from their cashboxes only.

Several users may share a cashbox, a user may have several, the owner is never limited, an expenses-only custody (HG-144) wins over a
link, and a user linked to none is not limited. The boxes only their own screens move (``HELD_KINDS``) are not refused."""

import contextlib
import importlib
import io
from decimal import Decimal as D

from django.apps import apps as django_apps
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from cashboxes.access import allowed_cashbox_ids, set_users, users_of
from cashboxes.models import Cashbox, CashboxDirection, CashboxKind, CashboxMovement, CashboxMovementType, CashboxUser
from expenses import custody
from expenses.models import ExpenseCustody
from expenses.tests_custody import CustodySetup
from hesba_testing.factories import make_cashbox, make_cashbox_movement, make_user, make_user_profile

TODAY = timezone.localdate()
CODES = ["cashboxes.view_expenses", "cashboxes.record_expenses", "cashboxes.move_cash", "cashboxes.view_cashboxes"]


class CashboxUsersTests(CustodySetup):
    def setUp(self):
        super().setUp()
        from permissions.role_services import create_role

        custody.take_back(ExpenseCustody.objects.get().pk, self.owner)  # the base class gave a fenced custody: start with none
        self.role = create_role(name_ar="محاسب", codes=CODES, actor=self.owner)
        self.custodian.hesba_profile.role = self.role
        self.custodian.hesba_profile.save()
        self.second = make_user(username="cust_second")
        make_user_profile(user=self.second, role=self.role)
        self.third_box = make_cashbox(cashbox_code="CB-THIRD", name_ar="خزنة تالتة")
        make_cashbox_movement(self.third_box, CashboxDirection.IN, D("500"), movement_date=TODAY - timezone.timedelta(days=1))

    def ids(self, user):
        return allowed_cashbox_ids(user, fresh=True)

    def pay(self, user, box, amount="10"):
        from expenses.services import record_expense

        return record_expense(category=self.category, cashbox=box, amount=D(amount), expense_date=TODAY, description="y", user=user, payee="x")

    # -- who is limited --------------------------------------------------------------------------------------------------

    def test_a_user_linked_to_nothing_is_not_limited(self):
        self.assertIsNone(self.ids(self.custodian))

    def test_a_user_may_have_several_cashboxes_and_only_those(self):
        set_users(self.custody_box, [self.custodian], self.owner)
        set_users(self.third_box, [self.custodian], self.owner)
        self.assertEqual(self.ids(self.custodian), frozenset([self.custody_box.pk, self.third_box.pk]))
        self.pay(self.custodian, self.custody_box)
        self.pay(self.custodian, self.third_box)
        with self.assertRaises(PermissionDenied):
            self.pay(self.custodian, self.main_box)

    def test_several_users_may_share_a_cashbox_and_each_keeps_their_own_limit(self):
        set_users(self.custody_box, [self.custodian, self.second], self.owner)
        set_users(self.third_box, [self.second], self.owner)
        self.assertEqual(self.ids(self.custodian), frozenset([self.custody_box.pk]))
        self.assertEqual(self.ids(self.second), frozenset([self.custody_box.pk, self.third_box.pk]))
        self.assertEqual([u.pk for u in users_of(self.custody_box)], sorted([self.custodian.pk, self.second.pk], key=lambda pk: {self.custodian.pk: "cust_site", self.second.pk: "cust_second"}[pk]))
        with self.assertRaises(PermissionDenied):
            self.pay(self.custodian, self.third_box)  # shared one box only, not the other

    def test_the_owner_is_never_limited_and_cannot_be_linked(self):
        with self.assertRaises(ValidationError):
            set_users(self.custody_box, [self.owner], self.owner)
        self.assertFalse(CashboxUser.objects.exists())
        self.assertIsNone(self.ids(self.owner))
        self.pay(self.owner, self.main_box)

    def test_an_expenses_custody_wins_over_a_link(self):
        set_users(self.third_box, [self.custodian], self.owner)
        custody.give(self.custodian, self.custody_box, self.owner)
        self.assertEqual(self.ids(self.custodian), frozenset([self.custody_box.pk]))
        with self.assertRaises(PermissionDenied):
            self.pay(self.custodian, self.third_box)

    def test_unlinking_from_every_cashbox_makes_the_user_unlimited_again(self):
        set_users(self.custody_box, [self.custodian], self.owner)
        set_users(self.custody_box, [], self.owner)
        self.assertIsNone(self.ids(self.custodian))
        self.pay(self.custodian, self.main_box)

    def test_an_inactive_cashbox_takes_no_users_and_nothing_is_written(self):
        self.third_box.active = False
        self.third_box.save()
        with self.assertRaises(ValidationError):
            set_users(self.third_box, [self.custodian], self.owner)
        self.assertFalse(CashboxUser.objects.exists())

    def test_linking_and_unlinking_are_audited(self):
        set_users(self.custody_box, [self.custodian], self.owner)
        set_users(self.custody_box, [], self.owner)
        actions = set(AuditLog.objects.filter(module="cashboxes").values_list("action", flat=True))
        self.assertEqual(actions & {"link_cashbox_user", "unlink_cashbox_user"}, {"link_cashbox_user", "unlink_cashbox_user"})

    # -- the boxes only their own screens move ----------------------------------------------------------------------------

    def test_a_linked_user_is_not_refused_a_movement_on_a_held_box(self):
        set_users(self.custody_box, [self.custodian], self.owner)
        for kind, code in ((CashboxKind.COURIER, "CB-COUR"), (CashboxKind.GIFT_CARD, "CB-GIFT"), (CashboxKind.CHEQUES_IN, "CB-CHQ")):
            held = make_cashbox(cashbox_code=code, name_ar=code, kind=kind)
            CashboxMovement.objects.create(cashbox=held, direction=CashboxDirection.IN, amount=D("5"), movement_date=TODAY,
                                           movement_type=CashboxMovementType.DIRECT_IN, created_by=self.custodian)
        self.assertEqual(CashboxMovement.objects.filter(created_by=self.custodian).count(), 3)
        with self.assertRaises(PermissionDenied):  # a plain cashbox is still refused
            CashboxMovement.objects.create(cashbox=self.main_box, direction=CashboxDirection.IN, amount=D("5"), movement_date=TODAY,
                                           movement_type=CashboxMovementType.DIRECT_IN, created_by=self.custodian)

    # -- screens -----------------------------------------------------------------------------------------------------------

    def test_a_linked_user_sees_only_their_cashboxes_in_the_list(self):
        set_users(self.custody_box, [self.custodian], self.owner)
        set_users(self.third_box, [self.custodian], self.owner)
        self.client.force_login(self.custodian)
        page = self.client.get(reverse("cashboxes:list"))
        self.assertContains(page, "عهدة الموقع")
        self.assertContains(page, "خزنة تالتة")
        self.assertNotContains(page, "الخزنة الكبيرة")
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse("cashboxes:list")), "الخزنة الكبيرة")

    # -- the cashbox form --------------------------------------------------------------------------------------------------

    def edit_url(self, box):
        return reverse("master_data:edit", kwargs={"entity": "cashboxes", "pk": box.pk})

    def form(self, box, users=(), shown=True, **extra):
        data = {"cashbox_code": box.cashbox_code, "name_ar": box.name_ar, "name_en": box.name_en or "", "kind": box.kind, "opening_balance": "0",
                "currency": box.currency, "active": "on", "lang": "ar", "users": [str(u.pk) for u in users]}
        if shown:
            data["users_shown"] = "1"
        data.update(extra)
        return data

    def test_the_owner_links_users_from_the_cashbox_form_and_removes_them(self):
        self.client.force_login(self.owner)
        page = self.client.get(self.edit_url(self.custody_box))
        self.assertContains(page, "مين بيستخدم الخزنة دي")
        self.assertContains(page, 'name="users"')
        response = self.client.post(self.edit_url(self.custody_box), self.form(self.custody_box, [self.custodian, self.second]))
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["form"].errors)
        self.assertEqual({u.pk for u in users_of(self.custody_box)}, {self.custodian.pk, self.second.pk})
        self.assertEqual(self.ids(self.custodian), frozenset([self.custody_box.pk]))
        response = self.client.post(self.edit_url(self.custody_box), self.form(self.custody_box, [self.second]))  # remove one
        self.assertEqual(response.status_code, 302)
        self.assertEqual([u.pk for u in users_of(self.custody_box)], [self.second.pk])
        self.assertIsNone(self.ids(self.custodian))

    def test_a_post_without_the_marker_leaves_the_links_alone(self):
        set_users(self.custody_box, [self.custodian], self.owner)
        self.client.force_login(self.owner)
        response = self.client.post(self.edit_url(self.custody_box), self.form(self.custody_box, shown=False, users=[]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual([u.pk for u in users_of(self.custody_box)], [self.custodian.pk])  # an older screen or script changes no link

    def test_the_form_does_not_offer_the_owner_or_a_custody_user_and_refuses_them_if_posted(self):
        custody.give(self.second, self.third_box, self.owner)
        self.client.force_login(self.owner)
        choices = {user.pk for user in self.client.get(self.edit_url(self.custody_box)).context["form"].fields["users"].queryset}
        self.assertIn(self.custodian.pk, choices)
        self.assertNotIn(self.owner.pk, choices)
        self.assertNotIn(self.second.pk, choices)
        response = self.client.post(self.edit_url(self.custody_box), self.form(self.custody_box, [self.owner]))
        self.assertEqual(response.status_code, 200)  # the form again, with its error
        self.assertFalse(CashboxUser.objects.exists())

    def test_a_user_who_cannot_manage_cashboxes_cannot_change_who_uses_one(self):
        self.client.force_login(self.custodian)
        self.assertEqual(self.client.get(self.edit_url(self.custody_box)).status_code, 403)
        self.assertEqual(self.client.post(self.edit_url(self.custody_box), self.form(self.custody_box, [self.custodian])).status_code, 403)
        self.assertFalse(CashboxUser.objects.exists())

    def test_deactivating_a_cashbox_that_has_users_is_refused_with_users_on_it(self):
        self.client.force_login(self.owner)
        data = self.form(self.third_box, [self.custodian])
        data.pop("active")
        response = self.client.post(self.edit_url(self.third_box), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(CashboxUser.objects.exists())
        self.assertTrue(Cashbox.objects.get(pk=self.third_box.pk).active)

    def test_the_custody_page_no_longer_offers_a_mode(self):
        self.client.force_login(self.owner)
        self.assertNotContains(self.client.get("/expenses/custody/"), 'name="mode"')
        set_users(self.custody_box, [self.custodian], self.owner)
        self.assertContains(self.client.get("/expenses/custody/"), "data-limited-users")


class MoveOneCashboxCustodiesTests(CustodySetup):
    """The data migration that moves HG-153's «one cashbox» custodies to links."""

    def migration(self):
        return importlib.import_module("cashboxes.migrations.0019_hg154_move_one_cashbox_custodies")

    def test_forward_moves_only_the_cashbox_mode_custodies(self):
        other = make_user(username="cust_other")
        make_user_profile(user=other, role=self.custodian.hesba_profile.role)
        ExpenseCustody.objects.create(user=other, cashbox=self.main_box, mode="cashbox", created_by=self.owner)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.migration().custodies_to_links(django_apps, None)
        self.assertIn("1 «one cashbox» custody moved", out.getvalue())  # the deploy log says how many were moved
        self.assertEqual(list(CashboxUser.objects.values_list("user_id", "cashbox_id")), [(other.pk, self.main_box.pk)])
        self.assertEqual(list(ExpenseCustody.objects.values_list("user_id", flat=True)), [self.custodian.pk])  # the fenced one stays
        self.assertEqual(CashboxUser.objects.get().created_by_id, self.owner.pk)

    def test_forward_twice_is_harmless(self):
        ExpenseCustody.objects.filter(user=self.custodian).update(mode="cashbox")
        self.migration().custodies_to_links(django_apps, None)
        self.migration().custodies_to_links(django_apps, None)
        self.assertEqual(CashboxUser.objects.count(), 1)
        self.assertFalse(ExpenseCustody.objects.exists())

    def test_backward_makes_one_custody_per_user_from_the_first_cashbox(self):
        custody.take_back(ExpenseCustody.objects.get().pk, self.owner)
        CashboxUser.objects.create(cashbox=self.main_box, user=self.custodian, created_by=self.owner)
        CashboxUser.objects.create(cashbox=self.custody_box, user=self.custodian, created_by=self.owner)
        self.migration().links_to_custodies(django_apps, None)
        made = ExpenseCustody.objects.get()
        self.assertEqual((made.user, made.mode), (self.custodian, "cashbox"))
        self.assertEqual(made.cashbox_id, min(self.main_box.pk, self.custody_box.pk))
        self.assertFalse(CashboxUser.objects.exists())
