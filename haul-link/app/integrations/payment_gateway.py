"""Payment gateway port + a stub adapter (real Stripe / mock-escrow comes in Phase 3)."""
from __future__ import annotations

import threading
import time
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
    """Always succeeds unless told otherwise. Thread-safe call log for tests."""

    def __init__(self, fail_next: int = 0, delay_seconds: float = 0.0):
        self._lock = threading.Lock()
        self.fail_next = fail_next
        self.delay_seconds = delay_seconds
        self.holds: dict[str, Money] = {}
        self.released: list[str] = []

    def hold_funds(self, *, shipper_id, amount, reference):
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        with self._lock:
            if reference in self.holds:                 # idempotent on reference
                return f"stub_{reference}"
            if self.fail_next > 0:
                self.fail_next -= 1
                raise PaymentFailed()
            self.holds[reference] = amount
        return f"stub_{reference}"

    def release_hold(self, *, reference):
        with self._lock:
            self.holds.pop(reference, None)
            self.released.append(reference)
