"""The contracting client's accountant, 19 Dec 2026: after saving, editing or posting an invoice there must be a clear «تم الحفظ».
The sales screens now use the same teal toast as the receipts and payments (``settings_core.saved_toast``)."""

from django.utils import timezone

from sales.models import SalesInvoice
from sales import tests_edit_posted


class SalesSavedToastTests(tests_edit_posted.EditPostedTests):
    # the inherited tests are the posted-edit ones; keep only the toast tests of this class
    """Reuses the set-up and the form data of the posted-edit tests; none of its own tests run twice."""

    def follow(self, response):
        self.assertEqual(response.status_code, 302)
        return self.client.get(response["Location"])

    def test_saving_a_draft_shows_the_toast(self):
        page = self.follow(self.client.post("/sales/new/?lang=ar", self.data()))
        self.assertContains(page, "data-saved-toast")
        self.assertContains(page, "تم حفظ مسودة فاتورة البيع")

    def test_editing_a_draft_shows_the_toast(self):
        self.client.post("/sales/new/?lang=ar", self.data())
        draft = SalesInvoice.objects.latest("pk")
        page = self.follow(self.client.post(f"/sales/{draft.pk}/edit/?lang=ar", dict(self.data(quantity="3"), invoice_number=draft.invoice_number)))
        self.assertContains(page, "data-saved-toast")
        self.assertContains(page, "تم حفظ التعديل على المسودة")

    def test_save_and_post_shows_the_toast(self):
        page = self.follow(self.client.post("/sales/new/?lang=ar", dict(self.data(), then="post")))
        self.assertContains(page, "data-saved-toast")
        self.assertContains(page, "تم ترحيل فاتورة البيع")

    def test_correcting_a_posted_invoice_shows_the_toast(self):
        old = self.posted()
        page = self.follow(self.client.post(f"/sales/{old.pk}/edit-posted/?lang=ar", self.data(quantity="3", paid="150")))
        self.assertContains(page, "data-saved-toast")
        self.assertContains(page, "تم تعديل الفاتورة")

    def test_a_refusal_is_still_a_plain_error_not_a_toast(self):
        old = self.posted()
        self.client.get(f"/sales/{old.pk}/")  # the toast of the save that made it is shown (and used up) here
        response = self.client.post(f"/sales/{old.pk}/edit-posted/?lang=ar", self.data(quantity="500", paid="0"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "data-saved-toast")


for _name in [n for n in dir(tests_edit_posted.EditPostedTests) if n.startswith("test_") and n not in SalesSavedToastTests.__dict__]:
    setattr(SalesSavedToastTests, _name, None)  # the set-up is reused, the posted-edit tests are not run a second time
