"""HG-145 on the project screens: a cancelled invoice or certificate is hidden unless «اعرض الملغي» is asked for."""

from django.urls import reverse

from sales.services import cancel_posted_sales_invoice, post_sales_invoice

from .tests_contract import ContractSetup


class ProjectHideCancelledTests(ContractSetup):
    def test_the_bills_and_the_certificates(self):
        kept = self.certify(concrete="10")
        post_sales_invoice(kept.invoice_id, self.owner)
        dropped = self.certify(concrete="15")  # to date
        post_sales_invoice(dropped.invoice_id, self.owner)
        cancel_posted_sales_invoice(dropped.invoice_id, self.owner, reason="كميات غلط")
        kept.refresh_from_db()
        dropped.refresh_from_db()
        kept_number, dropped_number = kept.invoice.invoice_number, dropped.invoice.invoice_number
        self.client.force_login(self.owner)
        screens = ((reverse("projects:detail", args=[self.project.pk]), kept_number, dropped_number),
                   (reverse("projects:certificates", args=[self.project.pk]), f'data-certificate="{kept.number}"', f'data-certificate="{dropped.number}"'))
        for url, kept_mark, dropped_mark in screens:
            hidden = self.client.get(url)
            self.assertContains(hidden, kept_mark)
            self.assertNotContains(hidden, dropped_mark)
            self.assertContains(hidden, "data-cancelled-toggle")
            self.assertContains(self.client.get(url, {"cancelled": "1"}), dropped_mark)
