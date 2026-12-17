"""«رحّل الفاتورة» on a subcontract's page: the purchase page's own posting (same service, permission and messages), from the bill's row."""

from datetime import timedelta
from decimal import Decimal as D

from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from permissions.models import RoleCode
from purchases.models import PurchaseInvoice, SupplierLedgerEntry
from purchases.services import cancel_posted_purchase_invoice, post_purchase_invoice

from . import costs
from .tests_contract import TODAY, ContractSetup, gl, ledger_ok, person


class SubcontractPostBillTests(ContractSetup):
    def setUp(self):
        super().setUp()
        from hesba_testing.factories import make_supplier

        self.sub_supplier = make_supplier(supplier_code="S-SUB", name="مؤسسة الأمل للمقاولات")
        self.subcontract = costs.save_subcontract(self.project, self.owner, {"supplier": self.sub_supplier, "scope": "أعمال المباني", "value": "60000",
                                                                             "retention_rate": "10"})
        self.client.force_login(self.owner)
        self.page_url = reverse("projects:subcontract", args=[self.project.pk, self.subcontract.pk])

    def bill(self, amount="20000"):
        return costs.bill_subcontract(self.subcontract, self.owner, amount=amount, description="مستخلص 1")

    def press(self, bill, client=None, **extra):
        return (client or self.client).post(self.page_url, {"action": "post", "bill": str(bill.pk), "lang": "ar", **extra})

    def notes(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    def test_a_draft_bill_shows_the_button_and_posting_gives_the_purchase_pages_outcome(self):
        bill = self.bill()
        page = self.client.get(self.page_url)
        self.assertContains(page, "data-sub-bill-post")
        self.assertContains(page, "رحّل الفاتورة")
        self.assertEqual(self.client.get(self.page_url, {"lang": "en"}).content.decode().count("Post the bill"), 1)

        response = self.press(bill)
        self.assertRedirects(response, self.page_url + "?lang=ar", fetch_redirect_response=False)
        self.assertEqual(self.notes(response), ["تم ترحيل فاتورة الشراء."])  # the purchase page's own success message, once
        bill.invoice.refresh_from_db()
        self.assertEqual(bill.invoice.status, "posted")
        # the same bookkeeping as posting from the purchase page: payable net of retention, retention held, project cost
        self.assertEqual((gl("project_cost"), gl("payable"), gl("retention_payable")), (D("20000.00"), D("-18000.00"), D("-2000.00")))
        ledger_ok(self)
        self.assertNotContains(self.client.get(self.page_url), "data-sub-bill-post")  # no button on a posted bill

    def test_it_matches_posting_from_the_purchase_page(self):
        from_here, from_there = self.bill("20000"), self.bill("10000")
        self.press(from_here)
        self.assertEqual(self.client.post(reverse("purchases:post", args=[from_there.invoice_id]), {"lang": "ar"}).status_code, 302)
        a, b = PurchaseInvoice.objects.get(pk=from_here.invoice_id), PurchaseInvoice.objects.get(pk=from_there.invoice_id)
        self.assertEqual((a.status, a.remaining_due / a.total_amount), (b.status, b.remaining_due / b.total_amount))
        self.assertEqual(SupplierLedgerEntry.objects.filter(purchase_invoice=a).count(), SupplierLedgerEntry.objects.filter(purchase_invoice=b).count())

    def test_without_the_purchase_permission_there_is_no_button_and_the_post_is_refused(self):
        bill = self.bill()
        accountant = person(RoleCode.ACCOUNTANT, "cf3_accountant")  # reads purchases, may pay suppliers, may not write purchase invoices
        from permissions.services import user_has_permission

        self.assertFalse(user_has_permission(accountant, "purchases.create_purchase_invoice"))
        other = Client()
        other.force_login(accountant)
        response = other.get(self.page_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "data-sub-bill-post")
        denied = self.press(bill, client=other)
        self.assertEqual(denied.status_code, 403)
        bill.invoice.refresh_from_db()
        self.assertEqual(bill.invoice.status, "draft")

    def test_a_posted_or_cancelled_bill_is_refused_with_the_services_message(self):
        posted = self.bill("5000")
        post_purchase_invoice(posted.invoice_id, self.owner)
        response = self.press(posted)
        self.assertEqual(self.notes(response), ["Only draft purchase invoices can be posted."])
        self.client.get(self.page_url)  # the page shows (and clears) the message
        cancelled = self.bill("7000")
        post_purchase_invoice(cancelled.invoice_id, self.owner)
        cancel_posted_purchase_invoice(cancelled.invoice_id, self.owner, "mistake")
        response = self.press(cancelled)
        self.assertEqual(self.notes(response), ["Only draft purchase invoices can be posted."])
        self.assertEqual(PurchaseInvoice.objects.get(pk=cancelled.invoice_id).status, "cancelled")
        self.assertNotContains(self.client.get(self.page_url), "data-sub-bill-post")

    def test_a_closed_month_shows_the_services_own_message_and_leaves_the_draft(self):
        from closing.models import Period, PeriodStatus

        bill = self.bill()
        last_month = TODAY.replace(day=1) - timedelta(days=1)
        PurchaseInvoice.objects.filter(pk=bill.invoice_id).update(invoice_date=last_month)
        Period.objects.create(period_code="CLOSED-CF3", name="closed", start_date=last_month.replace(day=1), end_date=last_month,
                              status=PeriodStatus.CLOSED, closed_at=timezone.now())
        response = self.press(bill)
        self.assertEqual(self.notes(response), ["Period must be open for posting."])
        self.assertEqual(PurchaseInvoice.objects.get(pk=bill.invoice_id).status, "draft")

    def test_csrf_is_required(self):
        bill = self.bill()
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.owner)
        self.assertEqual(strict.post(self.page_url, {"action": "post", "bill": str(bill.pk)}).status_code, 403)
        self.assertEqual(PurchaseInvoice.objects.get(pk=bill.invoice_id).status, "draft")
        token = strict.get(self.page_url).cookies["csrftoken"].value
        ok = strict.post(self.page_url, {"action": "post", "bill": str(bill.pk), "csrfmiddlewaretoken": token})
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(PurchaseInvoice.objects.get(pk=bill.invoice_id).status, "posted")

    def test_another_subcontracts_bill_cannot_be_posted_through_this_page(self):
        from hesba_testing.factories import make_supplier

        other = costs.save_subcontract(self.project, self.owner, {"supplier": make_supplier(supplier_code="S-2", name="مورد تاني"), "scope": "x", "value": "1000"})
        stranger = costs.bill_subcontract(other, self.owner, amount="500", description="x")
        self.assertEqual(self.press(stranger).status_code, 404)
        self.assertEqual(PurchaseInvoice.objects.get(pk=stranger.invoice_id).status, "draft")
