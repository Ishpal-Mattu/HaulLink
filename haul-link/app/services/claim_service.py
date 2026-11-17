"""Claim lifecycle: claim (hold -> pay -> claimed), pickup, deliver, cancel.

Race-condition rules used throughout
1. The only way a load leaves OPEN is hold_if_open(): one conditional UPDATE.
   Exactly one concurrent caller gets True; everyone else gets 409.
2. Every later state change is a compare-and-set (transition_load_status) on the
   expected current status, after locking the row (get_load(for_update=True)).
   Whoever loses the CAS gets 409 and has no side effects (no double payout).
3. Slow external calls (payment gateway) happen OUTSIDE database transactions,
   so no row lock is held while waiting on the network.
4. A crash between hold and confirm leaves the load ON_HOLD; release_stale_holds()
   reopens it after a timeout.
"""
from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from app.domains.enums import ClaimStatus, LoadStatus, Role
from app.domains.errors import (
    ClaimNotFound, IdempotencyConflict, InvalidStateTransition, LoadAlreadyClaimed,
    LoadNotFound, NotOwner, PaymentFailed, Unauthenticated, ValidationError,
)
from app.domains.models import Claim, Load, utcnow
from app.domains.money import DEFAULT_COMMISSION_BPS
from app.repositories.haul_link_repo import HaulLinkRepository
from app.security.principal import Principal
from app.services.load_service import is_load_participant
from app.services.payment_service import PaymentService

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ClaimResult:
    claim: Claim
    replayed: bool          # True when an Idempotency-Key replay returned the original result


@dataclass(frozen=True)
class ClaimView:
    claim: Claim
    include_revenue: bool   # fee/payout are visible to the owning carrier only


class ClaimService:
    def __init__(self, repo: HaulLinkRepository, payments: PaymentService,
                 commission_bps: int = DEFAULT_COMMISSION_BPS,
                 hold_ttl: timedelta = timedelta(minutes=2)):
        self._repo = repo
        self._payments = payments
        self._bps = commission_bps
        self._hold_ttl = hold_ttl

    # ------------------------------------------------------------------ claim
    def claim_load(self, actor: Principal, load_id: str,
                   idempotency_key: Optional[str] = None) -> ClaimResult:
        actor.require_role(Role.CARRIER)
        if idempotency_key is not None and not 1 <= len(idempotency_key) <= 100:
            raise ValidationError("Idempotency-Key must be 1-100 characters.")
        req_hash = hashlib.sha256(f"claim:{actor.user_id}:{load_id}".encode()).hexdigest()

        if idempotency_key:
            replay = self._replay(actor, idempotency_key, req_hash)
            if replay:
                return replay

        if self._repo.get_carrier(actor.user_id) is None:
            raise Unauthenticated("Unknown account.")
        load = self._repo.get_load(load_id)
        if load is None:
            raise LoadNotFound()

        # Step 1: put the load ON HOLD. exactly one caller wins.
        with self._repo.transaction():
            won = self._repo.hold_if_open(load_id, actor.user_id)
        if not won:
            if idempotency_key:                 # a concurrent duplicate of OUR request may have won
                replay = self._replay(actor, idempotency_key, req_hash)
                if replay:
                    return replay
            raise LoadAlreadyClaimed(load_id)

        claim_id = str(uuid.uuid4())
        revenue = load.split(self._bps)

        # Step 2: hold the shipper's funds (outside any DB transaction).
        try:
            self._payments.hold_funds(shipper_id=load.shipper_id, amount=load.price, claim_id=claim_id)
        except PaymentFailed:
            self._abort_hold(load, actor.user_id, claim_id, revenue)
            raise

        # Step 3: confirm. ON_HOLD -> CLAIMED only if it is still OUR hold.
        claim = Claim(id=claim_id, load_id=load_id, carrier_id=actor.user_id, revenue=revenue)
        try:
            with self._repo.transaction():
                if not self._repo.transition_load_status(
                        load_id, LoadStatus.ON_HOLD, LoadStatus.CLAIMED, only_if_carrier=actor.user_id):
                    raise LoadAlreadyClaimed(load_id)     # e.g. the stale-hold sweeper reopened it
                self._repo.save_claim(claim)
                if idempotency_key:
                    self._repo.save_idempotency_key(
                        idempotency_key, actor.user_id, req_hash, 201, {"claim_id": claim_id})
        except Exception:
            self._payments.release_hold(claim_id=claim_id)         # compensate: give the money back
            self._best_effort_reopen(load_id, actor.user_id)
            raise
        return ClaimResult(claim, replayed=False)

    def _abort_hold(self, load: Load, carrier_id: str, claim_id: str, revenue) -> None:
        """Payment failed: load back to OPEN and keep an audit row (PAYMENT_FAILED)."""
        with self._repo.transaction():
            self._repo.transition_load_status(
                load.id, LoadStatus.ON_HOLD, LoadStatus.OPEN,
                only_if_carrier=carrier_id, clear_carrier=True)
            self._repo.save_claim(Claim(id=claim_id, load_id=load.id, carrier_id=carrier_id,
                                        revenue=revenue, status=ClaimStatus.PAYMENT_FAILED))

    def _best_effort_reopen(self, load_id: str, carrier_id: str) -> None:
        try:
            with self._repo.transaction():
                self._repo.transition_load_status(
                    load_id, LoadStatus.ON_HOLD, LoadStatus.OPEN,
                    only_if_carrier=carrier_id, clear_carrier=True)
        except Exception:
            log.exception("could not reopen load %s; the stale-hold sweeper will", load_id)

    def _replay(self, actor: Principal, key: str, req_hash: str) -> Optional[ClaimResult]:
        stored = self._repo.get_idempotency_key(key, actor.user_id)   # scoped to THIS carrier
        if stored is None:
            return None
        stored_hash, response = stored
        if stored_hash != req_hash:
            raise IdempotencyConflict()
        claim = self._repo.get_claim(response["body"]["claim_id"])
        if claim is None or claim.carrier_id != actor.user_id:
            raise ClaimNotFound()
        return ClaimResult(claim, replayed=True)

    def release_stale_holds(self) -> int:
        """Run periodically (background task / cron). Returns how many loads were reopened."""
        with self._repo.transaction():
            return self._repo.release_stale_holds(utcnow() - self._hold_ttl)

    # -------------------------------------------------------------- lifecycle
    def _locked_participant_load(self, actor: Principal, load_id: str) -> Load:
        load = self._repo.get_load(load_id, for_update=True)
        if load is None or not is_load_participant(actor, load):
            raise LoadNotFound()            # outsiders cannot tell "missing" from "not yours"
        return load

    def mark_picked_up(self, actor: Principal, load_id: str) -> Load:
        with self._repo.transaction():
            load = self._locked_participant_load(actor, load_id)
            load.mark_picked_up(actor.user_id)
            if not self._repo.transition_load_status(load_id, LoadStatus.CLAIMED, LoadStatus.PICKED_UP):
                raise InvalidStateTransition("Load state changed; please refresh.")
        return load

    def mark_delivered(self, actor: Principal, load_id: str) -> Load:
        with self._repo.transaction():
            load = self._locked_participant_load(actor, load_id)
            claim = self._repo.get_active_claim_for_load(load_id)
            if claim is None or claim.carrier_id != load.claimed_by_carrier_id:
                raise InvalidStateTransition("This load has no active claim.")
            load.mark_delivered(actor.user_id)
            if not self._repo.transition_load_status(load_id, LoadStatus.PICKED_UP, LoadStatus.DELIVERED):
                raise InvalidStateTransition("Load state changed; please refresh.")
            claim.complete()
            self._repo.update_claim(claim.id, claim)
            # Only the CAS winner reaches this line, so the payout is credited exactly once.
            self._repo.credit_carrier_balance(claim.carrier_id, claim.revenue.payout)
        return load

    def cancel(self, actor: Principal, load_id: str) -> Load:
        released_claim_id: Optional[str] = None
        with self._repo.transaction():
            if actor.role == Role.SHIPPER:
                load = self._repo.get_load(load_id, for_update=True)
                if load is None or load.shipper_id != actor.user_id:
                    raise LoadNotFound()
            else:
                load = self._locked_participant_load(actor, load_id)
            previous = load.status
            load.cancel(actor.user_id)
            if not self._repo.transition_load_status(load_id, previous, LoadStatus.CANCELED):
                raise InvalidStateTransition("Load state changed; please refresh.")
            if previous == LoadStatus.CLAIMED:
                claim = self._repo.get_active_claim_for_load(load_id)
                if claim is not None:
                    claim.cancel_claim()
                    self._repo.update_claim(claim.id, claim)
                    released_claim_id = claim.id
        if released_claim_id:
            self._payments.release_hold(claim_id=released_claim_id)   # after commit
        return load

    # ------------------------------------------------------------------ reads
    def list_claims_for_carrier(self, actor: Principal, carrier_id: str) -> list[ClaimView]:
        actor.require_role(Role.CARRIER)
        if actor.user_id != carrier_id:
            raise NotOwner()
        return [ClaimView(c, include_revenue=True)
                for c in self._repo.list_claims_by_carrier(actor.user_id)]

    def get_claim_for_load(self, actor: Principal, load_id: str) -> ClaimView:
        load = self._repo.get_load(load_id)
        if load is None or not is_load_participant(actor, load):
            raise LoadNotFound()
        claim = self._repo.get_active_claim_for_load(load_id)
        if claim is None:
            raise ClaimNotFound()
        return ClaimView(claim, include_revenue=(actor.role == Role.CARRIER))
