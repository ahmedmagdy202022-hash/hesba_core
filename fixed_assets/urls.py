from django.urls import path

from . import project_report, purchase_preview, purchase_views, views


app_name = "fixed_assets"

urlpatterns = [
    path("", views.asset_list, name="list"),
    path("report/", project_report.report, name="report"),
    path("purchase-preview/", purchase_preview.preview, name="purchase_preview"),  # HG-159: figures only
    path("purchase-setting/", purchase_views.setting, name="purchase_setting"),
    path("purchase-pending/", purchase_views.pending, name="purchase_pending"),
    path("purchase-pending/<int:line_id>/", purchase_views.review, name="purchase_review"),
    path("<int:pk>/", views.asset_detail, name="detail"),
]
