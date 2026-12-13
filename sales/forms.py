from decimal import Decimal

from django import forms
from django.forms import BaseFormSet, formset_factory
from django.utils import timezone

from cashboxes.models import Cashbox
from config.form_defaults import ZeroWhenBlank, choose_labels, item_choice_label, plain_errors, preselect
from config.form_sections import Sectioned
from config.numbering import AutoNumbered
from master_data.models import Customer, Item, Location
from staff.models import Employee

from .models import CustomerPayment, SalesInvoice, SalesLine, SalesReturn
from entities import scope as entity_scope


SALES_LABELS = {
    "ar": {
        "invoice_number": "رقم الفاتورة",
        "invoice_date": "تاريخ الفاتورة",
        "customer": "العميل",
        "selling_location": "موقع البيع",
        "cashbox": "الخزنة (عند التحصيل الآن)",
        "discount_amount": "خصم على الفاتورة",
        "tax_amount": "ضريبة الفاتورة",
        "paid_now": "المحصّل الآن",
        "notes": "ملاحظات",
        "salesperson": "المندوب / البائع",
        "item": "الصنف / الخدمة",
        "description": "الوصف",
        "quantity": "الكمية",
        "unit_sale_price": "سعر البيع للوحدة",
        "line_discount_amount": "خصم السطر",
    },
    "en": {
        "invoice_number": "Invoice number",
        "invoice_date": "Invoice date",
        "customer": "Customer",
        "selling_location": "Selling location",
        "cashbox": "Cashbox (when collecting now)",
        "discount_amount": "Invoice discount",
        "tax_amount": "Invoice tax",
        "paid_now": "Collected now",
        "notes": "Notes",
        "salesperson": "Salesperson / rep",
        "item": "Item / service",
        "description": "Description",
        "quantity": "Quantity",
        "unit_sale_price": "Unit sale price",
        "line_discount_amount": "Line discount",
    },
}


class SalesDraftForm(ZeroWhenBlank, AutoNumbered, forms.Form):
    auto_number = ("invoice_number", SalesInvoice, "invoice_number", "SI-")  # AUTONUM
    zero_when_blank = ("discount_amount", "tax_amount", "paid_now")  # UI-TRACK F14: normally 0, so not starred
    invoice_number = forms.CharField(max_length=80)
    invoice_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    customer = forms.ModelChoiceField(queryset=Customer.objects.none())
    selling_location = forms.ModelChoiceField(queryset=Location.objects.none())
    cashbox = forms.ModelChoiceField(queryset=Cashbox.objects.none(), required=False)
    discount_amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0, initial=0)
    tax_amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0, initial=0)
    paid_now = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0, initial=0)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    # PERF-001: left empty, the customer's rep or the seller's own employee is used.
    salesperson = forms.ModelChoiceField(queryset=Employee.objects.none(), required=False)

    def __init__(self, *args, lang="ar", own_number="", link_project=False, **kwargs):
        self.own_number = own_number  # an edited draft (sales.drafts): its own number is not "taken"
        super().__init__(*args, **kwargs)
        labels = SALES_LABELS[lang]
        for name, field in self.fields.items():
            field.label = labels[name]
        from settings_core.vocabulary import term

        self.fields["customer"].label = term("the_customer", lang)  # AUDIT-3: the patient, the student...
        self.fields["customer"].queryset = Customer.objects.filter(active=True)
        from staff.services import reps_offered

        reps = reps_offered()  # FEEDBACK-R1: only with the employees module on
        if reps.exists():
            self.fields["salesperson"].queryset = reps
            self.fields["salesperson"].empty_label = "تلقائي: مندوب العميل أو أنت" if lang == "ar" else "Automatic: the customer's rep, or you"
        else:
            del self.fields["salesperson"]
        self.fields["selling_location"].queryset = entity_scope.locations(Location.objects).filter(
            active=True, is_selling_location=True
        )
        self.fields["cashbox"].queryset = entity_scope.cashboxes(Cashbox.objects).filter(active=True)
        if not self.is_bound:
            self.initial.setdefault("invoice_date", timezone.localdate())
        preselect(self, "selling_location", "cashbox")  # UI-TRACK F13
        self.offer_auto_number(lang)
        if link_project:
            self._add_project_field(lang)
        choose_labels(self, lang)  # UX Wave 2: «اختار …», not «---------»

    def _add_project_field(self, lang):
        """The contracting client (11 Dec 2026): the project an invoice belongs to, chosen on the invoice itself. Saved through
        the project page's own link (``projects.services.link_invoice``), which checks the customer and the entity."""

        from projects.models import Project
        from projects.services import OPEN

        field = forms.ModelChoiceField(queryset=Project.objects.filter(status__in=OPEN).select_related("customer").order_by("code"), required=False,
                                       empty_label="من غير مشروع" if lang == "ar" else "No project")
        field.label = "المشروع (اختياري)" if lang == "ar" else "Project (optional)"
        field.label_from_instance = lambda project: f"{project.code} · {project.name} · {project.customer}"
        self.fields["project"] = field

    def clean_invoice_number(self):
        # A taken number was a server error (unique constraint); now it is a field message.
        number = (self.cleaned_data.get("invoice_number") or "").strip()
        if number and number != self.own_number and SalesInvoice.objects.filter(invoice_number=number).exists():  # an edited draft keeps its own
            raise forms.ValidationError("A sales invoice with this number already exists.")
        return number


class SalesLineInputForm(forms.Form):
    item = forms.ModelChoiceField(queryset=Item.objects.none(), required=False)
    description = forms.CharField(max_length=255, required=False)
    quantity = forms.DecimalField(max_digits=14, decimal_places=3, min_value=0, required=False)
    unit_sale_price = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0, required=False)
    line_discount_amount = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, required=False, initial=0
    )

    def __init__(self, *args, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        labels = SALES_LABELS[lang]
        for name, field in self.fields.items():
            field.label = labels[name]
        self.fields["item"].queryset = Item.objects.filter(active=True)
        # UI-TRACK grocery G05: a narrow line shows the start of the choice; let that be the item's name, not its code.
        self.fields["item"].label_from_instance = item_choice_label
        choose_labels(self, lang)  # UX Wave 2
        # UNITS-001: optional bigger unit (carton, box...) when the shop uses units.
        from units.models import ItemUnit
        from units.services import units_enabled

        if units_enabled():
            self.fields["unit"] = forms.ModelChoiceField(
                queryset=ItemUnit.objects.filter(active=True), required=False,
                label="Unit" if lang == "en" else "الوحدة", empty_label="Base unit" if lang == "en" else "الوحدة الأساسية",
            )
        # SERIAL-001: serial / IMEI numbers of the units on this line.
        from serials.services import serials_enabled

        if serials_enabled():
            self.fields["serials"] = forms.CharField(
                max_length=20000, required=False, label="Serial / IMEI numbers" if lang == "en" else "السيريال / IMEI",
                widget=forms.TextInput(attrs={"placeholder": "Comma separated" if lang == "en" else "افصل بينهم بفاصلة", "autocomplete": "off"}),
            )


class BaseSalesLineFormSet(BaseFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        complete_lines = 0
        for form in self.forms:
            data = form.cleaned_data
            supplied = any(
                data.get(name) not in (None, "")
                for name in ("item", "description", "quantity", "unit_sale_price")
            )
            if not supplied:
                continue
            complete_lines += 1
            for name in ("item", "quantity", "unit_sale_price"):
                if data.get(name) in (None, ""):
                    form.add_error(name, "This field is required for a sales line.")
        if complete_lines == 0:
            raise forms.ValidationError("Add at least one sales line.")


SalesLineFormSet = formset_factory(
    SalesLineInputForm,
    formset=BaseSalesLineFormSet,
    extra=1,  # R2: one line to start; "+ سطر جديد" adds more
    max_num=20,
    validate_max=True,
)


class CustomerPaymentForm(Sectioned, AutoNumbered, forms.Form):
    sections_spec = (  # AN3
        ("main", "العميل والمبلغ", "Customer and amount", "", "", ("customer", "amount", "cashbox", "payment_date")),
        ("more", "تفاصيل", "Details", "", "", ("payment_number", "notes")),
    )
    auto_number = ("payment_number", CustomerPayment, "payment_number", "CP-")  # AUTONUM
    payment_number = forms.CharField(max_length=80)
    payment_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    customer = forms.ModelChoiceField(queryset=Customer.objects.none())
    cashbox = forms.ModelChoiceField(queryset=Cashbox.objects.none())
    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))

    LABELS = {
        "ar": {"payment_number": "رقم التحصيل", "payment_date": "تاريخ التحصيل", "customer": "العميل", "cashbox": "الخزنة", "amount": "المبلغ", "notes": "ملاحظات"},
        "en": {"payment_number": "Collection number", "payment_date": "Collection date", "customer": "Customer", "cashbox": "Cashbox", "amount": "Amount", "notes": "Notes"},
    }

    def __init__(self, *args, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.label = self.LABELS[lang][name]
        self.fields["customer"].queryset = Customer.objects.filter(active=True)
        self.fields["cashbox"].queryset = entity_scope.cashboxes(Cashbox.objects).filter(active=True)
        if not self.is_bound:
            self.initial.setdefault("payment_date", timezone.localdate())
        preselect(self, "cashbox")  # UI-TRACK F13
        self.offer_auto_number(lang)
        self.lang = "en" if lang == "en" else "ar"
        choose_labels(self, lang)  # UX Wave 2: «اختار …» and plain-words errors
        plain_errors(self, lang)

    def clean_payment_number(self):
        number = (self.cleaned_data["payment_number"] or "").strip()
        if number and CustomerPayment.objects.filter(payment_number=number).exists():
            raise forms.ValidationError("A customer collection with this number already exists.")
        return number


class SalesReturnForm(AutoNumbered, forms.Form):
    auto_number = ("return_number", SalesReturn, "return_number", "SR-")  # AUTONUM
    return_number = forms.CharField(max_length=80)
    return_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}))

    LABELS = {
        "ar": {"return_number": "رقم المرتجع", "return_date": "تاريخ المرتجع", "reason": "سبب المرتجع"},
        "en": {"return_number": "Return number", "return_date": "Return date", "reason": "Return reason"},
    }

    def __init__(self, *args, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.label = self.LABELS[lang][name]
        if not self.is_bound:
            self.initial["return_date"] = timezone.localdate()
        self.offer_auto_number(lang)

    def clean_return_number(self):
        number = self.cleaned_data["return_number"].strip()
        if number and SalesReturn.objects.filter(return_number=number).exists():
            raise forms.ValidationError("A sales return with this number already exists.")
        return number


class SalesReturnLineForm(forms.Form):
    source_line = forms.ModelChoiceField(queryset=SalesLine.objects.none(), required=False)
    quantity = forms.DecimalField(
        max_digits=14, decimal_places=3, min_value=Decimal("0.001"), required=False
    )

    LABELS = {
        "ar": {"source_line": "بند الفاتورة الأصلي", "quantity": "كمية المرتجع"},
        "en": {"source_line": "Source invoice line", "quantity": "Return quantity"},
    }

    def __init__(self, *args, invoice=None, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.label = self.LABELS[lang][name]
        if invoice is not None:
            self.fields["source_line"].queryset = invoice.lines.select_related("item")


class BaseSalesReturnLineFormSet(BaseFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        selected = 0
        for form in self.forms:
            line = form.cleaned_data.get("source_line")
            quantity = form.cleaned_data.get("quantity")
            if line or quantity:
                selected += 1
                if not line:
                    form.add_error("source_line", "Source line is required.")
                if not quantity:
                    form.add_error("quantity", "Return quantity is required.")
        if not selected:
            raise forms.ValidationError("Add at least one sales return line.")


SalesReturnLineFormSet = formset_factory(
    SalesReturnLineForm,
    formset=BaseSalesReturnLineFormSet,
    extra=5,
    max_num=20,
    validate_max=True,
)


class SalesReturnTableBase(BaseFormSet):
    """UI-TRACK F15: one row per invoice line; a row without a quantity is simply not returned."""

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        for form in self.forms:
            if form.cleaned_data.get("quantity") and not form.cleaned_data.get("source_line"):
                form.add_error("source_line", "Source line is required.")
        if not any(form.cleaned_data.get("quantity") for form in self.forms):
            raise forms.ValidationError("Add at least one sales return line.")


SalesReturnTableFormSet = formset_factory(SalesReturnLineForm, formset=SalesReturnTableBase, extra=0, max_num=500, validate_max=True)


class SalesReturnReversalForm(forms.Form):
    reversal_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}))

    LABELS = {
        "ar": {"reversal_date": "تاريخ العكس", "reason": "سبب العكس"},
        "en": {"reversal_date": "Reversal date", "reason": "Reversal reason"},
    }

    def __init__(self, *args, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.label = self.LABELS[lang][name]
        if not self.is_bound:
            self.initial["reversal_date"] = timezone.localdate()
