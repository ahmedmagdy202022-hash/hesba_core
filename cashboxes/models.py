from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class CashboxKind(models.TextChoices):
    CASH = "cash", "Cash"
    BANK = "bank", "Bank account"
    #: T4 (HG-056): cheques received and not yet in the bank, and cheques issued and not yet paid. Kept out of every
    #: cashbox picker and of cash on hand; the cheques screen moves them.
    CHEQUES_IN = "cheques_in", "Cheques in hand"
    CHEQUES_OUT = "cheques_out", "Cheques issued"
    #: T14 (HG-061): cash a shipping company collected on delivery and has not handed over yet (a receivable from it).
    COURIER = "courier", "Courier collections"
    #: S6 (HG-071): unspent gift cards, one box per entity. Its balance runs negative by design: minus the sum of the
    #: live cards' balances, the liability to their holders (2110). Only the gift-card screens move it.
    GIFT_CARD = "gift_card", "Gift cards (unspent)"


CHEQUE_KINDS = (CashboxKind.CHEQUES_IN, CashboxKind.CHEQUES_OUT)
#: Boxes only their own screens move (cheques, couriers): kept out of every cashbox picker and of cash on hand.
HELD_KINDS = CHEQUE_KINDS + (CashboxKind.COURIER, CashboxKind.GIFT_CARD)
#: S6 (HG-071): boxes whose negative balance is the point (a liability), so the negative-balance guards skip them.
LIABILITY_KINDS = (CashboxKind.GIFT_CARD,)


class Cashbox(models.Model):
    """Money holder.

    Cashbox balances must be calculated from opening balance plus real cashbox
    movements only. Invoices affect cashboxes only by actual paid amounts.

    T3 (HG-055): a bank account is a cashbox of kind ``bank``. It moves money
    exactly like a cashbox; the journal puts it in the banks account, and its
    statement can be matched against its movements.
    """

    cashbox_code = models.CharField(max_length=80, unique=True)
    name_ar = models.CharField(max_length=255)
    name_en = models.CharField(max_length=255, blank=True)
    opening_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    currency = models.CharField(max_length=10, default="EGP")
    is_default = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    kind = models.CharField(max_length=12, choices=CashboxKind.choices, default=CashboxKind.CASH, db_index=True)
    bank_name = models.CharField(max_length=120, blank=True)
    account_number = models.CharField(max_length=60, blank=True)
    iban = models.CharField(max_length=34, blank=True)
    import_batch_id = models.CharField(max_length=120, blank=True)
    # ENT-001 (HG-031): the entity whose money this cashbox holds.
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, null=True, blank=True, related_name="cashboxes")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["cashbox_code"]
        verbose_name = "Cashbox"
        verbose_name_plural = "Cashboxes"

    def __str__(self):
        return self.name_ar or self.cashbox_code  # AN2 (F33)

    def save(self, *args, **kwargs):
        # ENT-001: a record made without an entity belongs to the main one, so
        # every caller written before entities existed keeps working unchanged.
        if self.entity_id is None:
            from entities.services import main_entity

            self.entity = main_entity()
        super().save(*args, **kwargs)


class CashboxMovementType(models.TextChoices):
    PURCHASE_PAYMENT = "purchase_payment", "Purchase payment"
    SALES_RECEIPT = "sales_receipt", "Sales receipt"
    SUPPLIER_PAYMENT = "supplier_payment", "Supplier payment"
    CUSTOMER_PAYMENT = "customer_payment", "Customer payment"
    PURCHASE_RETURN = "purchase_return", "Purchase return refund"
    SALES_RETURN = "sales_return", "Sales return refund"
    DIRECT_IN = "direct_in", "Direct in"
    DIRECT_OUT = "direct_out", "Direct out"
    TRANSFER_IN = "transfer_in", "Transfer in"
    TRANSFER_OUT = "transfer_out", "Transfer out"
    ADJUSTMENT = "adjustment", "Adjustment"
    BANK_FEE = "bank_fee", "Bank fee"
    CHEQUE_BOUNCED = "cheque_bounced", "Cheque bounced"
    PAYROLL = "payroll", "Payroll payment"


class CashboxDirection(models.TextChoices):
    IN = "in", "In"
    OUT = "out", "Out"


class FinancialAdjustmentStatus(models.TextChoices):
    POSTED = "posted", "Posted"
    CANCELLED = "cancelled", "Cancelled"


class OpeningBalanceTarget(models.TextChoices):
    CUSTOMER = "customer", "Customer"
    SUPPLIER = "supplier", "Supplier"
    CASHBOX = "cashbox", "Cashbox"


class OpeningBalanceAdjustment(models.Model):
    """Auditable correction to an opening balance after operational use.

    The original master-data value is never rewritten after use. The signed
    amount is represented by append-only ledger/cashbox rows and cancellation
    appends the exact inverse rows.
    """

    adjustment_number = models.CharField(max_length=100, unique=True)
    target_type = models.CharField(max_length=20, choices=OpeningBalanceTarget.choices)
    customer = models.ForeignKey(
        "master_data.Customer",
        on_delete=models.PROTECT,
        related_name="opening_balance_adjustments",
        null=True,
        blank=True,
    )
    supplier = models.ForeignKey(
        "master_data.Supplier",
        on_delete=models.PROTECT,
        related_name="opening_balance_adjustments",
        null=True,
        blank=True,
    )
    cashbox = models.ForeignKey(
        Cashbox,
        on_delete=models.PROTECT,
        related_name="opening_balance_adjustments",
        null=True,
        blank=True,
    )
    adjustment_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    reason = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=FinancialAdjustmentStatus.choices,
        default=FinancialAdjustmentStatus.POSTED,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_opening_balance_adjustments",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cancelled_opening_balance_adjustments",
        null=True,
        blank=True,
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True)
    reversal_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-adjustment_date", "-id"]
        indexes = [
            models.Index(fields=["target_type", "status"]),
            models.Index(fields=["adjustment_date"]),
            models.Index(fields=["customer"]),
            models.Index(fields=["supplier"]),
            models.Index(fields=["cashbox"]),
        ]

    @property
    def target(self):
        return {
            OpeningBalanceTarget.CUSTOMER: self.customer,
            OpeningBalanceTarget.SUPPLIER: self.supplier,
            OpeningBalanceTarget.CASHBOX: self.cashbox,
        }.get(self.target_type)

    def clean(self):
        selected = {
            OpeningBalanceTarget.CUSTOMER: self.customer_id,
            OpeningBalanceTarget.SUPPLIER: self.supplier_id,
            OpeningBalanceTarget.CASHBOX: self.cashbox_id,
        }
        if self.target_type not in selected or selected[self.target_type] is None:
            raise ValidationError("The selected opening-balance target is required.")
        if sum(value is not None for value in selected.values()) != 1:
            raise ValidationError("An opening-balance adjustment must reference exactly one target.")
        if self.amount is not None and self.amount == 0:
            raise ValidationError({"amount": "Adjustment amount cannot be zero."})
        if not (self.reason or "").strip():
            raise ValidationError({"reason": "Adjustment reason is required."})

    def __str__(self):
        return self.adjustment_number


class CashboxOperationType(models.TextChoices):
    DIRECT_IN = "direct_in", "Direct cash in"
    DIRECT_OUT = "direct_out", "Direct cash out"
    TRANSFER = "transfer", "Cashbox transfer"
    BANK_FEE = "bank_fee", "Bank fee"
    PAYROLL = "payroll", "Payroll payment"  # T12 (HG-060): paid against a payroll run's debt, from the payroll screen


class CashboxOperationStatus(models.TextChoices):
    POSTED = "posted", "Posted"
    CANCELLED = "cancelled", "Cancelled"


class CashboxOperation(models.Model):
    """Auditable header for direct cash movements and atomic transfers."""

    reference_number = models.CharField(max_length=100, unique=True)
    operation_date = models.DateField()
    operation_type = models.CharField(max_length=20, choices=CashboxOperationType.choices)
    source_cashbox = models.ForeignKey(
        Cashbox,
        on_delete=models.PROTECT,
        related_name="cash_operations_out",
        null=True,
        blank=True,
    )
    destination_cashbox = models.ForeignKey(
        Cashbox,
        on_delete=models.PROTECT,
        related_name="cash_operations_in",
        null=True,
        blank=True,
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    reason = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=CashboxOperationStatus.choices,
        default=CashboxOperationStatus.POSTED,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_cashbox_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cancelled_cashbox_operations",
        null=True,
        blank=True,
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True)
    reversal_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-operation_date", "-id"]
        indexes = [
            models.Index(fields=["operation_type", "status"]),
            models.Index(fields=["operation_date"]),
            models.Index(fields=["source_cashbox"]),
            models.Index(fields=["destination_cashbox"]),
        ]

    def clean(self):
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({"amount": "Amount must be greater than zero."})
        if not (self.reason or "").strip():
            raise ValidationError({"reason": "Reason is required."})
        if self.operation_type == CashboxOperationType.DIRECT_IN:
            if not self.destination_cashbox_id or self.source_cashbox_id:
                raise ValidationError("Direct cash in requires only a destination cashbox.")
        elif self.operation_type == CashboxOperationType.DIRECT_OUT:
            if not self.source_cashbox_id or self.destination_cashbox_id:
                raise ValidationError("Direct cash out requires only a source cashbox.")
        elif self.operation_type == CashboxOperationType.BANK_FEE:
            if not self.source_cashbox_id or self.destination_cashbox_id:
                raise ValidationError("A bank fee requires only the bank account it was taken from.")
            if self.source_cashbox.kind != CashboxKind.BANK:
                raise ValidationError("Bank fees are taken from a bank account only.")
        elif self.operation_type == CashboxOperationType.TRANSFER:
            if not self.source_cashbox_id or not self.destination_cashbox_id:
                raise ValidationError("A transfer requires source and destination cashboxes.")
            if self.source_cashbox_id == self.destination_cashbox_id:
                raise ValidationError("Transfer cashboxes must be different.")

    def __str__(self):
        return self.reference_number


class CashboxMovement(models.Model):
    """Actual cash movement.

    Cashbox reports must read from this table. Invoice totals must never move
    cashboxes directly; only paid amounts or direct cash movements appear here.
    """

    cashbox = models.ForeignKey(
        Cashbox,
        on_delete=models.PROTECT,
        related_name="movements",
    )
    movement_date = models.DateField()
    movement_type = models.CharField(max_length=40, choices=CashboxMovementType.choices)
    direction = models.CharField(max_length=10, choices=CashboxDirection.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    purchase_invoice = models.ForeignKey(
        "purchases.PurchaseInvoice",
        on_delete=models.PROTECT,
        related_name="cashbox_movements",
        null=True,
        blank=True,
    )
    sales_invoice = models.ForeignKey(
        "sales.SalesInvoice",
        on_delete=models.PROTECT,
        related_name="cashbox_movements",
        null=True,
        blank=True,
    )
    supplier_payment = models.ForeignKey(
        "purchases.SupplierPayment",
        on_delete=models.PROTECT,
        related_name="cashbox_movements",
        null=True,
        blank=True,
    )
    customer_payment = models.ForeignKey(
        "sales.CustomerPayment",
        on_delete=models.PROTECT,
        related_name="cashbox_movements",
        null=True,
        blank=True,
    )
    purchase_return = models.ForeignKey(
        "purchases.PurchaseReturn",
        on_delete=models.PROTECT,
        related_name="cashbox_movements",
        null=True,
        blank=True,
    )
    sales_return = models.ForeignKey(
        "sales.SalesReturn",
        on_delete=models.PROTECT,
        related_name="cashbox_movements",
        null=True,
        blank=True,
    )
    opening_balance_adjustment = models.ForeignKey(
        OpeningBalanceAdjustment,
        on_delete=models.PROTECT,
        related_name="cashbox_movements",
        null=True,
        blank=True,
    )
    cashbox_operation = models.ForeignKey(
        CashboxOperation,
        on_delete=models.PROTECT,
        related_name="movements",
        null=True,
        blank=True,
    )
    reversal_of = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        related_name="reversal_movements",
        null=True,
        blank=True,
    )
    description = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_cashbox_movements",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-movement_date", "-id"]
        indexes = [
            models.Index(fields=["cashbox", "movement_date"]),
            models.Index(fields=["movement_type"]),
            models.Index(fields=["purchase_invoice"]),
            models.Index(fields=["sales_invoice"]),
            models.Index(fields=["supplier_payment"]),
            models.Index(fields=["customer_payment"]),
            models.Index(fields=["purchase_return"]),
            models.Index(fields=["sales_return"]),
            models.Index(fields=["opening_balance_adjustment"]),
            models.Index(fields=["cashbox_operation"]),
            models.Index(fields=["reversal_of"]),
        ]
        verbose_name = "Cashbox Movement"
        verbose_name_plural = "Cashbox Movements"

    def clean(self):
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({"amount": "Movement amount must be greater than zero."})

    def __str__(self):
        return f"{self.cashbox} / {self.movement_date} / {self.direction} / {self.amount}"


class CashboxUser(models.Model):
    """HG-154: this user works with this cashbox. A user linked to one or more cashboxes sees, picks and pays from those cashboxes
    only (``cashboxes.access``); a user linked to none is not limited. The owner is never limited. The link is chosen on the
    cashbox's own form (owner or manager)."""

    cashbox = models.ForeignKey(Cashbox, on_delete=models.CASCADE, related_name="user_links")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cashbox_links")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["cashbox", "user"], name="uniq_cashbox_user")]
        ordering = ["cashbox_id", "user_id"]

    def __str__(self):
        return f"{self.user} → {self.cashbox}"
