from django.urls import path

from . import views

app_name = "change_requests"

urlpatterns = [
    path("send/", views.send, name="send"),
    path("seen/<int:pk>/", views.seen, name="seen"),
]
