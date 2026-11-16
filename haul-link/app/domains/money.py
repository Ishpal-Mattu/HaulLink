"""Money as integer minor units (cents). Never use floats for money."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .errors import ValidationError

SUPPORTED_CURRENCIES = {"CAD", "USD"}
BPS_DENOMINATOR = 10_000                 # 1 basis point = 0.01%
DEFAULT_COMMISSION_BPS = 1_250           # 12.5%, configurable in app/config.py


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str = "CAD"

    def __post_init__(self):
        if not isinstance(self.amount, Decimal) or isinstance(self.amount, bool):
            raise ValidationError("Amount must be a decimal.")
        if self.amount < 0:
            raise ValidationError("Amount cannot be negative.")
        if self.currency not in SUPPORTED_CURRENCIES:
            raise ValidationError(f"Unsupported currency: {self.currency}.")

    @classmethod
    def from_decimal_string(cls, amount: str, currency: str = "CAD") -> "Money":
        """Parse '600.00' without touching floats."""
        try:
            value = Decimal(amount)
        except InvalidOperation:
            raise ValidationError("Invalid amount.")
        if value != value.quantize(Decimal("0.01")):
            raise ValidationError("Amount cannot have more than 2 decimals.")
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
        return f"{self.amount // 100}.{self.amount % 100:02d} {self.currency}"


@dataclass(frozen=True)
class Revenue:
    total: Money
    fee: Money
    payout: Money


def split_commission(total: Money, commission_bps: int = DEFAULT_COMMISSION_BPS) -> Revenue:
    """Split a total into platform fee and carrier payout.

    The fee is rounded half-up to the nearest cent, and the payout is
    total - fee, so fee + payout always equals total exactly.
    """
    if not 0 <= commission_bps <= BPS_DENOMINATOR:
        raise ValidationError("Commission must be between 0 and 10000 bps.")
    fee_cents = (total.amount * commission_bps + BPS_DENOMINATOR // 2) // BPS_DENOMINATOR
    fee = Money(fee_cents, total.currency)
    return Revenue(total=total, fee=fee, payout=total - fee)
