from django.urls import path

from . import views, views_projects


app_name = "payroll"

urlpatterns = [
    path("", views.run_list, name="list"),
    path("salaries/", views.salaries, name="salaries"),
    path("rules/", views.rules_screen, name="rules"),
    path("projects/", views_projects.assignments, name="assignments"),  # HG-148
    path("<int:pk>/", views.run_detail, name="detail"),
    path("<int:pk>/print/", views.run_print, name="print"),  # HG-147
]
