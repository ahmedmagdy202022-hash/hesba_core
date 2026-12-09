import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from config.money import money_round


def _main_entity():
    from entities.services import main_entity

    return main_entity()


def new_qr_key():
    """R5a (HG-115): an unguessable key for a table's printed QR (128 bits, URL-safe). A module-level function: a migration names it."""

    return secrets.token_urlsafe(16)


class DiningTable(models.Model):
    """RESTO-001: a table in the hall (or a seat at the bar).

    Restaurants R12 (HG-108): a table belongs to one entity (branch), and its name is unique within that entity, so every
    branch can have its «T1». The column is NOT NULL, unlike the older entity columns where an empty entity means the main
    one (HG-034): a unique constraint treats NULLs as different, so with NULL rows two main-entity «T1» would pass the
    database. A table made without an entity gets the main one in ``save()``, as a location does."""

    name = models.CharField(max_length=40)
    area = models.CharField(max_length=60, blank=True, help_text="Hall, terrace, family section…")
    seats = models.PositiveSmallIntegerField(default=4)
    sort_order = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, related_name="dining_tables")
    #: R5a (HG-115): what the table's printed QR carries (``/t/<qr_key>/``): random and unique, the only thing that opens the table's
    #: public menu. «غيّر الكود» makes a new one, which kills the printed card at once. Never shown on any public page.
    qr_key = models.CharField(max_length=40, unique=True, default=new_qr_key, editable=False)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [models.UniqueConstraint(fields=["entity", "name"], name="restaurant_table_name_per_entity")]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if self.entity_id is None:
            self.entity = _main_entity()
        super().save(*args, **kwargs)


class OrderKind(models.TextChoices):
    DINE_IN = "dine_in", "Dine in"
    TAKEAWAY = "takeaway", "Takeaway"
    DELIVERY = "delivery", "Delivery"


class OrderStatus(models.TextChoices):
    OPEN = "open", "Open"
    PAID = "paid", "Paid"
    CANCELLED = "cancelled", "Cancelled"
    #: R2a (HG-111): folded into another open order: two tables merged, or a part of a bill put back. Its lines are that order's now.
    MERGED = "merged", "Merged"


class Order(models.Model):
    """An order being taken; paying it makes one posted sales invoice through the POS engine."""

    number = models.CharField(max_length=30, unique=True)
    kind = models.CharField(max_length=20, choices=OrderKind.choices, default=OrderKind.DINE_IN)
    table = models.ForeignKey(DiningTable, on_delete=models.PROTECT, null=True, blank=True, related_name="orders")
    status = models.CharField(max_length=20, choices=OrderStatus.choices, default=OrderStatus.OPEN)
    customer = models.ForeignKey("master_data.Customer", on_delete=models.PROTECT, null=True, blank=True, related_name="restaurant_orders")
    waiter = models.ForeignKey("staff.Employee", on_delete=models.SET_NULL, null=True, blank=True, related_name="restaurant_orders")
    guests = models.PositiveSmallIntegerField(default=1)
    address = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=50, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    #: RESTO-003: who takes a delivery out, when it left, and what the customer pays for it (billed as its own invoice line).
    driver = models.ForeignKey("staff.Employee", on_delete=models.SET_NULL, null=True, blank=True, related_name="deliveries")
    dispatched_at = models.DateTimeField(null=True, blank=True)
    delivery_fee = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    invoice = models.OneToOneField("sales.SalesInvoice", on_delete=models.PROTECT, null=True, blank=True, related_name="restaurant_order")
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="restaurant_orders")
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    #: R12 (HG-108): the branch the order belongs to, set when it is opened: the table's for dine-in, the working entity's for
    #: takeaway and delivery. Its bill posts to this entity's selling store and cashbox, whatever entity the biller works in.
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, related_name="restaurant_orders")
    #: R2a (HG-111): «ادفع جزء»: a part of this order's bill, opened with some of its lines to be paid on its own invoice. It has
    #: no table while open (one open order per table), takes the table's once paid, and is counted in its parent's order.
    split_from = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="splits")
    #: R2a (HG-111): the order this one was folded into (status MERGED): the receiving table, or the parent of a part put back.
    merged_into = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="merged_orders")
    #: R11 (HG-117): the brand the order was sold under («برجر هاوس»): a label on the order, never money or stock. Empty when no brand was set up
    #: when it was opened. A part of a bill takes its parent's.
    brand = models.ForeignKey("restaurant.Brand", on_delete=models.PROTECT, null=True, blank=True, related_name="orders")

    class Meta:
        ordering = ["-opened_at"]
        constraints = [
            # One open order per table: the second waiter joins the first's order.
            models.UniqueConstraint(fields=["table"], condition=Q(status="open"), name="restaurant_one_open_order_per_table"),
        ]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if self.entity_id is None:  # the services always say; a caller written before R12 gets the table's, else the main one
            self.entity_id = self.table.entity_id if self.table_id else _main_entity().pk
        super().save(*args, **kwargs)

    @property
    def home_table(self):
        """R2a: the table the order is served at: its own, or for a part of a bill its parent's (a part has none while open)."""

        if self.table_id:
            return self.table
        return self.split_from.table if self.split_from_id else None

    def live_lines(self):
        return [line for line in self.lines.all() if not line.voided]

    @property
    def total(self):
        return money_round(sum((line.amount for line in self.live_lines()), Decimal("0.00")) + (self.delivery_fee or Decimal("0")))


class KitchenStation(models.Model):
    """Restaurants R4 (HG-097): a place that cooks or pours part of the menu (the kitchen, the bar, the sweets counter).

    Sending an order to the kitchen makes one ticket per station; an item goes to the station that holds its category, and
    whatever no station holds goes to the default one. It belongs to one entity (a record made without one belongs to the main
    entity, as a cashbox does), so a branch's screen only ever shows that branch's stations."""

    name_ar = models.CharField(max_length=60)
    name_en = models.CharField(max_length=60, blank=True)
    sort = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False, help_text="Takes every item whose category no station holds.")
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, null=True, blank=True, related_name="kitchen_stations")
    categories = models.ManyToManyField("master_data.Category", blank=True, related_name="kitchen_stations")

    class Meta:
        ordering = ["sort", "pk"]

    def __str__(self):
        return self.name_ar

    def label(self, lang="ar"):
        return (self.name_en if lang == "en" and self.name_en else self.name_ar)

    def save(self, *args, **kwargs):
        if self.entity_id is None:  # as Cashbox.save: a record made without an entity belongs to the main one
            self.entity = _main_entity()
        super().save(*args, **kwargs)


class Brand(models.Model):
    """Restaurants R11 (HG-117): a name the kitchen sells under («برجر هاوس», «بيتزا نايل»): several brands from one kitchen.

    A label on the order, its ticket, its check and its receipt. The kitchen's stock, the till, the invoice and the tax registration
    are the company's, one for every brand: a brand is not an entity (a location belongs to one entity, so separate entities could not
    share one kitchen's stock). It belongs to one branch (entity), like a table or a zone: its name is unique within that branch
    (a brand with no entity belongs to the main one, filled in ``save()``), and at most one brand of a branch is its default (a partial
    unique constraint; the service moves it under a lock). ``categories`` is the brand's menu: empty means the whole menu. A brand an
    order carries is switched off, never deleted (``Order.brand`` protects it)."""

    name_ar = models.CharField(max_length=60)
    name_en = models.CharField(max_length=60, blank=True)
    header = models.CharField(max_length=80, blank=True, help_text="A short line printed under the brand's name on the check and the receipt.")
    sort = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False, help_text="The brand dine-in orders and an unchosen takeaway or delivery take.")
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, related_name="restaurant_brands")
    categories = models.ManyToManyField("master_data.Category", blank=True, related_name="restaurant_brands")

    class Meta:
        ordering = ["sort", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["entity", "name_ar"], name="restaurant_brand_name_per_entity"),
            models.UniqueConstraint(fields=["entity"], condition=Q(is_default=True), name="restaurant_one_default_brand_per_entity"),
        ]

    def __str__(self):
        return self.name_ar

    def label(self, lang="ar"):
        return self.name_en if lang == "en" and self.name_en else self.name_ar

    def save(self, *args, **kwargs):
        if self.entity_id is None:
            self.entity = _main_entity()
        super().save(*args, **kwargs)


class KitchenTicket(models.Model):
    """What was sent to a kitchen station in one go; printed on that station's printer and shown on its screen.

    ``station`` is empty for a ticket made with no station set up (and for every ticket made before stations existed): it then
    holds the whole send, exactly as before, and belongs to the main entity."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="tickets")
    sequence = models.PositiveSmallIntegerField()
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="kitchen_tickets")
    sent_at = models.DateTimeField(auto_now_add=True)
    station = models.ForeignKey(KitchenStation, on_delete=models.PROTECT, null=True, blank=True, related_name="tickets")
    done_at = models.DateTimeField(null=True, blank=True, help_text="When the station finished the whole ticket (tap the card).")

    class Meta:
        ordering = ["order", "sequence"]
        constraints = [models.UniqueConstraint(fields=["order", "sequence"], name="restaurant_ticket_sequence")]


class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey("master_data.Item", on_delete=models.PROTECT, related_name="restaurant_lines")
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    note = models.CharField(max_length=120, blank=True, help_text="For the kitchen: no onions, extra spicy…")
    ticket = models.ForeignKey(KitchenTicket, on_delete=models.SET_NULL, null=True, blank=True, related_name="lines")
    voided = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    #: R4: when the station marked this line ready. On a voided line the same stamp means "the kitchen has seen the void":
    #: voiding clears it, and the kitchen's tap on the struck-through line sets it again.
    ready_at = models.DateTimeField(null=True, blank=True)
    #: R4 (from R13's audit-only reason): why a line that had gone to the kitchen was voided, shown on the order and on the card.
    void_reason = models.CharField(max_length=255, blank=True)
    #: R1a (HG-109): a priced add-on is its own line under its dish (``restaurant.modifiers``): the dish's quantity, its own
    #: item's price. It moves with its dish and never on its own. Empty on every dish and on every line made before R1a.
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="children")
    #: R1a: what was chosen, as printed: on a dish, its free choices («ميديم · من غير بصل»); on an add-on, its option's name
    #: («جبنة زيادة»), which the bill row and the kitchen ticket print. Empty on a plain line.
    options = models.CharField(max_length=255, blank=True, default="")
    #: R1b (HG-112): what one unit of this line is sold below its menu price: a combo component's share of the combo's saving
    #: (``restaurant.combos.spread``). The invoice row's ``line_discount_amount`` is this times the quantity. 0.00 on every other line.
    discount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    #: R1b: the combo this line is a component of, and which combo taken on the order (``bundle``, numbered from 1 per order):
    #: the components of one combo taken share it and move together. Each combo taken is its own bundle of quantity-1 lines.
    #: Empty on every other line, and on an add-on (it follows its component through ``parent``).
    combo = models.ForeignKey("Combo", on_delete=models.PROTECT, null=True, blank=True, related_name="lines")
    bundle = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["pk"]
        constraints = [models.CheckConstraint(condition=Q(discount__gte=0), name="restaurant_line_discount_not_negative")]

    @property
    def gross(self):
        """The line at its menu price."""

        return money_round(self.quantity * self.unit_price)

    @property
    def line_discount(self):
        """R1b: what the line is sold below its menu price (its invoice row's ``line_discount_amount``)."""

        return money_round(self.quantity * self.discount) if self.discount else Decimal("0.00")

    @property
    def amount(self):
        """What the line charges before VAT: its menu price less its discount (a plain line has none)."""

        return self.gross - self.line_discount


class DishIngredient(models.Model):
    """RESTO-002: what one plate of a dish uses, for its cost and margin (HG-044, read-only part).

    Reading only: nothing here takes ingredients out of stock. Selling a dish
    deducts nothing until Ahmed decides HG-044's ingredient deduction."""

    dish = models.ForeignKey("master_data.Item", on_delete=models.CASCADE, related_name="dish_ingredients")
    ingredient = models.ForeignKey("master_data.Item", on_delete=models.PROTECT, related_name="used_in_dishes")
    quantity = models.DecimalField(max_digits=12, decimal_places=3, help_text="Per plate, in the ingredient's unit.")

    class Meta:
        ordering = ["dish", "ingredient__item_name"]
        constraints = [models.UniqueConstraint(fields=["dish", "ingredient"], name="restaurant_one_line_per_ingredient")]

    def __str__(self):
        return f"{self.dish_id}:{self.ingredient_id}"


class ModifierGroup(models.Model):
    """Restaurants R1a (HG-109): a question a dish asks when it is ordered: «درجة الاستواء» (choose 1, required), «إضافات»
    (up to 3, optional). The rules live in ``restaurant.modifiers``.

    Company-wide, like the menu itself: the dishes (``master_data.Item``), their recipes (``DishIngredient``) and their sizes
    (``variants.VariantGroup``) carry no entity, so a dish asks the same questions in every branch."""

    name_ar = models.CharField(max_length=80)
    name_en = models.CharField(max_length=80, blank=True)
    min_choices = models.PositiveSmallIntegerField(default=0, help_text="0 means the group is optional.")
    max_choices = models.PositiveSmallIntegerField(default=1)
    sort = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort", "pk"]
        constraints = [
            models.CheckConstraint(condition=Q(max_choices__gte=1) & Q(min_choices__lte=models.F("max_choices")), name="restaurant_modifier_group_min_max"),
        ]

    def __str__(self):
        return self.name_ar

    def label(self, lang="ar"):
        return self.name_en if lang == "en" and self.name_en else self.name_ar


class ModifierOption(models.Model):
    """One answer in a group. With an ``item`` it is a priced add-on: its price, VAT rate, e-receipt code and stock are that
    item's, and it becomes its own order line under the dish. Without one it is a free choice: it costs nothing and is
    printed with the dish."""

    group = models.ForeignKey(ModifierGroup, on_delete=models.CASCADE, related_name="options")
    name_ar = models.CharField(max_length=80)
    name_en = models.CharField(max_length=80, blank=True)
    item = models.ForeignKey("master_data.Item", on_delete=models.PROTECT, null=True, blank=True, related_name="modifier_options")
    sort = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["group", "sort", "pk"]

    def __str__(self):
        return self.name_ar

    def label(self, lang="ar"):
        return self.name_en if lang == "en" and self.name_en else self.name_ar


class MenuItemModifierGroup(models.Model):
    """Which dishes ask which questions, in which order."""

    item = models.ForeignKey("master_data.Item", on_delete=models.CASCADE, related_name="modifier_links")
    group = models.ForeignKey(ModifierGroup, on_delete=models.CASCADE, related_name="dish_links")
    sort = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["item", "sort", "pk"]
        constraints = [models.UniqueConstraint(fields=["item", "group"], name="restaurant_one_link_per_dish_group")]


class Combo(models.Model):
    """Restaurants R1b (HG-112): a meal deal («وجبة برجر»): one choice from each slot for one price.

    It is sold through its own menu item (a non-stock service item whose sale price is the combo's price), but that item
    never goes on a bill: taking a combo puts its chosen components on the order, each at its own menu price, with the
    saving spread over them as line discounts (``restaurant.combos``). Company-wide, like the menu."""

    item = models.OneToOneField("master_data.Item", on_delete=models.PROTECT, related_name="combo")
    name_en = models.CharField(max_length=80, blank=True)
    sort = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort", "pk"]

    def __str__(self):
        return self.item.item_name

    def label(self, lang="ar"):
        return self.name_en if lang == "en" and self.name_en else self.item.item_name

    @property
    def price(self):
        return money_round(self.item.default_sale_price)


class ComboSlot(models.Model):
    """One place in a combo that takes exactly one choice: «الساندويتش», «البطاطس», «المشروب»."""

    combo = models.ForeignKey(Combo, on_delete=models.CASCADE, related_name="slots")
    name_ar = models.CharField(max_length=80)
    name_en = models.CharField(max_length=80, blank=True)
    sort = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["combo", "sort", "pk"]

    def __str__(self):
        return self.name_ar

    def label(self, lang="ar"):
        return self.name_en if lang == "en" and self.name_en else self.name_ar


class ComboChoice(models.Model):
    """An item a slot offers, and what choosing it adds to the combo's price («بطاطس كبيرة» +10.00)."""

    slot = models.ForeignKey(ComboSlot, on_delete=models.CASCADE, related_name="choices")
    item = models.ForeignKey("master_data.Item", on_delete=models.PROTECT, related_name="combo_choices")
    upcharge = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    sort = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["slot", "sort", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["slot", "item"], name="restaurant_one_choice_per_slot_item"),
            models.CheckConstraint(condition=Q(upcharge__gte=0), name="restaurant_combo_upcharge_not_negative"),
        ]

    def __str__(self):
        return f"{self.slot_id}:{self.item_id}"


class RequestKind(models.TextChoices):
    ORDER = "order", "Order"
    CALL = "call_waiter", "Call the waiter"
    BILL = "bill", "Bring the bill"


class RequestStatus(models.TextChoices):
    NEW = "new", "New"
    ACCEPTED = "accepted", "Accepted"
    DECLINED = "declined", "Declined"


class TableRequest(models.Model):
    """Restaurants R5a (HG-115): what a guest asked for from the table's QR page: an order, the waiter, or the bill.

    Public input never writes an order line: a request only waits here (``restaurant.qr``) until a member of staff accepts it.
    ``items`` is the normalised cart, [{"item": pk, "quantity": n, "options": [option pks], "note": ""}]: no price and no name,
    so what an accepted request adds is priced at the menu at that moment. ``entity`` is the table's, so a branch's screens
    see only that branch's requests (R12)."""

    table = models.ForeignKey(DiningTable, on_delete=models.CASCADE, related_name="requests")
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, related_name="table_requests")
    kind = models.CharField(max_length=20, choices=RequestKind.choices, default=RequestKind.ORDER)
    items = models.JSONField(default=list, blank=True)
    note = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=20, choices=RequestStatus.choices, default=RequestStatus.NEW)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="handled_table_requests")
    handled_at = models.DateTimeField(null=True, blank=True)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, null=True, blank=True, related_name="table_requests")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["table", "status"], name="restaurant_req_table_status")]

    def __str__(self):
        return f"{self.table_id}:{self.kind}:{self.status}"

    def save(self, *args, **kwargs):
        if self.entity_id is None:
            self.entity_id = self.table.entity_id
        super().save(*args, **kwargs)


class DeliveryZone(models.Model):
    """Restaurants R7 (HG-116): a delivery area with the fee its customers pay («المعادي» 20.00) and how long it usually takes.

    Belongs to one entity (branch), like a table: its name is unique within that branch (a zone with no entity belongs to the
    main one, filled in ``save()``), and a branch's screens only ever list that branch's zones. A zone that was ever used is
    switched off, never deleted (``CustomerAddress.zone`` protects it). The fee only pre-fills the delivery order's own fee:
    it rides on the existing ``DELIVERY-FEE`` invoice line and no posting changes."""

    name_ar = models.CharField(max_length=80)
    name_en = models.CharField(max_length=80, blank=True)
    fee = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    minutes = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Usual delivery time, for the caller.")
    active = models.BooleanField(default=True)
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, related_name="delivery_zones")

    class Meta:
        ordering = ["name_ar", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["entity", "name_ar"], name="restaurant_zone_name_per_entity"),
            models.CheckConstraint(condition=Q(fee__gte=0), name="restaurant_zone_fee_not_negative"),
        ]

    def __str__(self):
        return self.name_ar

    def label(self, lang="ar"):
        return self.name_en if lang == "en" and self.name_en else self.name_ar

    def save(self, *args, **kwargs):
        if self.entity_id is None:
            self.entity = _main_entity()
        super().save(*args, **kwargs)


class CustomerAddress(models.Model):
    """Restaurants R7 (HG-116): one of a customer's saved delivery addresses («البيت», «الشغل»). ``Customer.address`` stays the
    card's single free-text line; these are what the call screen offers, default first.

    A customer has at most one default (a partial unique constraint; the service clears the old one under a lock). An address
    that is switched off is never the default and is never offered."""

    customer = models.ForeignKey("master_data.Customer", on_delete=models.PROTECT, related_name="delivery_addresses")
    label = models.CharField(max_length=60, blank=True)
    address = models.CharField(max_length=255)
    area = models.CharField(max_length=80, blank=True)
    landmark = models.CharField(max_length=120, blank=True)
    zone = models.ForeignKey(DeliveryZone, on_delete=models.PROTECT, null=True, blank=True, related_name="addresses")
    is_default = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_default", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["customer"], condition=Q(is_default=True), name="restaurant_one_default_address"),
        ]

    def __str__(self):
        return f"{self.customer_id}:{self.label or self.address[:20]}"


class ReservationStatus(models.TextChoices):
    """R8 (HG-118): a table booking's life. ``booked``, ``confirmed``, ``cancelled`` and ``no_show`` are the names
    ``deposits.services`` (S5, HG-069) reads (``take`` on booked/confirmed, ``is_late`` on no_show)."""

    BOOKED = "booked", "Booked"
    CONFIRMED = "confirmed", "Confirmed"
    SEATED = "seated", "Seated"
    CANCELLED = "cancelled", "Cancelled"
    NO_SHOW = "no_show", "No-show"


#: The statuses that hold a table: two of them on one table may not overlap in time.
LIVE_RESERVATION_STATUSES = (ReservationStatus.BOOKED, ReservationStatus.CONFIRMED, ReservationStatus.SEATED)


class TableReservation(models.Model):
    """Restaurants R8 (HG-118): a table booked for a party at a time («حجز طاولة»).

    Not ``appointments.Appointment``: that one is per employee and service and its clash check is per employee; a table needs
    a seat count and a clash check per table. The rules live in ``restaurant.reservations``: no two live reservations on one
    table overlap (checked under the table's row lock); a party bigger than the table's seats needs the user's say-so; «وصل»
    opens the table's order through ``services.open_order``. ``number``, ``entity``, ``starts_at`` and ``status`` are what
    ``deposits.services`` reads on any target, so a deposit is taken, forfeited and refunded unchanged.

    ``entity`` is NOT NULL, filled in ``save()`` (the table's, else the main one) as ``DeliveryZone`` and ``Brand`` do. ``table``
    is empty until one is assigned (a request from the public page has none), ``order`` is set when the guests are seated."""

    number = models.CharField(max_length=30, unique=True)
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, related_name="table_reservations")
    customer = models.ForeignKey("master_data.Customer", on_delete=models.PROTECT, null=True, blank=True, related_name="table_reservations")
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=50, blank=True)
    party_size = models.PositiveSmallIntegerField(default=2)
    starts_at = models.DateTimeField()
    duration_minutes = models.PositiveSmallIntegerField(default=90)
    table = models.ForeignKey(DiningTable, on_delete=models.PROTECT, null=True, blank=True, related_name="reservations")
    notes = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=20, choices=ReservationStatus.choices, default=ReservationStatus.BOOKED)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, null=True, blank=True, related_name="reservations")
    #: Whether the request came from the public page («/book-table/<key>/»): staff confirm it and give it a table.
    online = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="table_reservations")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["starts_at", "pk"]
        indexes = [models.Index(fields=["table", "starts_at"], name="restaurant_res_table_start"),
                   models.Index(fields=["entity", "starts_at"], name="restaurant_res_entity_start")]
        constraints = [models.CheckConstraint(condition=Q(party_size__gte=1) & Q(duration_minutes__gte=1), name="restaurant_reservation_sizes")]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if self.entity_id is None:
            self.entity_id = self.table.entity_id if self.table_id else _main_entity().pk
        super().save(*args, **kwargs)

    @property
    def ends_at(self):
        from datetime import timedelta

        return self.starts_at + timedelta(minutes=self.duration_minutes)

    @property
    def is_live(self):
        return self.status in LIVE_RESERVATION_STATUSES


class ReservationPage(models.Model):
    """R8 (HG-118): a branch's public table-booking page («/book-table/<public_key>/»): the S3 booking key's pattern, one per
    entity. ``public_key`` is random and unique; «غيّر الرابط» makes a new one, which retires the old link at once.
    ``accepting`` is off until the owner switches the page on, so no branch publishes a page by itself."""

    entity = models.OneToOneField("entities.Entity", on_delete=models.CASCADE, related_name="reservation_page")
    public_key = models.CharField(max_length=40, unique=True, default=new_qr_key)
    accepting = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.entity_id}:{'on' if self.accepting else 'off'}"


class PreOrderStatus(models.TextChoices):
    """R10 (HG-119): a pre-order's life. ``booked``, ``confirmed``, ``cancelled`` and ``no_show`` are the names
    ``deposits.services`` (S5, HG-069) reads (``take`` on booked/confirmed, ``is_late`` on no_show); ``ready`` and ``collected``
    are the bakery's own steps («جاهز», «اتسلّم»)."""

    BOOKED = "booked", "Booked"
    CONFIRMED = "confirmed", "Confirmed"
    READY = "ready", "Ready"
    COLLECTED = "collected", "Collected"
    CANCELLED = "cancelled", "Cancelled"
    NO_SHOW = "no_show", "No-show"


#: The statuses still to be made and handed over: what the production list counts.
LIVE_PREORDER_STATUSES = (PreOrderStatus.BOOKED, PreOrderStatus.CONFIRMED, PreOrderStatus.READY)


class PreOrder(models.Model):
    """Restaurants R10 (HG-119): a customer's order for a pick-up day and time, agreed ahead with a deposit («طلب مسبق»): a
    birthday cake for Friday at six.

    Not ``Order``: an order is open now (it holds a table, it is on the board and the kitchen's screen) and its statuses are not
    the ones S5 reads. Not ``orders.SalesOrder``: it is not offered to restaurants and has no deposit. The rules live in
    ``restaurant.preorders``: the customer is a named one (never the walk-in; S5 refuses the walk-in's deposit anyway), each line
    keeps the price agreed at booking, and «اتسلّم» opens a takeaway ``Order`` through ``services.open_order`` with those lines
    at those prices and links it here. ``number``, ``entity``, ``starts_at`` (the pick-up time) and ``status`` are what
    ``deposits.services`` reads on any target, so a deposit is taken, forfeited and refunded unchanged.

    ``entity`` is NOT NULL, filled in ``save()`` (the main one when none is said) as ``TableReservation`` does."""

    number = models.CharField(max_length=30, unique=True)
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, related_name="preorders")
    customer = models.ForeignKey("master_data.Customer", on_delete=models.PROTECT, related_name="restaurant_preorders")
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=50, blank=True)
    starts_at = models.DateTimeField(help_text="The pick-up time.")
    status = models.CharField(max_length=20, choices=PreOrderStatus.choices, default=PreOrderStatus.BOOKED)
    notes = models.CharField(max_length=255, blank=True, help_text="What is written on the cake, the colours, the size…")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, null=True, blank=True, related_name="preorders")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="restaurant_preorders")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["starts_at", "pk"]
        indexes = [models.Index(fields=["entity", "starts_at"], name="restaurant_pre_entity_start")]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if self.entity_id is None:
            self.entity_id = _main_entity().pk
        super().save(*args, **kwargs)

    @property
    def is_live(self):
        return self.status in LIVE_PREORDER_STATUSES

    @property
    def total(self):
        """The lines at their agreed prices, before VAT."""

        return money_round(sum((line.amount for line in self.lines.all()), Decimal("0.00")))


class PreOrderLine(models.Model):
    """R10 (HG-119): one dish of a pre-order at the price agreed at booking (a snapshot: a later menu price never changes it)."""

    preorder = models.ForeignKey(PreOrder, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey("master_data.Item", on_delete=models.PROTECT, related_name="restaurant_preorder_lines")
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["pk"]
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0) & Q(unit_price__gte=0), name="restaurant_preorder_line_figures")]

    def __str__(self):
        return f"{self.preorder_id}:{self.item_id}"

    @property
    def amount(self):
        return money_round(self.quantity * self.unit_price)


class CallerLine(models.Model):
    """R-CALLER-001 (HG-143): a branch's «مين بيتصل؟» line: the secret the shop's Android phone posts an incoming call's number to.

    One per entity (branch), NOT NULL like a delivery zone's (filled with the main entity in ``save()``). Only the SHA-256 hash of the random
    token is kept; the full address is shown once, right after it is made or changed. A switched-off line answers 404, as a wrong token does."""

    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, related_name="caller_lines")
    token_hash = models.CharField(max_length=64, unique=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["entity"], name="restaurant_one_caller_line_per_entity")]

    def __str__(self):
        return f"{self.entity_id}:{'on' if self.active else 'off'}"

    def save(self, *args, **kwargs):
        if self.entity_id is None:
            self.entity = _main_entity()
        super().save(*args, **kwargs)


class CallStatus(models.TextChoices):
    """R-CALLER-001 (HG-143): what the cashier chose for a call. ``new`` is the only state nobody has handled."""

    NEW = "new", "New"
    DELIVERY = "delivery", "Delivery"
    TAKEAWAY = "takeaway", "Takeaway"
    RESERVATION = "reservation", "Reservation"
    INQUIRY = "inquiry", "Inquiry"
    DISMISSED = "dismissed", "Dismissed"


class IncomingCall(models.Model):
    """R-CALLER-001 (HG-143): one incoming call the shop's phone reported. Nothing routes by itself: the cashier chooses (delivery, takeaway,
    reservation, inquiry, dismiss) and the first to choose keeps it. ``customer`` is resolved once at receipt through the call centre's own lookup
    (the walk-in is never a caller). ``order`` is reserved for linking the order later and nothing fills it yet."""

    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, related_name="incoming_calls")
    phone = models.CharField(max_length=50)
    received_at = models.DateTimeField(default=timezone.now)
    customer = models.ForeignKey("master_data.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="incoming_calls")
    status = models.CharField(max_length=12, choices=CallStatus.choices, default=CallStatus.NEW)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="handled_calls")
    handled_at = models.DateTimeField(null=True, blank=True)
    order = models.ForeignKey("restaurant.Order", null=True, blank=True, on_delete=models.PROTECT, related_name="incoming_calls")

    class Meta:
        ordering = ["-received_at", "-pk"]
        indexes = [models.Index(fields=["entity", "received_at"], name="restaurant_call_entity_time")]

    def __str__(self):
        return f"{self.phone} @ {self.received_at:%Y-%m-%d %H:%M}"
