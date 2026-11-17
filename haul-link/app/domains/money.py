"""Money as Decimal dollars with exactly 2 decimal places. Never use floats."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import Enum

from .errors import ValidationError

SUPPORTED_CURRENCIES = {"CAD", "USD"}
BPS_DENOMINATOR = 10_000                 # 1 basis point = 0.01%
DEFAULT_COMMISSION_BPS = 1_250           # 12.5%, configurable in app/config.py
CENT = Decimal("0.01")


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str = "CAD"

    def __post_init__(self):
        if not isinstance(self.amount, Decimal):
            raise ValidationError("Amount must be a Decimal.")
        if not self.amount.is_finite():
            raise ValidationError("Amount must be a finite number.")
        if self.amount < 0:
            raise ValidationError("Amount cannot be negative.")
        rounded = self.amount.quantize(CENT)
        if rounded != self.amount:
            raise ValidationError("Amount cannot have more than 2 decimals.")
        currency = self.currency.value if isinstance(self.currency, Enum) else self.currency
        if currency not in SUPPORTED_CURRENCIES:
            raise ValidationError(f"Unsupported currency: {currency}.")
        # Normalize: DB values like Decimal('600.0000') become Decimal('600.00').
        object.__setattr__(self, "amount", rounded)
        object.__setattr__(self, "currency", currency)

    @classmethod
    def from_decimal_string(cls, amount: str, currency: str = "CAD") -> "Money":
        """Parse '600.00' without touching floats."""
        try:
            value = Decimal(amount)
        except InvalidOperation:
            raise ValidationError("Invalid amount.")
        return cls(value, currency)

    def __add__(self, other: "Money") -> "Money":
        self._check(other)
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other: "Money") -> "Money":
        self._check(other)
        return Money(self.amount - other.amount, self.currency)

    def _check(self, other: "Money") -> None:
        if self.currency != other.currency:
            raise ValidationError("Currency mismatch.")

    def __str__(self) -> str:
        return f"{self.amount:.2f} {self.currency}"


@dataclass(frozen=True)
class Revenue:
    total: Money
    fee: Money
    payout: Money

    def __post_init__(self):
        if self.fee + self.payout != self.total:
            raise ValidationError("Fee plus payout must equal the total.")


def split_commission(total: Money, commission_bps: int = DEFAULT_COMMISSION_BPS) -> Revenue:
    """Split a total into platform fee and carrier payout.

    The fee is rounded half-up to the nearest cent and the payout is
    total - fee, so fee + payout always equals total exactly.
    """
    if not 0 <= commission_bps <= BPS_DENOMINATOR:
        raise ValidationError("Commission must be between 0 and 10000 bps.")
    raw_fee = total.amount * commission_bps / BPS_DENOMINATOR
    fee = Money(raw_fee.quantize(CENT, rounding=ROUND_HALF_UP), total.currency)
    return Revenue(total=total, fee=fee, payout=total - fee)
