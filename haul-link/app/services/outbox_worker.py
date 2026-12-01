"""Outbox worker: the only process that talks to the payment gateway.

Run it with:  python -m app.services.outbox_worker (NOTE: need to add this to docker too)
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.domains.enums import LedgerEntryType, LoadStatus, OutboxEvent, PaymentStatus
from app.domains.errors import PaymentFailed
from app.domains.models import OutboxEntry
from app.domains.money import Money
from app.integrations.payment_gateway import PaymentGateway, StubPaymentGateway
from app.repositories.postgresql_haul_link_repo import unit_of_work

log = logging.getLogger("outbox_worker")

MAX_ATTEMPTS = 5
POLL_SECONDS = 1


class OutboxWorker:
    def __init__(self, session_factory: sessionmaker, gateway: PaymentGateway):
        self.session_factory = session_factory
        self.gateway = gateway

    def run_once(self) -> int:
        """Process every entry that is due. Returns how many were taken."""
        with unit_of_work(self.session_factory) as repo:
            entries = repo.take_due_outbox_entries()
        for entry in entries:
            self.process(entry)
        return len(entries)

    def process(self, entry: OutboxEntry) -> None:
        try:
            if entry.event_type == OutboxEvent.HOLD_FUNDS:
                self.hold_funds(entry)
            elif entry.event_type == OutboxEvent.CAPTURE_FUNDS:
                self.capture_funds(entry)
            elif entry.event_type == OutboxEvent.RELEASE_HOLD:
                self.release_hold(entry)
        except Exception as error:               # gateway down, ...
            log.exception("outbox entry %s failed", entry.id)
            self.retry_later(entry, repr(error))

    # ------------------------ handlers ------------------------------------ 
    def hold_funds(self, entry: OutboxEntry) -> None:
        data = entry.payload
        try:
            reference = self.gateway.hold_funds(
                shipper_id=data["shipper_id"], amount=Money(Decimal(data["amount"]), data["currency"]),
                idempotency_key=f"hold-{entry.payment_id}")
        except PaymentFailed as declined:
            log.info("hold declined for claim %s: %s", data["claim_id"], declined)
            self.hold_failed(entry)
            return

        with unit_of_work(self.session_factory) as repo:
            payment = repo.get_payment(entry.payment_id, for_update=True)
            if payment.status == PaymentStatus.PENDING:        # not already done by an earlier try
                payment.transition(PaymentStatus.AUTHORIZED, reference)
                repo.update_payment(payment.id, payment)
                repo.add_ledger_entry(payment, LedgerEntryType.AUTHORIZE, payment.amount)
                repo.transition_load_status(data["load_id"], LoadStatus.ON_HOLD, LoadStatus.CLAIMED,
                                            only_if_carrier=data["carrier_id"])
            repo.mark_outbox_done(entry.id)
        log.info("held %s %s for claim %s", data["amount"], data["currency"], data["claim_id"])

    def hold_failed(self, entry: OutboxEntry, error: Optional[str] = None) -> None:
        """The hold did not work: fail the payment and the claim, and open the load again.
        `error` is set when we give up retrying."""
        data = entry.payload
        with unit_of_work(self.session_factory) as repo:
            payment = repo.get_payment(entry.payment_id, for_update=True)
            if payment.status == PaymentStatus.PENDING:
                payment.transition(PaymentStatus.FAILED)
                repo.update_payment(payment.id, payment)
                claim = repo.get_claim(data["claim_id"], for_update=True)
                claim.fail_payment()
                repo.update_claim(claim.id, claim)
                repo.transition_load_status(data["load_id"], LoadStatus.ON_HOLD, LoadStatus.OPEN,
                                            only_if_carrier=data["carrier_id"], clear_carrier=True)
            if error is None:
                repo.mark_outbox_done(entry.id)
            else:
                repo.record_outbox_failure(entry.id, error, retry_at=None)
        log.info("load %s is open again", data["load_id"])

    def capture_funds(self, entry: OutboxEntry) -> None:
        data = entry.payload
        self.gateway.capture_funds(reference=data["gateway_reference"],
                                   idempotency_key=f"capture-{entry.payment_id}")

        currency = data["currency"]
        fee = Money(Decimal(data["fee"]), currency)
        payout = Money(Decimal(data["payout"]), currency)
        with unit_of_work(self.session_factory) as repo:
            payment = repo.get_payment(entry.payment_id, for_update=True)
            if payment.status == PaymentStatus.AUTHORIZED:
                payment.transition(PaymentStatus.CAPTURED)
                repo.update_payment(payment.id, payment)
                repo.add_ledger_entry(payment, LedgerEntryType.CAPTURE, payment.amount)
                repo.add_ledger_entry(payment, LedgerEntryType.FEE, fee)
                repo.add_ledger_entry(payment, LedgerEntryType.PAYOUT, payout)
                repo.credit_bank_balance(fee)
                repo.credit_carrier_balance(data["carrier_id"], payout)
            repo.mark_outbox_done(entry.id)
        log.info("captured claim %s: carrier +%s, HaulLink +%s", data["claim_id"], payout.amount, fee.amount)

    def release_hold(self, entry: OutboxEntry) -> None:
        data = entry.payload
        self.gateway.release_hold(reference=data["gateway_reference"],
                                  idempotency_key=f"release-{entry.payment_id}")

        with unit_of_work(self.session_factory) as repo:
            payment = repo.get_payment(entry.payment_id, for_update=True)
            if payment.status == PaymentStatus.AUTHORIZED:
                payment.transition(PaymentStatus.REFUNDED)
                repo.update_payment(payment.id, payment)
                repo.add_ledger_entry(payment, LedgerEntryType.REFUND, payment.amount)
            repo.mark_outbox_done(entry.id)
        log.info("released the hold for claim %s", data["claim_id"])

    # ------------------------ retries -------------------------------------- 
    def retry_later(self, entry: OutboxEntry, error: str) -> None:
        """Wait 2, 4, 8, 16 seconds between tries. After MAX_ATTEMPTS, give up."""
        attempts = entry.attempts + 1
        if attempts >= MAX_ATTEMPTS:
            if entry.event_type == OutboxEvent.HOLD_FUNDS:
                self.hold_failed(entry, f"gave up after {attempts} attempts: {error}")
            else:
                # TODO: money is still held on the gateway, must look at 'dead' entries.
                with unit_of_work(self.session_factory) as repo:
                    repo.record_outbox_failure(entry.id, error, retry_at=None)
            return
        retry_at = datetime.now(timezone.utc) + timedelta(seconds=2 ** attempts)
        with unit_of_work(self.session_factory) as repo:
            repo.record_outbox_failure(entry.id, error, retry_at)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s worker: %(message)s")
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    # TODO (Stripe): use StripePaymentGateway instead of the stub.
    worker = OutboxWorker(sessionmaker(bind=engine), StubPaymentGateway())
    log.info("outbox worker started")
    while True:
        try:
            taken = worker.run_once()
        except Exception:                     # e.g. the database is not ready yet
            log.exception("could not read the outbox; trying again")
            taken = 0
        if taken == 0:
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
