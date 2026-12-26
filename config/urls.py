from django.conf import settings
from django.contrib import admin as django_admin
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import LogoutView
from django.urls import include, path

from config import demo as demo_views
from config import demo_first_run as first_run
from config import demo_lab
from django.views.generic import RedirectView, TemplateView

from config.health import healthz
from config.nightly import digest, messages_run, nightly
from change_requests import api as change_requests_api
from config.pwa import service_worker

from reports.dashboard_views import dashboard
from reports.status_views import status_counts_report
from reports.functional_views import report_hub
from accounts.login_guard import GuardedLoginView, login_verify
from accounts import recovery as account_recovery
from printing import views as printing_views
from workorders import public as workorders_public
from medical import public as medical_public
from education import public as education_public
from education import views_portal as education_portal
from payments import views as payments_views
from appointments import public as appointments_public
from projects import public as projects_public
from appointments import views_booking as booking_views
from restaurant import views_qr as table_menu_views
from restaurant import views_reservations as table_booking_views
from settings_core.setup_views import after_login, root_redirect, setup_complete, setup_modules, setup_page, setup_questions, setup_review, setup_start, sub_activity_step


urlpatterns = [
    path("", root_redirect, name="root_redirect"),
    path("healthz/", healthz, name="healthz"),
    # PWA: the install-only service worker must live at the root to control the whole app (public, caches nothing).
    path("sw.js", service_worker, name="service_worker"),
    # BACKUP-003: token-guarded daily backup trigger for hosts without cron.
    path("ops/nightly/", nightly, name="ops_nightly"),
    path("ops/digest/", digest, name="ops_digest"),
    path("ops/messages/", messages_run, name="ops_messages"),  # M3: hourly; gathers the customer messages and sends the approved ones
    path("login/", GuardedLoginView.as_view(template_name="registration/login.html", next_page="/start/"), name="login"),
    # SEC-002: the authenticator-app code after the password, for users who switched it on.
    path("login/verify/", login_verify, name="login_verify"),
    # ACCOUNT-RECOVERY: a user who forgot the username or password asks for an email (when email is set up) and
    # chooses a new password from its signed, expiring, single-use link. Both 404 on a showcase (DEMO_MODE).
    path("account/recover/", account_recovery.recover, name="account_recover"),
    path("account/reset/<uidb64>/<token>/", login_not_required(account_recovery.ResetConfirmView.as_view()), name="account_reset_confirm"),
    # Logout must not itself require a login: a signed-out user posting from a
    # stale page was bounced to /login/?next=/logout/ and, after signing back
    # in, landed on a GET of this POST-only view (405).
    path("logout/", login_not_required(LogoutView.as_view(next_page="login")), name="logout"),
    # SHARE-001: signed, expiring, read-only document links for customers (no account).
    path("share/<str:token>/", login_not_required(printing_views.shared_document), name="share_document"),
    # S2: the customer approves or refuses a work order's quote from the same signed link (public, CSRF-protected).
    path("share/<str:token>/approve/", login_not_required(workorders_public.decide), {"action": "approve"}, name="share_work_order_approve"),
    path("share/<str:token>/refuse/", login_not_required(workorders_public.decide), {"action": "refuse"}, name="share_work_order_refuse"),
    # M3: the patient confirms an appointment, or asks to cancel it (a request for reception; nothing is cancelled here), from the same signed link.
    path("share/<str:token>/confirm/", login_not_required(appointments_public.confirm), name="share_appointment_confirm"),
    path("share/<str:token>/cancel-request/", login_not_required(appointments_public.cancel_request), name="share_appointment_cancel_request"),
    # C10 (HG-135): the project owner approves a draft variation order from the project's signed link (public, CSRF-protected, throttled).
    path("share/<str:token>/variation/<int:oid>/approve/", login_not_required(projects_public.approve), name="share_project_variation_approve"),
    # M6 (HG-085): a lab patient's results of one day, from a signed link plus a second factor (public, CSRF-protected, throttled).
    path("results/<str:token>/", login_not_required(medical_public.page), name="lab_result_link"),
    # E6 (HG-099): is this completion certificate genuine? The sheet's QR opens it. Signed token with its own salt, GET only, throttled, no-store.
    path("verify/c/<str:token>/", login_not_required(education_public.page), name="certificate_verify"),
    # E3 (HG-101): the guardian portal. Signed token with its own salt and a row that can be revoked, a second factor, throttles, no-store.
    path("p/edu/<str:token>/", login_not_required(education_portal.page), name="guardian_portal"),
    # S4 (HG-070): the online payment link. Public, gated by a signed token; only the webhook is CSRF-exempt (HMAC-verified).
    path("pay/webhook/paymob/", login_not_required(payments_views.webhook), name="pay_webhook_paymob"),
    path("pay/return/paymob/", login_not_required(payments_views.pay_return), name="pay_return_paymob"),
    path("pay/mock/<str:reference>/", login_not_required(payments_views.mock_checkout), name="pay_mock_checkout"),
    path("pay/<str:token>/", login_not_required(payments_views.pay_page), name="pay_page"),
    path("pay/<str:token>/go/", login_not_required(payments_views.pay_go), name="pay_go"),
    path("pay/<str:token>/done/", login_not_required(payments_views.pay_done), name="pay_done"),
    # S3 (HG-077): the public online booking page of one entity (random key), and its signed confirmation. CSRF-protected,
    # throttled, 404 unless the «الحجز أونلاين» capability is on and the entity takes bookings.
    path("book/<str:key>/", login_not_required(booking_views.page), name="book_page"),
    path("book/<str:key>/done/<str:token>/", login_not_required(booking_views.done), name="book_done"),
    # R5a (HG-115): a table's QR menu (random key). No account; CSRF-protected, throttled, a guest's request waits for staff to accept it,
    # and every invalid key answers one dead 404 page.
    path("t/<str:key>/", login_not_required(table_menu_views.page), name="table_menu"),
    # R8 (HG-118): a branch's public table-booking request page (random key, off until the owner switches it on). No account;
    # CSRF-protected, throttled, no-store; it makes a «booked» request with no table for staff to confirm, and shows nothing back.
    path("book-table/<str:key>/", login_not_required(table_booking_views.book_table), name="book_table"),
    path("start/", after_login, name="after_login"),
    # SETUP-DEMO-LOOK: no page before step 1; the wizard opens on the choice of business, as the demo does. Temporary (302) so it can be undone.
    path("setup/", RedirectView.as_view(pattern_name="setup_activity", query_string=True), name="setup_gate"),
    path("setup/activity/", setup_page(TemplateView.as_view(template_name="setup/activity_selection.html")), name="setup_activity"),
    path("setup/activity/commercial/", setup_page(TemplateView.as_view(template_name="setup/activity_commercial_subactivity.html")), name="setup_activity_commercial"),
    path("setup/activity/restaurants/", setup_page(TemplateView.as_view(template_name="setup/activity_restaurants_subactivity.html")), name="setup_activity_restaurants"),
    # ACT-002: these share one catalog-driven sub-activity step.
    path("setup/activity/medical/", sub_activity_step, {"activity": "medical"}, name="setup_activity_medical"),
    path("setup/activity/education/", sub_activity_step, {"activity": "education"}, name="setup_activity_education"),
    path("setup/activity/other/", sub_activity_step, {"activity": "other"}, name="setup_activity_other"),
    path("setup/activity/contracting/", sub_activity_step, {"activity": "contracting"}, name="setup_activity_contracting"),
    path("setup/activity/manufacturing/", sub_activity_step, {"activity": "manufacturing"}, name="setup_activity_manufacturing"),
    path("setup/activity/services/", setup_page(TemplateView.as_view(template_name="setup/activity_services_subactivity.html")), name="setup_activity_services"),
    path("setup/activity/service/", setup_page(TemplateView.as_view(template_name="setup/activity_subactivity_placeholder.html")), name="setup_activity_service"),
    path("setup/start/", setup_start, name="setup_start"),
    path("setup/questions/", setup_questions, name="setup_questions"),
    path("setup/modules/", setup_modules, name="setup_modules"),
    path("setup/review/", setup_review, name="setup_review"),
    path("setup/complete/", setup_complete, name="setup_complete"),
    # UX Wave 3: the old navigation map is gone; an old bookmark lands on the dashboard (signed out: login, then back here).
    path("home/", RedirectView.as_view(pattern_name="dashboard_snapshot", permanent=True, query_string=True), name="home"),
    path("dashboard/", dashboard, name="dashboard_snapshot"),
    path("demo/activity/", demo_views.switch_activity, name="demo_activity"),
    path("demo/sample/", demo_views.sample, name="demo_sample"),
    path("demo/restart/", login_not_required(demo_views.restart), name="demo_restart"),
    # DEMO-FIRST-RUN: one tap on the kind of business opens a ready shop (config/demo_first_run.py).
    path("demo/", first_run.landing, name="demo_landing"),
    path("demo/start/", first_run.start, name="demo_start"),
    path("demo/preparing/", first_run.preparing, name="demo_preparing"),
    path("demo/begin/", first_run.begin, name="demo_begin"),
    path("demo/login-as/", first_run.login_as, name="demo_login_as"),
    path("demo/requests-lab/", demo_lab.page, name="demo_requests_lab"),  # HG-160: a visitor tries «طلب تعديل» in their own copy; 404 anywhere else
    path("demo/<slug:activity>/", first_run.sub_activities, name="demo_sub_activities"),
    path("demo/feedback/", include("feedback.urls")),
    path("requests/", include("change_requests.urls")),  # HG-156: the user's «طلب تعديل»
    path("api/change-requests/", change_requests_api.collection, name="change_requests_api"),  # HG-156: the team's routine (token)
    path("api/change-requests/<int:pk>/", change_requests_api.one, name="change_requests_api_one"),
    path("master-data/", include("master_data.urls")),
    path("purchases/", include("purchases.urls")),
    path("inventory/", include("inventory.urls")),
    path("sales/", include("sales.urls")),
    path("cashboxes/", include("cashboxes.urls")),
    path("promotions/", include("promotions.urls")),
    path("loyalty/", include("loyalty.urls")),
    path("banks/", include("banking.urls")),
    path("cheques/", include("cheques.urls")),
    path("store/", include("onlinestore.urls")),
    path("shipping/", include("shipping.urls")),
    path("payments/", include("payments.urls")),  # S4 (HG-070): the staff side of payment links
    path("giftcards/", include("giftcards.urls")),  # S6 (HG-071): gift cards
    path("guarantees/", include("guarantees.urls")),  # C4 (HG-123): letters of guarantee (memo only, no money moves)
    path("tenders/", include("tenders.urls")),  # C8 (HG-126): tender study and price analysis (no money moves)
    path("approvals/", include("approvals.urls")),  # FB-27
    path("ereceipt/", include("ereceipt.urls")),
    path("expenses/", include("expenses.urls")),
    path("shareholders/", include("shareholders.urls")),  # HG-146
    path("print/", include("printing.urls")),
    path("barcode/", include("barcode.urls")),
    path("pricing/", include("pricing.urls")),
    path("taxes/", include("taxes.urls")),
    path("einvoice/", include("einvoice.urls")),
    path("units/", include("units.urls")),
    path("batches/", include("batches.urls")),
    path("variants/", include("variants.urls")),
    path("serials/", include("serials.urls")),
    path("instalments/", include("installments.urls")),
    path("assets/", include("fixed_assets.urls")),
    path("shifts/", include("shifts.urls")),
    path("parties/", include("parties.urls")),
    path("medical/", include("medical.urls")),
    path("education/", include("education.urls")),
    path("search/", include("search.urls")),
    path("imports/", include("imports.urls")),
    path("closing/", include("closing.urls")),
    path("entities/", include("entities.urls")),
    path("accounting/", include("ledger.urls")),
    # STAFF-001: employees & technicians.
    path("staff/", include("staff.urls")),
    # APPT-001: appointments & visits.
    path("appointments/", include("appointments.urls")),
    path("contracts/", include("agreements.urls")),
    # RESTO-001: tables, orders and the kitchen ticket.
    path("restaurant/", include("restaurant.urls")),
    path("work-orders/", include("workorders.urls")),
    path("attachments/", include("attachments.urls")),  # S1: photos, signature and files on a record
    path("orders/", include("orders.urls")),
    path("purchases/orders/", include("orders.purchase_urls")),  # T2
    path("pharmacy/", include("pharmacy.urls")),
    path("staff/attendance/", include("attendance.urls")),
    path("staff/payroll/", include("payroll.urls")),
    path("messages/", include("messaging.urls")),  # T9: the daily outbox of customer messages  # T11: under /staff/, so the employees module opens and closes it
    # CONTRACT-001: projects for contractors.
    path("projects/", include("projects.urls")),
    # MFG-001: recipes and production runs.
    path("manufacturing/", include("manufacturing.urls")),
    path("profile/", include("accounts.urls")),
    path("settings/", include("settings_core.urls")),
    path("reports/", report_hub, name="report_hub"),
    path("reports/", include("reports.urls")),
    path("status/", status_counts_report, name="status_counts_report"),
    path("ai/", include("ai.urls")),  # A1 (HG-079): the dashboard's voice summary
    path(settings.ADMIN_URL, django_admin.site.urls),
]


def _superuser_only(request):
    """ADMIN-001: shop owners and staff never reach Django Admin; only a superuser does.
    TRACK-START S04: and never on a showcase, where every tester's owner is a superuser of their own copy."""

    return request.user.is_active and request.user.is_superuser and not getattr(settings, "DEMO_MODE", False)


django_admin.site.has_permission = _superuser_only
