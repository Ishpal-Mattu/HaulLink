"""Payment gateway port + a stub adapter (real Stripe / mock-escrow comes in Phase 3)."""
from __future__ import annotations

from abc import ABC, abstractmethod

from app.domains.errors import PaymentFailed
from app.domains.money import Money


class PaymentGateway(ABC):
    @abstractmethod
    def hold_funds(self, *, shipper_id: str, amount: Money, reference: str) -> str:
        """Place a hold on the shipper's funds. `reference` is an idempotency
        key (we pass the claim id). Returns a gateway reference or raises PaymentFailed."""

    @abstractmethod
    def release_hold(self, *, reference: str) -> None:
        """Release a previous hold. Must be safe to call twice."""


class StubPaymentGateway(PaymentGateway):
    """Fake gateway: always succeeds unless told to fail (fail_next). Keeps a list of
    holds in memory so you can see what happened."""

    def __init__(self, fail_next: int = 0):
        self.fail_next = fail_next
        self.holds: dict[str, Money] = {}
        self.released: list[str] = []

    def hold_funds(self, *, shipper_id, amount, reference):
        if reference in self.holds:                 # same reference twice = same hold
            return f"stub_{reference}"
        if self.fail_next > 0:
            self.fail_next -= 1
            raise PaymentFailed()
        self.holds[reference] = amount
        return f"stub_{reference}"

    def release_hold(self, *, reference):
        self.holds.pop(reference, None)
        self.released.append(reference)
