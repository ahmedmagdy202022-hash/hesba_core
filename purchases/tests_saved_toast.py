"""The contracting client's accountant, 19 Dec 2026: after saving, editing or posting an invoice there must be a clear «تم الحفظ».
The purchase screens now use the same teal toast as the receipts and payments (``settings_core.saved_toast``)."""

from django.urls import reverse

from purchases import tests_drafts
from purchases.models import PurchaseInvoice


class PurchaseSavedToastTests(tests_drafts.PurchaseEditTests):
    """Reuses the set-up and the form data of the draft-edit tests; none of its own tests run twice."""

    def follow(self, response):
        self.assertEqual(response.status_code, 302)
        return self.client.get(response["Location"])

    def test_saving_a_draft_shows_the_toast(self):
        page = self.follow(self.client.post(reverse("purchases:create") + "?lang=ar", self.form_data()))
        self.assertContains(page, "data-saved-toast")
        self.assertContains(page, "تم حفظ مسودة فاتورة الشراء")

    def test_editing_a_draft_shows_the_toast(self):
        draft = self.new_invoice()
        page = self.follow(self.client.post(reverse("purchases:edit", args=[draft.pk]) + "?lang=ar", self.form_data(quantity="5", number=draft.invoice_number)))
        self.assertContains(page, "data-saved-toast")
        self.assertContains(page, "تم حفظ التعديل على المسودة")

    def test_save_and_post_shows_the_toast(self):
        page = self.follow(self.client.post(reverse("purchases:create") + "?lang=ar", self.form_data(then="post")))
        self.assertContains(page, "data-saved-toast")
        self.assertContains(page, "تم ترحيل فاتورة الشراء")

    def test_correcting_a_posted_invoice_shows_the_toast(self):
        posted = self.new_invoice(then="post")
        page = self.follow(self.client.post(reverse("purchases:edit_posted", args=[posted.pk]) + "?lang=ar", self.form_data(quantity="6")))
        self.assertContains(page, "data-saved-toast")
        self.assertContains(page, "تم تعديل الفاتورة")


for _name in [n for n in dir(tests_drafts.PurchaseEditTests) if n.startswith("test_") and n not in PurchaseSavedToastTests.__dict__]:
    setattr(PurchaseSavedToastTests, _name, None)
