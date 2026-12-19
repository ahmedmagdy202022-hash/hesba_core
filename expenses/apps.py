from django.apps import AppConfig


class ExpensesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "expenses"
    verbose_name = "Expenses"

    def ready(self):
        from . import custody  # noqa: F401  (connects the cashbox-limit guard, HG-153)
