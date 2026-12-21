from decimal import Decimal

from django import forms
from django.utils import timezone

from cashboxes.models import Cashbox

from config.form_defaults import choose_labels

from .models import ExpenseCategory
from entities import scope as entity_scope


class ExpenseForm(forms.Form):
    expense_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    category = forms.ModelChoiceField(queryset=ExpenseCategory.objects.none())
    cashbox = forms.ModelChoiceField(queryset=Cashbox.objects.none())
    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    payee = forms.CharField(max_length=160, required=False)
    description = forms.CharField(max_length=255)

    LABELS = {
        "ar": {
            "expense_date": "تاريخ المصروف",
            "category": "البند",
            "cashbox": "اتدفع من خزنة",
            "amount": "المبلغ",
            "payee": "اتدفع لمين (اختياري)",
            "description": "البيان",
            "project": "المشروع (اختياري)",
            "project_heading": "بند المشروع",
        },
        "en": {
            "expense_date": "Expense date",
            "category": "Category",
            "cashbox": "Paid from cashbox",
            "amount": "Amount",
            "payee": "Paid to (optional)",
            "description": "Description",
            "project": "Project (optional)",
            "project_heading": "Project cost heading",
        },
    }

    def __init__(self, *args, lang="ar", link_project=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.lang = lang
        if link_project:
            self._add_project_fields(lang)
        categories = ExpenseCategory.objects.filter(active=True)
        self.fields["category"].queryset = categories
        self.fields["category"].label_from_instance = lambda category: category.label(lang)
        # FB-TYPES: a new category from the expense form itself.
        self.fields["category"].widget.attrs.update({"data-quick-add": "+ New category…" if lang == "en" else "+ بند جديد…",
                                                     "data-quick-add-url": "/expenses/categories/quick/"})
        cashboxes = entity_scope.cashboxes(Cashbox.objects).filter(active=True)
        self.fields["cashbox"].queryset = cashboxes
        for name, field in self.fields.items():
            field.label = self.LABELS[lang][name]
        self.fields["amount"].widget.attrs.update({"inputmode": "decimal", "step": "0.01"})
        choose_labels(self, lang)  # UX Wave 2: «اختار …», not «---------»
        if not self.is_bound:
            self.initial["expense_date"] = timezone.localdate()
            default_cashbox = cashboxes.filter(is_default=True).first() or cashboxes.first()
            if default_cashbox is not None:
                self.initial["cashbox"] = default_cashbox.pk

    def _add_project_fields(self, lang):
        """An optional project and the cost heading the expense is counted under there (the project page's own five headings).
        Open projects only: the same ones a new cost can still be added to."""

        from projects.models import CostHeading, Project, ProjectExpense
        from projects.services import OPEN
        from settings_core.display_labels import localized_choices

        self.fields["project"] = forms.ModelChoiceField(queryset=Project.objects.filter(status__in=OPEN).order_by("code"), required=False,
                                                        empty_label="من غير مشروع" if lang == "ar" else "No project")
        self.fields["project"].label_from_instance = lambda project: f"{project.code} · {project.name}"
        self.fields["project_heading"] = forms.ChoiceField(
            choices=[("", "—")] + [(value, label) for value, label in localized_choices(ProjectExpense, "heading", lang) if value in CostHeading.values],
            required=False)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("project") is not None and not cleaned.get("project_heading") and "project_heading" not in self.errors:
            self.add_error("project_heading", "Choose the project cost heading." if self.lang == "en" else "اختار بند المشروع.")
        return cleaned


class ExpenseBatchForm(forms.Form):
    """«أكتر من مصروف»: the date and the cashbox the lines below are paid from."""

    expense_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    cashbox = forms.ModelChoiceField(queryset=Cashbox.objects.none())

    def __init__(self, *args, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        labels = ExpenseForm.LABELS[lang]
        cashboxes = entity_scope.cashboxes(Cashbox.objects).filter(active=True)
        self.fields["cashbox"].queryset = cashboxes
        for name, field in self.fields.items():
            field.label = labels[name]
        choose_labels(self, lang)
        if not self.is_bound:
            self.initial["expense_date"] = timezone.localdate()
            default_cashbox = cashboxes.filter(is_default=True).first() or cashboxes.first()
            if default_cashbox is not None:
                self.initial["cashbox"] = default_cashbox.pk


class ExpenseLineForm(forms.Form):
    """One line of «أكتر من مصروف»: the same fields as a single expense, less the date and the cashbox. A line left empty is skipped."""

    category = forms.ModelChoiceField(queryset=ExpenseCategory.objects.none())
    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    description = forms.CharField(max_length=255)
    payee = forms.CharField(max_length=160, required=False)

    def __init__(self, *args, lang="ar", link_project=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.lang = lang
        labels = ExpenseForm.LABELS[lang]
        if link_project:
            ExpenseForm._add_project_fields(self, lang)
        self.fields["category"].queryset = ExpenseCategory.objects.filter(active=True)
        self.fields["category"].label_from_instance = lambda category: category.label(lang)
        for name, field in self.fields.items():
            field.label = labels[name]
        self.fields["amount"].widget.attrs.update({"inputmode": "decimal", "step": "0.01"})
        choose_labels(self, lang)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("project") is not None and not cleaned.get("project_heading") and "project_heading" not in self.errors:
            self.add_error("project_heading", "Choose the project cost heading." if self.lang == "en" else "اختار بند المشروع.")
        return cleaned


class ExpenseCancelForm(forms.Form):
    reason = forms.CharField(max_length=255)

    def clean_reason(self):
        reason = self.cleaned_data["reason"].strip()
        if not reason:
            raise forms.ValidationError("A cancellation reason is required.")
        return reason


class ExpenseCategoryForm(forms.Form):
    name_ar = forms.CharField(max_length=120)
    name_en = forms.CharField(max_length=120, required=False)

    LABELS = {
        "ar": {"name_ar": "اسم البند بالعربي", "name_en": "اسم البند بالإنجليزي (اختياري)"},
        "en": {"name_ar": "Arabic name", "name_en": "English name (optional)"},
    }

    def __init__(self, *args, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.label = self.LABELS[lang][name]

    def clean_name_ar(self):
        name = self.cleaned_data["name_ar"].strip()
        if ExpenseCategory.objects.filter(name_ar=name).exists():
            raise forms.ValidationError("This category already exists." )
        return name
