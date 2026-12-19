from django import forms

from cashboxes.models import Cashbox, CashboxKind, OpeningBalanceTarget
from cashboxes.services import target_has_operational_use
from config.form_defaults import ZeroWhenBlank, choose_labels
from config.form_sections import Sectioned
from config.numbering import AutoNumbered
from settings_core.templatetags.hesba_format import DEFAULT_UNITS
from settings_core.display_labels import localized_choices
from settings_core.models import ClientProfile

from . import phones
from .models import Category, Customer, Item, Location, Supplier


LABELS = {
    "ar": {
        "location_code": "كود المخزن",
        "entity": "الكيان / الفرع",
        "name_ar": "الاسم بالعربية",
        "name_en": "الاسم بالإنجليزية",
        "description": "الوصف",
        "is_default": "افتراضي",
        "is_receiving_location": "متاح للاستلام",
        "is_selling_location": "متاح للبيع",
        "active": "نشط",
        "supplier_code": "كود المورد",
        "customer_code": "كود العميل",
        "name": "الاسم",
        "phone": "الهاتف",
        "whatsapp": "واتساب",
        "email": "البريد الإلكتروني",
        "address": "العنوان",
        "opening_balance": "الرصيد الافتتاحي",
        "cashbox_code": "كود الخزنة",
        "currency": "العملة",
        "credit_limit": "الحد الائتماني",
        "sales_rep": "المندوب المسؤول",
        "notes": "ملاحظات",
        "category_code": "كود التصنيف",
        "parent": "التصنيف الأب",
        "item_code": "كود الصنف (SKU)",
        "barcode": "الباركود",
        "item_name": "اسم الصنف / الخدمة",
        "category": "التصنيف",
        "size": "المقاس",
        "color": "اللون",
        "unit": "الوحدة",
        "default_sale_price": "سعر البيع الافتراضي",
        "default_purchase_price": "سعر الشراء الافتراضي",
        "min_stock": "الحد الأدنى للمخزون",
        "is_stock_tracked": "يتابع كمخزون",
    },
    "en": {
        "location_code": "Warehouse code",
        "entity": "Entity / branch",
        "name_ar": "Arabic name",
        "name_en": "English name",
        "description": "Description",
        "is_default": "Default",
        "is_receiving_location": "Receiving enabled",
        "is_selling_location": "Selling enabled",
        "active": "Active",
        "supplier_code": "Supplier code",
        "customer_code": "Customer code",
        "name": "Name",
        "phone": "Phone",
        "whatsapp": "WhatsApp",
        "email": "Email",
        "address": "Address",
        "opening_balance": "Opening balance",
        "cashbox_code": "Cashbox code",
        "currency": "Currency",
        "credit_limit": "Credit limit",
        "sales_rep": "Sales rep",
        "notes": "Notes",
        "category_code": "Category code",
        "parent": "Parent category",
        "item_code": "Item code (SKU)",
        "barcode": "Barcode",
        "item_name": "Item / service name",
        "category": "Category",
        "size": "Size",
        "color": "Color",
        "unit": "Unit",
        "default_sale_price": "Default sale price",
        "default_purchase_price": "Default purchase price",
        "min_stock": "Minimum stock",
        "is_stock_tracked": "Track inventory",
    },
}


#: FB2-LOC: what each tick box means, shown under it (a bare "Default" or "Selling enabled" says too little).
HELP = {
    "ar": {
        "is_default": "ده اللي بيتختار لوحده في الفواتير والحركات الجديدة.",
        "is_receiving_location": "ينفع تستلم فيه بضاعة المشتريات والتحويلات.",
        "is_selling_location": "ينفع تبيع منه وتخصم من رصيده في فواتير البيع.",
        "active": "لو شلت العلامة بيختفي من الاختيارات، وحركاته القديمة بتفضل زي ما هي.",
    },
    "en": {
        "is_default": "Picked by itself on new invoices and movements.",
        "is_receiving_location": "Purchases and transfers can be received into it.",
        "is_selling_location": "Sales invoices can sell from it and take from its stock.",
        "active": "Untick to hide it from the choices; its past movements stay as they are.",
    },
}

class HesbaModelForm(Sectioned, forms.ModelForm):
    def __init__(self, *args, lang="ar", **kwargs):
        super().__init__(*args, **kwargs)
        self.lang = "en" if lang == "en" else "ar"
        words = LABELS["en" if lang == "en" else "ar"]
        for name, field in self.fields.items():
            if name in words:
                field.label = words[name]
            if name in HELP[self.lang] and not field.help_text:
                field.help_text = HELP[self.lang][name]
            # Django gives every Textarea rows=10, so setdefault never took: a 270px box for an address.
            if isinstance(field.widget, forms.Textarea) and str(field.widget.attrs.get("rows", "10")) == "10":
                field.widget.attrs["rows"] = 3
            if not isinstance(field.widget, (forms.CheckboxInput, forms.Select)):
                field.widget.attrs.setdefault("autocomplete", "off")
        choose_labels(self, self.lang)  # UX Wave 2: «اختار …», not «---------»


class _EntityField:
    """ENT-001: pick the entity a store or cashbox belongs to (only shown once
    the group has more than one)."""

    def _entity_field(self):
        from entities.services import entities, is_multi_entity, main_entity

        field = self.fields.get("entity")
        if field is None:
            return
        from entities.current import current_entity

        working_in = current_entity()
        # HG-034: inside an entity, a new store or cashbox belongs to it.
        field.queryset = entities().filter(pk=working_in.pk) if working_in else entities()
        field.required = False
        field.empty_label = None
        if not self.instance.pk:
            field.initial = (working_in or main_entity()).pk
        if not is_multi_entity():
            field.widget = forms.HiddenInput()

    def clean_entity(self):
        from entities.current import current_entity

        return self.cleaned_data.get("entity") or current_entity()


class LocationForm(AutoNumbered, _EntityField, HesbaModelForm):
    sections_spec = (
        ("main", "بيانات المخزن", "The store", "اسم المخزن زي ما بتقوله في الشغل.", "The name you use for it day to day.", ("name_ar", "name_en", "location_code", "entity")),
        ("more", "وصف", "Description", "", "", ("description",)),
    )

    auto_number = ("location_code", Location, "location_code", "WH-")  # FB2-LOC: like suppliers and items

    class Meta:
        model = Location
        fields = (
            "location_code",
            "name_ar",
            "name_en",
            "entity",
            "description",
            "is_default",
            "is_receiving_location",
            "is_selling_location",
            "active",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._entity_field()
        self.offer_auto_number(self.lang)


class PhoneChecked:
    """SH-02: a phone is digits with an optional leading +, spaces, dashes and brackets, never letters.

    Only a number that was typed or changed is checked, so an old row with an odd phone still opens and saves
    until someone touches that field. An empty phone stays allowed. Quick-add at the till, online booking,
    education payers and imports build parties through their own code and do not go through this form.
    """

    PHONE_ERROR = phones.PHONE_ERROR

    def _clean_phone_field(self, name):
        value = (self.cleaned_data.get(name) or "").strip()
        if not value or name not in self.changed_data:
            return value
        if not phones.is_plain_phone(value):
            raise forms.ValidationError(self.PHONE_ERROR[self.lang], code="phone")
        return value

    def clean_phone(self):
        return self._clean_phone_field("phone")

    def clean_whatsapp(self):
        return self._clean_phone_field("whatsapp")


class SupplierForm(PhoneChecked, ZeroWhenBlank, AutoNumbered, HesbaModelForm):
    zero_when_blank = ("opening_balance",)
    sections_spec = (
        ("main", "بيانات المورد", "The supplier", "الاسم بس كفاية، والكود بيتعمل لوحده.", "The name is enough; the code is made for you.", ("name", "supplier_code")),
        ("contact", "التواصل", "Contact", "", "", ("phone", "whatsapp", "email", "address")),
        ("account", "الحساب", "Account", "لو ليه فلوس عندك من قبل البرنامج اكتبها هنا، وإلا سيبها فاضية.", "Money you already owed before Hesba; leave it empty if none.", ("opening_balance", "notes")),
    )

    auto_number = ("supplier_code", Supplier, "supplier_code", "S-")  # AUTONUM

    class Meta:
        model = Supplier
        fields = (
            "supplier_code",
            "name",
            "phone",
            "whatsapp",
            "email",
            "address",
            "opening_balance",
            "notes",
            "active",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.offer_auto_number(self.lang)
        if self.instance.pk and target_has_operational_use(
            OpeningBalanceTarget.SUPPLIER, self.instance
        ):
            self.fields["opening_balance"].disabled = True


class CustomerForm(PhoneChecked, ZeroWhenBlank, AutoNumbered, HesbaModelForm):
    zero_when_blank = ("opening_balance", "credit_limit")
    sections_spec = (
        ("main", "بيانات العميل", "The customer", "الاسم بس كفاية، والكود بيتعمل لوحده.", "The name is enough; the code is made for you.", ("name", "customer_code", "sales_rep")),
        ("contact", "التواصل", "Contact", "", "", ("phone", "whatsapp", "email", "address")),
        ("account", "الحساب والآجل", "Account and credit", "سيبها فاضية لو مفيش رصيد قديم ولا حد للآجل.", "Leave empty for no old balance and no credit limit.", ("opening_balance", "credit_limit", "notes")),
    )

    auto_number = ("customer_code", Customer, "customer_code", "C-")  # AUTONUM

    class Meta:
        model = Customer
        fields = (
            "customer_code",
            "name",
            "phone",
            "whatsapp",
            "email",
            "address",
            "opening_balance",
            "credit_limit",
            "sales_rep",
            "notes",
            "active",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.offer_auto_number(self.lang)
        # PERF-001: the rep who looks after this customer, once the employees
        # module is on and has people in it (FEEDBACK-R1).
        from staff.models import Employee
        from staff.services import reps_offered

        reps = reps_offered()
        if reps.exists() and self.instance.pk and self.instance.sales_rep_id:
            reps = Employee.objects.filter(pk=self.instance.sales_rep_id) | reps
        if reps.exists():
            self.fields["sales_rep"].queryset = reps
        else:
            del self.fields["sales_rep"]
        if self.instance.pk and target_has_operational_use(
            OpeningBalanceTarget.CUSTOMER, self.instance
        ):
            self.fields["opening_balance"].disabled = True


class _UsersWidget(forms.CheckboxSelectMultiple):
    """The users of a cashbox. A tick box that is not ticked sends nothing, so the form says it showed the list (``users_shown``):
    a post without it (an older screen, a script) changes nobody's links."""

    def render(self, name, value, attrs=None, renderer=None):
        from django.utils.safestring import mark_safe

        return mark_safe(str(super().render(name, value, attrs, renderer)) + '<input type="hidden" name="users_shown" value="1">')


class CashboxForm(ZeroWhenBlank, AutoNumbered, _EntityField, HesbaModelForm):
    zero_when_blank = ("opening_balance",)
    sections_spec = (
        ("main", "بيانات الخزنة", "The cashbox", "", "", ("name_ar", "name_en", "kind", "cashbox_code", "currency", "entity")),
        ("bank", "بيانات البنك", "Bank details", "للحساب البنكي بس: بتظهر في مطابقة كشف الحساب.", "For a bank account only: shown when matching its statement.",
         ("bank_name", "account_number", "iban")),
        ("money", "الرصيد", "Balance", "الفلوس اللي فيها النهارده قبل أي حركة، أو سيبها فاضية.", "The cash in it today before any movement, or leave it empty.", ("opening_balance", "notes")),
        ("users", "مين بيستخدم الخزنة دي", "Who uses this cashbox",
         "اختار اللي بيشتغلوا على الخزنة دي. أي مستخدم تختاره (محاسب أو غيره) هيشوف ويصرف من الخزن اللي مربوط بيها بس، ومايشوفش باقي الخزن. لو شيلته من كل الخزن هيرجع يشوفها كلها. المالك بيشوف كل الخزن دايمًا. سيبها فاضية لو مش عايز تحدد حد.",
         "Choose who works with this cashbox. A user you pick (an accountant or anyone) sees and pays from the cashboxes they are linked to only, and no other cashbox. Remove them from every cashbox and they see them all again. The owner always sees every cashbox. Leave it empty to limit nobody.",
         ("users",)),
    )
    KIND_WORDS = {
        "ar": {"kind": "النوع", "bank_name": "اسم البنك", "account_number": "رقم الحساب", "iban": "IBAN",
               "kind_help": "حساب بنكي: فلوسه بتتسجل في حساب البنوك، وتقدر تطابقه على كشف البنك.", "bank_needed": "اكتب اسم البنك."},
        "en": {"kind": "Kind", "bank_name": "Bank", "account_number": "Account number", "iban": "IBAN",
               "kind_help": "Bank account: its money sits in the banks account, and you can match it against the bank statement.", "bank_needed": "Type the bank's name."},
    }

    auto_number = ("cashbox_code", Cashbox, "cashbox_code", "CB-")  # FB2-CASHBOX: like suppliers and items

    class Meta:
        model = Cashbox
        fields = (
            "cashbox_code",
            "name_ar",
            "name_en",
            "kind",
            "bank_name",
            "account_number",
            "iban",
            "entity",
            "opening_balance",
            "currency",
            "is_default",
            "notes",
            "active",
        )

    def __init__(self, *args, by=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.by = by
        self._users_field()
        self._entity_field()
        self.offer_auto_number(self.lang)
        if not self.instance.pk:
            # SETTINGS-002: a new cashbox starts in the company currency.
            profile = ClientProfile.get_active()
            if profile is not None:
                self.fields["currency"].initial = profile.default_currency
        if self.instance.pk and target_has_operational_use(
            OpeningBalanceTarget.CASHBOX, self.instance
        ):
            self.fields["opening_balance"].disabled = True
            self.fields["currency"].disabled = True
            self.fields["kind"].disabled = True  # T3: its history stays where the journal put it
        words = self.KIND_WORDS[self.lang]
        for name in ("kind", "bank_name", "account_number", "iban"):
            self.fields[name].label = words[name]
        self.fields["kind"].help_text = words["kind_help"]
        # S6 (HG-071): a gift-card box is made by the gift-card screens only, one per entity.
        self.fields["kind"].choices = [choice for choice in localized_choices(Cashbox, "kind", self.lang) if choice[0] != CashboxKind.GIFT_CARD]
        self.fields["kind"].required = False  # left out (an older screen, an import): a cash cashbox, as before T3

    def _users_field(self):
        """HG-154: who works with this cashbox. Offered to whoever may manage cashboxes; the owner and a user who keeps an
        expenses-only custody (which already limits them to its cashbox) are not offered."""

        from django.contrib.auth import get_user_model

        from cashboxes.access import users_of
        from reports.navigation import display_name

        people = get_user_model().objects.filter(is_active=True, is_superuser=False, expense_custody__isnull=True) \
            .exclude(hesba_profile__role__code="owner").select_related("hesba_profile").order_by("username")
        field = forms.ModelMultipleChoiceField(queryset=people, required=False, widget=_UsersWidget, label=self.USERS_LABEL[self.lang])
        field.label_from_instance = lambda user: display_name(user)
        self.fields["users"] = field
        if self.instance.pk:
            field.initial = [user.pk for user in users_of(self.instance)]

    USERS_LABEL = {"ar": "المستخدمين", "en": "Users"}

    def clean_kind(self):
        if self.fields["kind"].disabled:
            return self.instance.kind
        return self.cleaned_data.get("kind") or CashboxKind.CASH

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("kind") == CashboxKind.BANK and not (cleaned.get("bank_name") or "").strip():
            self.add_error("bank_name", self.KIND_WORDS[self.lang]["bank_needed"])
        if cleaned.get("kind") == CashboxKind.CASH:
            cleaned["bank_name"] = cleaned["account_number"] = cleaned["iban"] = ""
        if cleaned.get("users") and cleaned.get("active") is False:
            self.add_error("users", self.NOT_ACTIVE[self.lang])  # a limited user would be left with a cashbox they cannot pick
        return cleaned

    NOT_ACTIVE = {"ar": "الخزنة متوقفة، فمينفعش تحدد مستخدمين عليها.", "en": "The cashbox is switched off, so users cannot be limited to it."}

    def save(self, commit=True):
        from django.db import transaction

        from cashboxes.access import set_users

        with transaction.atomic():
            cashbox = super().save(commit=commit)
            if commit and self.data.get("users_shown") and "users" in self.cleaned_data and self.by is not None:
                set_users(cashbox, list(self.cleaned_data["users"]), self.by, self.lang)
        return cashbox


class CategoryForm(AutoNumbered, HesbaModelForm):
    sections_spec = (
        ("main", "بيانات التصنيف", "The category", "", "", ("name_ar", "name_en", "category_code", "parent")),
    )

    auto_number = ("category_code", Category, "category_code", "CAT-")  # UI-TRACK F11: like warehouses and items

    class Meta:
        model = Category
        fields = ("category_code", "name_ar", "name_en", "parent", "active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.offer_auto_number(self.lang)

    def clean_parent(self):
        parent = self.cleaned_data.get("parent")
        if parent is None or not self.instance.pk:
            return parent

        cursor = parent
        visited = set()
        while cursor is not None and cursor.pk not in visited:
            if cursor.pk == self.instance.pk:
                raise forms.ValidationError(
                    "لا يمكن جعل التصنيف تابعًا لنفسه أو لأحد فروعه."
                )
            visited.add(cursor.pk)
            cursor = cursor.parent
        return parent


class ItemForm(ZeroWhenBlank, AutoNumbered, HesbaModelForm):
    # UX Wave 2: on a new item the prices are optional (empty counts as 0, as the model's default) and start empty, not 0.
    zero_when_blank = ("min_stock", "default_sale_price", "default_purchase_price")
    sections_spec = (
        ("main", "الصنف", "The item", "الاسم والتصنيف. الكود بيتعمل لوحده، والباركود لو موجود.", "Name and category. The code is made for you; add the barcode if it has one.", ("item_name", "category", "unit", "item_code", "barcode")),
        ("variant", "المقاس واللون", "Size and colour", "", "", ("size", "color")),
        ("prices", "الأسعار", "Prices", "سعر الشراء والبيع للوحدة.", "Purchase and sale price per unit.", ("default_purchase_price", "default_sale_price")),
        ("stock", "المخزون", "Stock", "لو الكمية نزلت عن الحد الأدنى هيظهرلك تنبيه. سيبها فاضية لو مش محتاج.", "You get a warning when stock drops below it. Leave empty if you don't need one.", ("min_stock",)),
    )

    auto_number = ("item_code", Item, "item_code", "IT-")  # AUTONUM

    class Meta:
        model = Item
        fields = (
            "item_code",
            "barcode",
            "item_name",
            "category",
            "size",
            "color",
            "unit",
            "default_sale_price",
            "default_purchase_price",
            "min_stock",
            "is_stock_tracked",
            "active",
        )

    def __init__(self, *args, can_view_cost=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.offer_auto_number(self.lang)
        if self.instance.pk:  # empty means 0 for a new item only; on edit a cleared price is refused as before
            self.zero_when_blank = ("min_stock",)
            for name in ("default_sale_price", "default_purchase_price"):
                if name in self.fields:
                    self.fields[name].required = True
        if not self.instance.pk and not self.is_bound:
            for name in self.zero_when_blank:
                if not self.initial.get(name):
                    self.initial[name] = None
        if "unit" in self.fields and str(self.initial.get("unit") or "").strip().casefold() in DEFAULT_UNITS:
            self.initial["unit"] = "piece" if self.lang == "en" else "قطعة"  # UI-TRACK F01: not the English "unit"
        if "category" in self.fields:  # FB-TYPES: a new category without leaving the item
            self.fields["category"].widget.attrs.update({"data-quick-add": "+ New category…" if self.lang == "en" else "+ تصنيف جديد…",
                                                         "data-quick-add-url": "/master-data/categories/quick/"})
        if not can_view_cost:
            self.fields.pop("default_purchase_price", None)
        # UI-TRACK grocery G01: size and colour belong to a trade that sells sizes and colours.
        from settings_core.capabilities import capability_enabled

        if not capability_enabled("variants"):
            for name in ("size", "color"):
                if not getattr(self.instance, name, ""):  # a value already typed stays editable
                    self.fields.pop(name, None)
        else:
            self._suggest_sizes()
            if not self.instance.pk:
                self._offer_variants()

    def _suggest_sizes(self):
        """AN7 (F32): a single item's size and colour offer the same standard lists as the variants picker,
        and "لارج" is kept as "L", so one size is never two in the reports."""

        from variants.standard import COLORS, NUMBER_SIZES, SIZES, SuggestInput

        if "size" in self.fields:
            self.fields["size"].widget = SuggestInput("sizes", SIZES + NUMBER_SIZES, self.fields["size"].widget.attrs)
        if "color" in self.fields:
            self.fields["color"].widget = SuggestInput("colors", COLORS["en" if self.lang == "en" else "ar"], self.fields["color"].widget.attrs)

    NEGATIVE_PRICE = {"ar": "السعر مينفعش يبقى بالسالب. اكتب صفر لو الصنف ببلاش.", "en": "The price cannot be negative. Type 0 for a free item."}

    def _price_not_negative(self, name):
        value = self.cleaned_data.get(name)
        if value is not None and value < 0:
            raise forms.ValidationError(self.NEGATIVE_PRICE[self.lang], code="negative_price")
        return value

    def clean_default_sale_price(self):
        return self._price_not_negative("default_sale_price")

    def clean_default_purchase_price(self):
        return self._price_not_negative("default_purchase_price")

    def clean_size(self):
        from variants.standard import standard_size

        return standard_size(self.cleaned_data.get("size", ""))

    def clean_color(self):
        from variants.standard import standard_color

        return standard_color(self.cleaned_data.get("color", ""))

    #: AN5 (Ahmed: "اسم صنف واحد وتحته مقاسات وألوان كتير، وكل واحد بكوده وباركوده زي أمازون ونون").
    VARIANT_FIELDS = ("has_variants", "sizes_std", "sizes_extra", "colors_std", "colors_extra")
    VARIANT_WORDS = {
        "ar": {"has_variants": "الصنف ده له مقاسات وألوان", "has_variants_help": "هيتعمل صنف لكل مقاس ولون، كل واحد بكوده وباركوده ومخزونه.",
               "sizes": "المقاسات", "colors": "الألوان", "extra": "غير اللي فوق؟ اكتبها وافصل بفاصلة", "none": "اختار مقاس أو لون واحد على الأقل."},
        "en": {"has_variants": "This item comes in sizes and colours", "has_variants_help": "One item is made per size and colour, each with its own code, barcode and stock.",
               "sizes": "Sizes", "colors": "Colours", "extra": "Others? Type them, comma separated", "none": "Pick at least one size or one colour."},
    }
    variant_sizes = variant_colors = ()

    def _offer_variants(self):
        from variants.standard import color_choices, size_choices

        words = self.VARIANT_WORDS[self.lang]
        self.fields["has_variants"] = forms.BooleanField(required=False, label=words["has_variants"], help_text=words["has_variants_help"])
        self.fields["sizes_std"] = forms.MultipleChoiceField(required=False, label=words["sizes"], choices=size_choices(), widget=forms.CheckboxSelectMultiple)
        self.fields["colors_std"] = forms.MultipleChoiceField(required=False, label=words["colors"], choices=color_choices(self.lang), widget=forms.CheckboxSelectMultiple)
        for kind in ("sizes", "colors"):
            self.fields[f"{kind}_extra"] = forms.CharField(required=False, max_length=400, label=words["extra"],
                                                           widget=forms.TextInput(attrs={"autocomplete": "off", "data-variant-extra": kind}))
        self.drawn_apart = self.VARIANT_FIELDS
        self.section_inserts = {"main": "variants/_item_picker.html"}

    @property
    def offers_variants(self):
        return "has_variants" in self.fields

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("has_variants"):
            return cleaned
        from variants.services import parse_values

        self.variant_sizes = parse_values(",".join([*cleaned.get("sizes_std", []), cleaned.get("sizes_extra", "")]))
        self.variant_colors = parse_values(",".join([*cleaned.get("colors_std", []), cleaned.get("colors_extra", "")]))
        if not self.variant_sizes and not self.variant_colors:
            self.add_error("has_variants", self.VARIANT_WORDS[self.lang]["none"])
        cleaned["size"] = cleaned["color"] = ""  # every combination carries its own
        cleaned["barcode"] = ""  # and its own barcode
        return cleaned

    def create_variants(self, user):
        """AN5: the model and one item per size and colour (variants.services), instead of a single item."""

        from config.numbering import next_in_series
        from variants.models import VariantGroup
        from variants.services import create_group

        data = self.cleaned_data
        # A code typed by hand names the model; an automatic one comes from the models' own series,
        # so the next plain item can never be handed the same number.
        code = next_in_series(VariantGroup, "code", "MD-") if self.auto_filled else data["item_code"]
        group, created = create_group(
            code=code, name=data["item_name"], sizes=list(self.variant_sizes), colors=list(self.variant_colors),
            sale_price=data.get("default_sale_price") or 0, purchase_price=data.get("default_purchase_price") or 0,
            unit=data.get("unit") or "unit", category=data.get("category"), barcodes=True, user=user,
        )
        if data.get("min_stock"):
            Item.objects.filter(pk__in=[item.pk for item in created]).update(min_stock=data["min_stock"])
        return group, created

    def clean_unit(self):
        """Codex #233: the default unit is stored once, language-neutral; screens show it in their language."""

        unit = (self.cleaned_data.get("unit") or "").strip()
        return "unit" if unit.casefold() in DEFAULT_UNITS else unit
