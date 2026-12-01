"""Core domain entities. Pure Python: no FastAPI, SQL, or Stripe imports.

Credentials (password hashes) are intentionally NOT part of these entities.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from app.domains.enums import ClaimStatus, EquipmentType, LoadStatus, OutboxEvent, PaymentStatus
from app.domains.errors import InvalidStateTransition, NotOwner, ValidationError
from app.domains.money import Money, Revenue, split_commission, DEFAULT_COMMISSION_BPS


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class TimeWindow:
    start: datetime
    end: datetime

    def __post_init__(self):
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValidationError("Time window must include a timezone.")
        if self.end <= self.start:
            raise ValidationError("Time window must end after it starts.")


@dataclass
class Contact:
    name: str
    phone: str


@dataclass(frozen=True)
class Location:
    address: str
    city: str
    region: str
    postal_code: str
    country: str
    contact: Contact


@dataclass
class Shipper:
    id: str
    name: str
    email: str


@dataclass
class Carrier:
    id: str
    name: str
    email: str
    balance: Money = field(default_factory=lambda: Money(Decimal("0.00"), "CAD"))


@dataclass
class Load:
    id: str
    shipper_id: str
    title: str
    description: str
    weight_kg: float
    equipment_needed: EquipmentType
    pickup: Location
    delivery: Location
    pickup_window: TimeWindow
    delivery_window: TimeWindow
    price: Money
    status: LoadStatus = LoadStatus.OPEN
    claimed_by_carrier_id: Optional[str] = None
    pallet_count: Optional[int] = None
    instructions: Optional[str] = None
    created_at: datetime = field(default_factory=utcnow)

    def __post_init__(self):
        if not self.title.strip():
            raise ValidationError("Title is required.")
        if self.weight_kg <= 0:
            raise ValidationError("Weight must be positive.")
        if self.price.amount <= 0:
            raise ValidationError("Price must be greater than zero.")
        if self.delivery_window.end <= self.pickup_window.end:
            raise ValidationError("Delivery must finish after the pickup window.")

    @property
    def is_open(self) -> bool:
        return self.status == LoadStatus.OPEN

    def split(self, commission_bps: int = DEFAULT_COMMISSION_BPS) -> Revenue:
        return split_commission(self.price, commission_bps)

    def is_shipper(self, shipper_id: str) -> bool:
        return self.shipper_id == shipper_id

    def is_carrier(self, carrier_id:str) -> bool:
        return self.claimed_by_carrier_id == carrier_id

    def is_participant(self, user_id:str) -> bool:
        return (self.is_carrier(user_id) or self.is_shipper(user_id))

    def mark_claimed(self, carrier_id: str) -> None:
        """In-memory rule. The database enforces the real race guard in the
        repository: hold_if_open() / transition_load_status()."""
        if not self.is_open:
            raise InvalidStateTransition("Only open loads can be claimed.")
        self.status = LoadStatus.CLAIMED
        self.claimed_by_carrier_id = carrier_id

    def mark_picked_up(self, user_id: str) -> None:
        if self.status != LoadStatus.CLAIMED:
            raise InvalidStateTransition("Only claimed loads can be picked up.")
        if self.claimed_by_carrier_id != user_id and self.shipper_id != user_id:
            raise NotOwner()
        self.status = LoadStatus.PICKED_UP

    def reopen(self) -> None:
        """Compensation when payment authorization fails."""
        if self.status not in (LoadStatus.CLAIMED, LoadStatus.ON_HOLD):
            raise InvalidStateTransition("Only held or claimed loads can be reopened.")
        self.status = LoadStatus.OPEN
        self.claimed_by_carrier_id = None

    def mark_delivered(self, user_id: str) -> None:
        if self.status != LoadStatus.PICKED_UP:
            raise InvalidStateTransition("Only picked-up loads can be delivered.")
        if self.claimed_by_carrier_id != user_id and self.shipper_id != user_id:
            raise NotOwner()
        self.status = LoadStatus.DELIVERED

    def cancel(self, user_id: str) -> None:
        """Open loads: shipper only. Claimed loads: shipper or the claiming carrier.
        Loads on hold, picked up, or finished cannot be canceled."""
        if self.status == LoadStatus.OPEN:
            if self.shipper_id != user_id:
                raise NotOwner()
        elif self.status == LoadStatus.CLAIMED:
            if user_id not in (self.shipper_id, self.claimed_by_carrier_id):
                raise NotOwner()
        else:
            raise InvalidStateTransition("Only open or claimed loads can be canceled.")
        self.status = LoadStatus.CANCELED


@dataclass
class Claim:
    id: str
    load_id: str
    carrier_id: str
    revenue: Revenue
    status: ClaimStatus = ClaimStatus.CLAIMED
    claimed_at: datetime = field(default_factory=utcnow)
    completed_at: Optional[datetime] = None

    def is_carrier(self, carrier_id: str) -> bool:
        return self.carrier_id == carrier_id

    def complete(self) -> None:
        if self.status != ClaimStatus.CLAIMED:
            raise InvalidStateTransition("Only an active claim can be completed.")
        self.status = ClaimStatus.COMPLETED
        self.completed_at = utcnow()

    def fail_payment(self) -> None:
        if self.status != ClaimStatus.CLAIMED:
            raise InvalidStateTransition("Only an active claim can fail payment.")
        self.status = ClaimStatus.PAYMENT_FAILED

    def cancel_claim(self) -> None:
        if self.status != ClaimStatus.CLAIMED:
            raise InvalidStateTransition("Only an active claim can be canceled.")
        self.status = ClaimStatus.CANCELED


@dataclass
class Payment:
    id: str
    claim_id: str
    amount: Money
    status: PaymentStatus = PaymentStatus.PENDING
    gateway_reference: Optional[str] = None
    created_at: datetime = field(default_factory=utcnow)

    _ALLOWED = {
        PaymentStatus.PENDING: {PaymentStatus.AUTHORIZED, PaymentStatus.FAILED},
        PaymentStatus.AUTHORIZED: {PaymentStatus.CAPTURED, PaymentStatus.REFUNDED, PaymentStatus.FAILED},
        PaymentStatus.CAPTURED: set(),
        PaymentStatus.REFUNDED: set(),
        PaymentStatus.FAILED: set(),
    }

    def transition(self, new_status: PaymentStatus, reference: Optional[str] = None) -> None:
        if new_status not in self._ALLOWED[self.status]:
            raise InvalidStateTransition(f"Cannot go from {self.status.value} to {new_status.value}.")
        self.status = new_status
        if reference:
            self.gateway_reference = reference


@dataclass
class OutboxEntry:
    """A request to the payment gateway. Used by the outbox worker"""
    id: int
    event_type: OutboxEvent
    payment_id: str
    payload: dict
    attempts: int = 0
