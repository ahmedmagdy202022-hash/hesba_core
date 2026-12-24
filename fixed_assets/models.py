"""ASSET-001: the shop's fixed assets and their straight-line depreciation.

An asset is bought once (optionally paid from a cashbox through the existing
direct cash-out operation) and then loses (cost - salvage) / useful months
of value every month from the month it is put in service, until it is fully
depreciated or disposed of. Depreciation is *computed* from these fields, not
posted: Hesba has no general ledger, and the profit report shows it as its
own line under net profit (HG-023). The figures that drive it cannot be edited
after creation; a wrong asset is cancelled and entered again.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class AssetCategory(models.TextChoices):
    VEHICLES = "vehicles", "Vehicles"
    EQUIPMENT = "equipment", "Equipment & machines"
    COMPUTERS = "computers", "Computers & devices"
    FURNITURE = "furniture", "Furniture & fit-out"
    BUILDINGS = "buildings", "Buildings"
    OTHER = "other", "Other"


class AssetStatus(models.TextChoices):
    ACTIVE = "active", "In use"
    DISPOSED = "disposed", "Disposed"
    CANCELLED = "cancelled", "Cancelled"


class FixedAsset(models.Model):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=255)
    # FB-TYPES (HG-050): one of AssetCategory's codes, or a type of the business's own, kept as its name.
    category = models.CharField(max_length=60, default=AssetCategory.EQUIPMENT)
    in_service_on = models.DateField()
    cost = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    salvage_value = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])
    useful_months = models.PositiveSmallIntegerField()
    payment_operation = models.ForeignKey("cashboxes.CashboxOperation", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    status = models.CharField(max_length=20, choices=AssetStatus.choices, default=AssetStatus.ACTIVE)
    disposed_on = models.DateField(null=True, blank=True)
    disposal_proceeds = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    disposal_operation = models.ForeignKey("cashboxes.CashboxOperation", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    notes = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    # HG-159: an asset bought on a purchase invoice. All empty on an asset registered by hand, as before. The entity is the
    # invoice's (empty: the main entity); one asset per unit of the line, and never two for the same unit.
    entity = models.ForeignKey("entities.Entity", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    purchase_line = models.ForeignKey("purchases.PurchaseLine", on_delete=models.PROTECT, null=True, blank=True, related_name="fixed_assets")
    purchase_unit = models.PositiveSmallIntegerField(null=True, blank=True)
    tag = models.CharField(max_length=60, blank=True)  # its serial or plate number
    # The posted purchase return that took this unit back to the supplier.
    return_line = models.ForeignKey("purchases.PurchaseReturnLine", on_delete=models.PROTECT, null=True, blank=True, related_name="fixed_assets")

    class Meta:
        ordering = ["code"]
        constraints = [models.UniqueConstraint(fields=["purchase_line", "purchase_unit"], name="unique_asset_per_purchase_unit")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class PurchaseAssetLine(models.Model):
    """HG-159: the asset details of a purchase line bought as a fixed asset, and who approved them.

    It holds no money and moves nothing: posting the invoice makes the assets. ``approved_seal`` is the fingerprint of the
    line and the details as they were approved (``purchase_posting.seal``); posting works it out again, so any change to the
    cost, quantity, dates, life or project after the approval needs a new one, whichever way the change was made.
    """

    line = models.OneToOneField("purchases.PurchaseLine", on_delete=models.CASCADE, related_name="asset_details")
    name = models.CharField(max_length=255)
    category = models.CharField(max_length=60, default=AssetCategory.EQUIPMENT)
    # Empty until the accountant completes them (when the accountant is the one who approves).
    in_service_on = models.DateField(null=True, blank=True)
    useful_months = models.PositiveSmallIntegerField(null=True, blank=True)
    salvage_value = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])  # of one unit
    tags = models.JSONField(default=list, blank=True)
    project = models.ForeignKey("projects.Project", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    project_share = models.DecimalField(max_digits=5, decimal_places=2, default=100)
    project_from = models.DateField(null=True, blank=True)
    project_to = models.DateField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_mode = models.CharField(max_length=20, blank=True)
    approved_seal = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["line_id"]


class ShareBasis(models.TextChoices):
    DAYS = "days", "Days of use"
    MONTHS = "months", "Full months"


class AssetUse(models.Model):
    """HG-159: a project uses an asset from a day to a day, for a share of its time. The project then carries that part of the
    asset's depreciation: moved from the depreciation account, never added to it. ``basis`` is kept on the row, so changing the
    company's setting later moves nothing already recorded."""

    asset = models.ForeignKey(FixedAsset, on_delete=models.PROTECT, related_name="uses")
    project = models.ForeignKey("projects.Project", on_delete=models.PROTECT, related_name="asset_uses")
    share = models.DecimalField(max_digits=5, decimal_places=2, default=100, validators=[MinValueValidator(Decimal("0.01"))])
    start = models.DateField()
    end = models.DateField(null=True, blank=True)
    basis = models.CharField(max_length=10, choices=ShareBasis.choices, default=ShareBasis.DAYS)
    cancelled = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["asset_id", "start", "pk"]
