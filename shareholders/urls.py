from django.urls import path

from . import views

app_name = "shareholders"

urlpatterns = [
    path("", views.index, name="index"),
    path("<int:pk>/", views.shareholder_statement, name="statement"),
    path("withdrawals/<int:pk>/cancel/", views.withdrawal_cancel, name="cancel"),
]
