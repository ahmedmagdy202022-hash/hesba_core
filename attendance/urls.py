from django.urls import path

from . import views


app_name = "attendance"

urlpatterns = [
    path("", views.today, name="today"),
    path("me/", views.me, name="me"),
    path("month/", views.month, name="month"),
    path("leave/", views.leaves, name="leaves"),
    path("device/", views.device_import, name="import"),
    # HG-150: clocking in from the site.
    path("site/", views.site_board, name="site"),
    path("site/phone/options/", views.phone_options, name="phone_options"),
    path("site/phone/", views.phone_register, name="phone_register"),
    path("site/punch/options/", views.punch_options, name="punch_options"),
    path("site/punch/", views.punch, name="punch"),
]
