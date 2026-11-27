"""HaulLinkService: every use case of the app, in one place

The routes call these methods directly. Each method:
  1. checks WHO is asking (the `user` comes from the verified JWT),
  2. opens a unit of work (one database transaction) and does the work,
  3. returns plain dictionaries, ready to be sent as JSON.

Race-condition rules used below
1. A load leaves OPEN only through repo.hold_if_open(): one conditional UPDATE, so
   exactly one carrier can win. Everyone else gets 409.
2. Every later status change is a compare-and-set (repo.transition_load_status):
   "change it to X only if it is still Y". The loser gets 409 and changes nothing.
3. The payment call happens OUTSIDE any database transaction, so no row stays locked
   while we wait on the network.
4. If the server crashes while a load is ON_HOLD, it stays on hold. Reopening such loads
   (repo.release_stale_holds) comes in a later stage of the project.
"""
from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Optional

from sqlalchemy.orm import sessionmaker

from app.domains.enums import ClaimStatus, Currency, EquipmentType, LoadStatus, Role
from app.domains.errors import (ClaimNotFound, EmailAlreadyRegistered, IdempotencyConflict,
                                InvalidCredentials, InvalidStateTransition, LoadAlreadyClaimed,
                                LoadNotFound, NotOwner, PaymentFailed, Unauthenticated,
                                ValidationError)
from app.domains.models import Carrier, Claim, Contact, Load, Location, Shipper, TimeWindow
from app.domains.money import Money
from app.integrations.payment_gateway import PaymentGateway
from app.repositories.postgresql_haul_link_repo import unit_of_work
from app.security import auth
from app.security.passwords import hash_password, verify_password
from app.security.principal import AuthUser

from app.helpermethod import get_tz

log = logging.getLogger(__name__)


class HaulLinkService:
    def __init__(self, session_factory: sessionmaker, gateway: PaymentGateway, commission_bps: int):
        self.session_factory = session_factory
        self.gateway = gateway
        self.commission_bps = commission_bps

    def unit_of_work(self):
        """`with self.unit_of_work() as repo:` = one transaction (commit at the end)."""
        return unit_of_work(self.session_factory)

    # =============================================================== accounts
    def register(self, role: Role, name: str, email: str, password: str) -> dict:
        email = email.strip().lower()
        name = name.strip()
        if not name or "@" not in email:
            raise ValidationError("A name and a valid email are required.")
        password_hash = hash_password(password)                 # only the hash is stored
        user_id = str(uuid.uuid4())
        with self.unit_of_work() as repo:
            if repo.get_credentials_by_email(email) is not None:
                raise EmailAlreadyRegistered("This email is already registered.")
            if role == Role.SHIPPER:
                repo.save_shipper(Shipper(id=user_id, name=name, email=email), password_hash)
            else:
                repo.save_carrier(Carrier(id=user_id, name=name, email=email), password_hash)
        return {"id": user_id, "role": role.value}

    def login(self, email: str, password: str) -> str:
        """Check the password, then hand out a signed token (app/security/auth.py)."""
        with self.unit_of_work() as repo:
            credentials = repo.get_credentials_by_email(email.strip().lower())
        password_ok = verify_password(password, credentials.password_hash if credentials else None)
        if credentials is None or not password_ok:
            raise InvalidCredentials()      # same error for unknown email and wrong password
        return auth.issue(credentials.user_id, credentials.role)

    # ================================================================== loads
    def create_load(self, user: AuthUser, details: dict) -> dict:
        """`details` is the checked request body (NewLoadRequest.model_dump()).
        It has no shipper_id, status or fee: those are decided here, not by the client."""
        user.require_role(Role.SHIPPER)

        def location(place: dict) -> Location:
            return Location(address=place["address"], city=place["city"], region=place["region"],
                            postal_code=place["postal_code"], country=place["country"],
                            contact=Contact(name=place["contact_name"], phone=place["contact_phone"]))

        load = Load(
            id=str(uuid.uuid4()),
            shipper_id=user.user_id,                     # from the token, never from the body
            title=details["title"], description=details["description"],
            weight_kg=details["weight_kg"], equipment_needed=EquipmentType(details["equipment_type"]),
            pickup=location(details["pickup"]), delivery=location(details["delivery"]),
            pickup_window=TimeWindow(details["pickup_window_start"], details["pickup_window_end"]),
            delivery_window=TimeWindow(details["delivery_window_start"], details["delivery_window_end"]),
            price=Money(details["total_price"], Currency(details["currency"]).value),
            pallet_count=details.get("pallet_count"), instructions=details.get("instructions"),
        )
        with self.unit_of_work() as repo:
            if repo.get_shipper(user.user_id) is None:
                raise Unauthenticated("Unknown account.")
            repo.save_load(load)
        return load_dto(load, full=True)

    def list_open_loads(self, user: AuthUser, equipment_type: Optional[str] = None,
                        limit: int = 50, offset: int = 0) -> list[dict]:
        try:
            equipment = EquipmentType(equipment_type) if equipment_type else None
        except ValueError:
            raise ValidationError("Unknown equipment type.")
        with self.unit_of_work() as repo:
            loads = repo.list_open_loads(equipment, limit, offset)
        return [load_dto(load, full=False) for load in loads]

    def get_load(self, user: AuthUser, load_id: str) -> dict:
        """The shipper and the carrier on the load see everything. Anyone logged in sees
        OPEN loads in public form. For everyone else the load "does not exist" (404)."""
        with self.unit_of_work() as repo:
            load = repo.get_load(load_id)
        if load is None:
            raise LoadNotFound()
        if is_participant(user, load):
            return load_dto(load, full=True)
        if load.is_open:
            return load_dto(load, full=False)
        raise LoadNotFound()

    def list_shipper_loads(self, user: AuthUser, shipper_id: str) -> list[dict]:
        user.require_role(Role.SHIPPER)
        if user.user_id != shipper_id:
            raise NotOwner()
        with self.unit_of_work() as repo:
            loads = repo.list_loads_by_shipper(shipper_id)
        return [load_dto(load, full=True) for load in loads]

    # ================================================================= claims
    def claim_load(self, user: AuthUser, load_id: str, idempotency_key: Optional[str] = None) -> tuple[dict, bool]:
        """Returns (claim, replayed). replayed=True means "same Idempotency-Key as before:
        here is the claim you already made" (the route then answers 200 instead of 201)."""
        user.require_role(Role.CARRIER)
        carrier_id = user.user_id
        if idempotency_key is not None and not 1 <= len(idempotency_key) <= 100:
            raise ValidationError("Idempotency-Key must be 1-100 characters.")
        request_hash = hashlib.sha256(f"claim:{carrier_id}:{load_id}".encode()).hexdigest()

        if idempotency_key:
            earlier_claim = self._find_earlier_claim(carrier_id, idempotency_key, request_hash)
            if earlier_claim:
                return earlier_claim, True

        # Step 1: put the load ON HOLD. Exactly one carrier wins (rule 1).
        with self.unit_of_work() as repo:
            if repo.get_carrier(carrier_id) is None:
                raise Unauthenticated("Unknown account.")
            load = repo.get_load(load_id)
            if load is None:
                raise LoadNotFound()
            won = repo.hold_if_open(load_id, carrier_id)
        if not won:
            if idempotency_key:        # maybe our own duplicate request won a moment ago
                earlier_claim = self._find_earlier_claim(carrier_id, idempotency_key, request_hash)
                if earlier_claim:
                    return earlier_claim, True
            raise LoadAlreadyClaimed(load_id)

        claim = Claim(id=str(uuid.uuid4()), load_id=load_id, carrier_id=carrier_id,
                      revenue=load.split(self.commission_bps))

        # Step 2: hold the shipper's money, outside any transaction (rule 3).
        try:
            self.gateway.hold_funds(shipper_id=load.shipper_id, amount=load.price, reference=claim.id)
        except Exception:
            log.exception("payment gateway could not hold funds (claim %s)", claim.id)
            claim.status = ClaimStatus.PAYMENT_FAILED
            with self.unit_of_work() as repo:            # undo the hold, keep a record
                repo.transition_load_status(load_id, LoadStatus.ON_HOLD, LoadStatus.OPEN,
                                            only_if_carrier=carrier_id, clear_carrier=True)
                repo.save_claim(claim)
            raise PaymentFailed()

        # Step 3: ON_HOLD -> CLAIMED, only if it is still OUR hold (rule 2).
        try:
            with self.unit_of_work() as repo:
                if not repo.transition_load_status(load_id, LoadStatus.ON_HOLD, LoadStatus.CLAIMED,
                                                   only_if_carrier=carrier_id):
                    raise LoadAlreadyClaimed(load_id)
                repo.save_claim(claim)
                if idempotency_key:
                    repo.save_idempotency_key(idempotency_key, carrier_id, request_hash,
                                              201, {"claim_id": claim.id})
        except Exception:
            self._give_money_back(claim.id)
            self._reopen_load(load_id, carrier_id)
            raise
        return claim_dto(claim, with_money=True), False

    def get_claim(self, user: AuthUser, load_id: str) -> dict:
        with self.unit_of_work() as repo:
            load = repo.get_load(load_id)
            claim = repo.get_active_claim_for_load(load_id)
        if load is None or not is_participant(user, load):
            raise LoadNotFound()
        if claim is None:
            raise ClaimNotFound()
        return claim_dto(claim, with_money=(user.role == Role.CARRIER))

    def pick_up(self, user: AuthUser, load_id: str) -> dict:
        with self.unit_of_work() as repo:
            load = self._lock_load_for(repo, user, load_id)
            load.mark_picked_up(user.user_id)                    # domain rule check
            if not repo.transition_load_status(load_id, LoadStatus.CLAIMED, LoadStatus.PICKED_UP):
                raise InvalidStateTransition("Load state changed; please refresh.")
        return load_dto(load, full=True)

    def deliver(self, user: AuthUser, load_id: str) -> dict:
        with self.unit_of_work() as repo:
            load = self._lock_load_for(repo, user, load_id)
            claim = repo.get_active_claim_for_load(load_id)
            if claim is None or claim.carrier_id != load.claimed_by_carrier_id:
                raise InvalidStateTransition("This load has no active claim.")
            load.mark_delivered(user.user_id)
            if not repo.transition_load_status(load_id, LoadStatus.PICKED_UP, LoadStatus.DELIVERED):
                raise InvalidStateTransition("Load state changed; please refresh.")
            claim.complete()
            repo.update_claim(claim.id, claim)
            # Only the request that won the compare-and-set gets here: paid exactly once.
            repo.credit_carrier_balance(claim.carrier_id, claim.revenue.payout)
        return load_dto(load, full=True)

    def cancel(self, user: AuthUser, load_id: str) -> dict:
        canceled_claim_id = None
        with self.unit_of_work() as repo:
            load = self._lock_load_for(repo, user, load_id)
            previous_status = load.status
            load.cancel(user.user_id)                            # who may cancel, and when
            if not repo.transition_load_status(load_id, previous_status, LoadStatus.CANCELED):
                raise InvalidStateTransition("Load state changed; please refresh.")
            if previous_status == LoadStatus.CLAIMED:
                claim = repo.get_active_claim_for_load(load_id)
                if claim is not None:
                    claim.cancel_claim()
                    repo.update_claim(claim.id, claim)
                    canceled_claim_id = claim.id
        if canceled_claim_id:
            self._give_money_back(canceled_claim_id)             # after the commit
        return load_dto(load, full=True)

    def list_carrier_claims(self, user: AuthUser, carrier_id: str) -> list[dict]:
        user.require_role(Role.CARRIER)
        if user.user_id != carrier_id:
            raise NotOwner()
        with self.unit_of_work() as repo:
            claims = repo.list_claims_by_carrier(carrier_id)
        return [claim_dto(claim, with_money=True) for claim in claims]

    # ======================================================== small helpers
    def _find_earlier_claim(self, carrier_id: str, key: str, request_hash: str) -> Optional[dict]:
        """Idempotency: was this exact request already done by this carrier?"""
        with self.unit_of_work() as repo:
            stored = repo.get_idempotency_key(key, carrier_id)     # keys are per carrier
            if stored is None:
                return None
            stored_hash, response = stored
            if stored_hash != request_hash:
                raise IdempotencyConflict()       # same key, different request -> 422
            claim = repo.get_claim(response["body"]["claim_id"])
        if claim is None or claim.carrier_id != carrier_id:
            raise ClaimNotFound()
        return claim_dto(claim, with_money=True)

    def _lock_load_for(self, repo, user: AuthUser, load_id: str) -> Load:
        """Read the load with SELECT ... FOR UPDATE (locked until the commit).
        Outsiders get 404, so they cannot tell "missing" from "not yours"."""
        load = repo.get_load(load_id, for_update=True)
        if load is None or not is_participant(user, load):
            raise LoadNotFound()
        return load

    def _give_money_back(self, claim_id: str) -> None:
        try:
            self.gateway.release_hold(reference=claim_id)
        except Exception:
            log.exception("could not release the payment hold for claim %s", claim_id)

    def _reopen_load(self, load_id: str, carrier_id: str) -> None:
        try:
            with self.unit_of_work() as repo:
                repo.transition_load_status(load_id, LoadStatus.ON_HOLD, LoadStatus.OPEN,
                                            only_if_carrier=carrier_id, clear_carrier=True)
        except Exception:
            log.exception("could not reopen load %s; it stays on hold", load_id)


# ============================================================ rules and DTOs
def is_participant(user: AuthUser, load: Load) -> bool:
    """The shipper who owns the load, or the carrier who holds it."""
    if user.role == Role.SHIPPER:
        return load.shipper_id == user.user_id
    return load.claimed_by_carrier_id == user.user_id


def load_dto(load: Load, full: bool) -> dict:
    """What the API sends back for a load. full=False is the public listing:
    city level only, no street address, contacts, or owner id."""
    dto = {
        "id": load.id, "title": load.title, "description": load.description,
        "weightKg": load.weight_kg, "equipmentType": load.equipment_needed.value,
        "palletCount": load.pallet_count, "status": load.status.value,
        "totalPrice": f"{load.price.amount:.2f}", "currency": load.price.currency,
        "pickupWindow": {"start": load.pickup_window.start.strftime("%Y-%m-%d, %I:%M %p"),
                         "end": load.pickup_window.end.strftime("%Y-%m-%d, %I:%M %p"),
                         "tz": get_tz(load.pickup_window.start)},
        "deliveryWindow": {"start": load.delivery_window.start.strftime("%Y-%m-%d, %I:%M %p"),
                           "end": load.delivery_window.end.strftime("%Y-%m-%d, %I:%M %p"),
                           "tz": get_tz(load.delivery_window.start)},
        "createdAt": load.created_at.isoformat(),
    }
    if not full:
        dto["pickup"] = {"city": load.pickup.city, "region": load.pickup.region,
                         "country": load.pickup.country}
        dto["delivery"] = {"city": load.delivery.city, "region": load.delivery.region,
                           "country": load.delivery.country}
        return dto


    def place(stop: Location) -> dict:
        return {"address": stop.address, "city": stop.city, "region": stop.region,
                "postalCode": stop.postal_code, "country": stop.country,
                "contactName": stop.contact.name, "contactPhone": stop.contact.phone}

    dto.update({"shipperId": load.shipper_id, "claimedByCarrierId": load.claimed_by_carrier_id,
                "instructions": load.instructions,
                "pickup": place(load.pickup), "delivery": place(load.delivery)})
    return dto

def claim_dto(claim: Claim, with_money: bool) -> dict:
    """What the API sends back for a claim. The money is shown to the carrier only."""
    dto = {"id": claim.id, "loadId": claim.load_id, "status": claim.status.value,
           "claimedAt": claim.claimed_at.isoformat(),
           "completedAt": claim.completed_at.isoformat() if claim.completed_at else None}
    if with_money:
        dto.update({"carrierId": claim.carrier_id,
                    "totalPrice": f"{claim.revenue.total.amount:.2f}",
                    "fee": f"{claim.revenue.fee.amount:.2f}",
                    "payout": f"{claim.revenue.payout.amount:.2f}",
                    "currency": claim.revenue.total.currency})
    return dto
