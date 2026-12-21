"""One «البيانات الأساسية» entry in the menu: the door to the hub that holds customers, suppliers, items, warehouses and cashboxes."""

import re

from django.test import TestCase
from django.urls import reverse

from hesba_testing.factories import make_cashbox
from permissions.models import RoleCode
from reports.navigation import current_key
from reports.tests_dashboard import prepared_client
from reports.tests_shell import signed_in, sidebar_links


class MasterDataMenuTests(TestCase):
    def setUp(self):
        prepared_client()

    def test_owner_and_manager_see_it_once_in_sidebar_and_drawer(self):
        for role in (RoleCode.OWNER, RoleCode.MANAGER):
            with self.subTest(role=role):
                signed_in(self, role, f"md_{role.value}")
                response = self.client.get(reverse("sales:list"))
                hub = reverse("master_data:hub")
                self.assertEqual(sidebar_links(response).count(hub), 1)
                body = response.content.decode()
                self.assertIn('href="#hs-i-master_data"', body)
                self.assertIn("البيانات الأساسية", body)

    def test_roles_without_the_permission_do_not_get_it(self):
        for role in (RoleCode.WAITER, RoleCode.SITE_ENGINEER, RoleCode.ATTENDANCE_ONLY):
            with self.subTest(role=role):
                signed_in(self, role, f"md_no_{role.value}")
                response = self.client.get(reverse("dashboard_snapshot"), follow=True)
                self.assertNotIn(reverse("master_data:hub"), sidebar_links(response))

    def test_the_hub_and_a_cashbox_edit_page_mark_it_current(self):
        signed_in(self, RoleCode.OWNER, "md_current")
        cashbox = make_cashbox()
        for url in (reverse("master_data:hub"), reverse("master_data:edit", kwargs={"entity": "cashboxes", "pk": cashbox.pk})):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                links = re.findall(r'<a class="hs-nav__link[^"]*is-current[^"]*" href="([^"?]+)', response.content.decode())
                self.assertIn(reverse("master_data:hub"), links)

    def test_customers_page_still_marks_customers_not_the_hub(self):
        items = [{"key": "master_data", "url": "/master-data/"}, {"key": "customers", "url": "/master-data/customers/"}]
        self.assertEqual(current_key(items, "/master-data/customers/new/"), "customers")
        self.assertEqual(current_key(items, "/master-data/cashboxes/3/edit/"), "master_data")
