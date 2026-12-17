"""The contracting client, 11 Dec 2026 (HG-146): the company's shareholders and what each one draws from a cashbox.

A withdrawal is an ordinary direct cash-out (``cashboxes.services.create_cashbox_operation``), so the cashbox balance,
the negative-balance and closed-period guards and the append-only reversal stay the cashbox module's own. The ledger
already books a direct cash-out that is not an expense to the owner's current account (3102, equity), so a withdrawal
never reaches the company's or a project's profit. These two tables only say whose withdrawal it was."""

from django.conf import settings
from django.db import models


class Shareholder(models.Model):
    name = models.CharField(max_length=150, unique=True)
    phone = models.CharField(max_length=50, blank=True)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_shareholders")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ShareholderWithdrawal(models.Model):
    number = models.CharField(max_length=30, unique=True)
    shareholder = models.ForeignKey(Shareholder, on_delete=models.PROTECT, related_name="withdrawals")
    withdrawal_date = models.DateField()
    cashbox = models.ForeignKey("cashboxes.Cashbox", on_delete=models.PROTECT, related_name="shareholder_withdrawals")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    note = models.CharField(max_length=255, blank=True)
    cashbox_operation = models.OneToOneField("cashboxes.CashboxOperation", on_delete=models.PROTECT, related_name="shareholder_withdrawal")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="shareholder_withdrawals")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["withdrawal_date", "id"]

    def __str__(self):
        return self.number
