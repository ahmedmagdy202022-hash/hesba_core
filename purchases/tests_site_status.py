"""The contracting client's accountant, 19 Dec 2026: marking materials «بتتسلّم للموقع» must show on the invoice what will happen and
what did, and a user who cannot correct a posted invoice is told why on the page, not met by a bare «not allowed»."""

from django.urls import reverse

from permissions.models import RoleCode
from projects.tests_contract import person
from purchases import tests_direct_to_site
from purchases.models import PurchaseInvoice


class SiteStatusTests(tests_direct_to_site.DirectToSiteTests):
    """Reuses the set-up and the form data of the direct-to-site tests; none of them runs a second time."""

    def detail(self, invoice):
        return self.client.get(reverse("purchases:detail", args=[invoice.pk]) + "?lang=ar")

    def test_a_draft_says_the_materials_go_to_the_site_when_it_posts(self):
        self.client.post(self.url, self.direct((self.cement, 10, "80")))
        page = self.detail(PurchaseInvoice.objects.get())
        self.assertContains(page, 'data-site-delivery="pending"')
        self.assertContains(page, "هتتسلّم لموقع")
        self.assertContains(page, self.project.name)

    def test_a_posted_invoice_says_the_materials_were_delivered(self):
        page = self.detail(self.post_direct((self.cement, 10, "80")))
        self.assertContains(page, 'data-site-delivery="delivered"')
        self.assertContains(page, "اتسلّمت لموقع")
        self.assertNotContains(page, 'data-site-delivery="pending"')

    def test_an_invoice_that_does_not_go_to_a_site_says_nothing_about_one(self):
        self.client.post(self.url, self.data((self.cement, 10, "80")))
        self.assertNotContains(self.detail(PurchaseInvoice.objects.get()), "data-site-delivery")

    def test_a_user_who_may_write_invoices_but_is_not_the_owner_is_told_who_corrects_a_posted_one(self):
        posted = self.post_direct((self.cement, 10, "80"))
        self.assertNotContains(self.detail(posted), "data-owner-corrects-posted")  # the owner is not told that (they have the button)
        self.client.force_login(person(RoleCode.MANAGER, "site_status_manager"))
        page = self.detail(posted)
        self.assertContains(page, "data-owner-corrects-posted")
        self.assertContains(page, "اطلب من المالك")
        self.assertNotContains(page, "data-edit-posted")  # no correct button
        self.assertEqual(self.client.get(reverse("purchases:edit_posted", args=[posted.pk])).status_code, 403)  # still refused


for _name in [n for n in dir(tests_direct_to_site.DirectToSiteTests) if n.startswith("test_") and n not in SiteStatusTests.__dict__]:
    setattr(SiteStatusTests, _name, None)
