from django.urls import path

from . import aging_views, digest_views, functional_views, insights_views, purchase_lines_views, reps_views


app_name = "reports"

urlpatterns = [
    path("sales/", functional_views.sales_report_view, name="sales"),
    path("purchases/", functional_views.purchase_report_view, name="purchases"),
    path("purchase-lines/", purchase_lines_views.purchase_lines_report, name="purchase_lines"),
    path("inventory/", functional_views.inventory_report_view, name="inventory"),
    path("customers/", functional_views.customer_report_view, name="customers"),
    path("suppliers/", functional_views.supplier_report_view, name="suppliers"),
    path("cashboxes/", functional_views.cashbox_report_view, name="cashboxes"),
    path("profit/", functional_views.profit_report_view, name="profit"),
    path("aging/", aging_views.aging_report, name="aging"),
    path("reps/", reps_views.rep_report, name="reps"),
    path("daily/", digest_views.daily_summary, name="daily"),
    path("insights/", insights_views.insights_report, name="insights"),
]

