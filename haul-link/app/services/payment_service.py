"""Thin wrapper over the gateway. Phase 3 adds Payment rows, the escrow ledger and the outbox."""
from __future__ import annotations

import logging

from app.domains.errors import PaymentFailed
from app.domains.money import Money
from app.integrations.payment_gateway import PaymentGateway

log = logging.getLogger(__name__)


class PaymentService:
    def __init__(self, gateway: PaymentGateway):
        self._gateway = gateway

    def hold_funds(self, *, shipper_id: str, amount: Money, claim_id: str) -> str:
        try:
            return self._gateway.hold_funds(shipper_id=shipper_id, amount=amount, reference=claim_id)
        except PaymentFailed:
            raise
        except Exception:                       # gateway outage etc. -> same user-facing outcome
            log.exception("payment gateway error while holding funds (claim %s)", claim_id)
            raise PaymentFailed()

    def release_hold(self, *, claim_id: str) -> None:
        """Best effort. A failure here must never undo a committed state change; it needs
        reconciliation (Phase 3: do this through the outbox worker with retries)."""
        try:
            self._gateway.release_hold(reference=claim_id)
        except Exception:
            log.exception("could not release hold for claim %s; needs reconciliation", claim_id)
