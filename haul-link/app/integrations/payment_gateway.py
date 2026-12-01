"""Payment gateway
Only the outbox worker (app/services/outbox_worker.py) talks to a gateway.
Every call gets an idempotency key, so a retry never holds or captures money twice.
"""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from decimal import Decimal

from app.domains.errors import PaymentFailed
from app.domains.money import Money


class PaymentGateway(ABC):
    @abstractmethod
    def hold_funds(self, *, shipper_id: str, amount: Money, idempotency_key: str) -> str:
        """Hold the shipper's money without taking it yet. Returns the gateway's reference
        for this hold. Raises PaymentFailed if the payment is declined."""

    @abstractmethod
    def capture_funds(self, *, reference: str, idempotency_key: str) -> None:
        """Take the money that was held."""

    @abstractmethod
    def release_hold(self, *, reference: str, idempotency_key: str) -> None:
        """Cancel the hold and give the money back to the shipper."""


class StubPaymentGateway(PaymentGateway):
    """Fake payment gateway (should get replaced by a Stripe payment gateway)"""

    CARD_LIMIT = Decimal("50000.00")

    def __init__(self):
        self.references: dict[str, str] = {}      # idempotency key -> reference

    def hold_funds(self, *, shipper_id, amount, idempotency_key):
        if idempotency_key in self.references:
            return self.references[idempotency_key]
        if amount.amount > self.CARD_LIMIT:
            raise PaymentFailed("The shipper's card was declined.")
        reference = f"stub_{uuid.uuid4().hex[:12]}"
        self.references[idempotency_key] = reference
        return reference

    def capture_funds(self, *, reference, idempotency_key):
        pass

    def release_hold(self, *, reference, idempotency_key):
        pass
