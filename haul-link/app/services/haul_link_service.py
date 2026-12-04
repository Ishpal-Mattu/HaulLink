from __future__ import annotations

import hashlib
import json
from math import e
import uuid
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import sessionmaker

from app.domains.enums import ClaimStatus, Currency, EquipmentType, LoadStatus, OutboxEntryType, Role
from app.domains.errors import (ClaimNotFound, EmailAlreadyRegistered, IdempotencyConflict,
                                InvalidCredentials, InvalidStateTransition, LoadAlreadyClaimed,
                                LoadNotFound, NotOwner, OnboardingRequired, Unauthenticated,
                                ValidationError)
from app.domains.models import Carrier, Claim, Contact, Load, Location, OutboxPayload, Payment, Shipper, TimeWindow
from app.domains.money import Money
from app.integrations.payment_gateway import PaymentGateway
from app.repositories.postgresql_haul_link_repo import unit_of_work
from app.security import auth
from app.security.passwords import hash_password, verify_password
from app.security.principal import AuthUser

from app.helpermethod import get_tz


class HaulLinkService:
    def __init__(self, session_factory: sessionmaker, commission_bps: int, payment_gateway: PaymentGateway):
        self.session_factory = session_factory
        self.commission_bps = commission_bps
        self.payment_gateway = payment_gateway

    def unit_of_work(self):
        """`with self.unit_of_work() as repo:` = one transaction (commit at the end)."""
        return unit_of_work(self.session_factory)

    # ========================== accounts ===================================== 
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
            # Stripe is called before saving: if Stripe fails, no HaulLink account is made either.
            if role == Role.SHIPPER:
                customer_id, payment_method_id = self.payment_gateway.create_shipper_customer(name=name, email=email)
                repo.save_shipper(Shipper(id=user_id, name=name, email=email, stripe_customer_id=customer_id,
                                          stripe_payment_method_id=payment_method_id), password_hash)
            else:
                account_id = self.payment_gateway.create_carrier_account(name=name, email=email)
                repo.save_carrier(Carrier(id=user_id, name=name, email=email, stripe_account_id=account_id,
                                          stripe_onboarded=self.payment_gateway.is_onboarded(account_id)),
                                  password_hash)
        return {"id": user_id, "role": role.value}

    def login(self, email: str, password: str) -> str:
        """Check the password, then hand out a signed token (app/security/auth.py)."""
        with self.unit_of_work() as repo:
            credentials = repo.get_credentials_by_email(email.strip().lower())
        password_ok = verify_password(password, credentials.password_hash if credentials else None)
        if credentials is None or not password_ok:
            raise InvalidCredentials()      # same error for unknown email and wrong password
        return auth.issue(credentials.user_id, credentials.role)

    # ============================= loads ===================================== 
    def create_load(self, user: AuthUser, details: dict, idempotency_key: str) -> tuple[dict, bool]:
        """`details` is the checked request body.
        shipper_id, status and fee is decided here. Returns (load, replayed)."""
        user.require_role(Role.SHIPPER)

        def location(place: dict) -> Location:
            return Location(address=place["address"], city=place["city"], region=place["region"],
                            postal_code=place["postal_code"], country=place["country"],
                            contact=Contact(name=place["contact_name"], phone=place["contact_phone"]))

        load = Load(
            id=str(uuid.uuid4()),
            shipper_id=user.user_id,
            title=details["title"], description=details["description"],
            weight_kg=details["weight_kg"], equipment_needed=EquipmentType(details["equipment_type"]),
            pickup=location(details["pickup"]), delivery=location(details["delivery"]),
            pickup_window=TimeWindow(details["pickup_window_start"], details["pickup_window_end"]),
            delivery_window=TimeWindow(details["delivery_window_start"], details["delivery_window_end"]),
            price=Money(details["total_price"], Currency(details["currency"]).value),
            pallet_count=details.get("pallet_count"), instructions=details.get("instructions"),
        )
        def save(repo) -> dict:
            if repo.get_shipper(user.user_id) is None:
                raise Unauthenticated("Unknown account.")
            repo.save_load(load)
            return load_dto(load, full=True)

        request_text = json.dumps(details, sort_keys=True, default=str)
        return self._do_once(user, idempotency_key, f"create_load:{request_text}", 201, save)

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
            carrier = repo.get_carrier(load.claimed_by_carrier_id) if load and load.claimed_by_carrier_id else None
        if load is None:
            raise LoadNotFound()
        if load.is_participant(user.user_id):
            dto = load_dto(load, full=True)
            dto["claimedByCarrierName"] = carrier.name if carrier else None
            return dto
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

    # ============================= claims ==================================== 
    def claim_load(self, user: AuthUser, load_id: str, idempotency_key: str) -> tuple[dict, bool]:
        """Returns (claim, replayed)."""
        user.require_role(Role.CARRIER)
        carrier_id = user.user_id

        # hold the load, save the claim and its payment, and ask the
        # worker to hold the shipper's funds. The load stays ON_HOLD until the worker
        # hears back from the gateway (then CLAIMED, or OPEN again if the hold fails).
        def claim(repo) -> dict:
            carrier = repo.get_carrier(carrier_id)
            if carrier is None:
                raise Unauthenticated("Unknown account.")
            if not carrier.stripe_onboarded:
                raise OnboardingRequired()          # nowhere to send the payout yet
            load = repo.get_load(load_id, True)
            if load is None:
                raise LoadNotFound()
            if not repo.hold_if_open(load_id, carrier_id):
                raise LoadAlreadyClaimed(load_id)
            claim = Claim(id=str(uuid.uuid4()), load_id=load_id, carrier_id=carrier_id,
                          revenue=load.split(self.commission_bps))
            payment = Payment(id=str(uuid.uuid4()), claim_id=claim.id, amount=load.price)
            repo.save_claim(claim)
            repo.save_payment(payment)
            repo.add_outbox_entry(OutboxEntryType.HOLD_FUNDS, payment.id,
                                  OutboxPayload.for_claim(load, claim, payment))
            return claim_dto(claim, with_money=True)

        return self._do_once(user, idempotency_key, f"claim:{load_id}", 201, claim)

    def get_claim(self, user: AuthUser, load_id: str) -> dict:
        with self.unit_of_work() as repo:
            load = repo.get_load(load_id)
            claim = repo.get_active_claim_for_load(load_id)
        if load is None or not load.is_participant(user.user_id):
            raise LoadNotFound()
        if claim is None:
            raise ClaimNotFound()
        return claim_dto(claim, with_money=(user.role == Role.CARRIER))

    def pick_up(self, user: AuthUser, load_id: str, idempotency_key: str) -> tuple[dict, bool]:
        def pick_up(repo) -> dict:
            load = self._get_load_for(repo, user, load_id)
            load.mark_picked_up(user.user_id)                    # domain rule check
            if not repo.transition_load_status(load_id, LoadStatus.CLAIMED, LoadStatus.PICKED_UP):
                raise InvalidStateTransition("Load state changed; please refresh.")
            return load_dto(load, full=True)

        return self._do_once(user, idempotency_key, f"pick_up:{load_id}", 200, pick_up)

    def deliver(self, user: AuthUser, load_id: str, idempotency_key: str) -> tuple[dict, bool]:
        def deliver(repo) -> dict:
            load = self._get_load_for(repo, user, load_id)
            claim = repo.get_active_claim_for_load(load_id)
            if claim is None or claim.carrier_id != load.claimed_by_carrier_id:
                raise InvalidStateTransition("This load has no active claim.")

            # if claim.status == ClaimStatus.COMPLETED or load.status == LoadStatus.DELIVERED:
            #     raise InvalidStateTransition("This load has already been delivered.")
            
            load.mark_delivered(user.user_id)
            if not repo.transition_load_status(load_id, LoadStatus.PICKED_UP, LoadStatus.DELIVERED):
                raise InvalidStateTransition("Load state changed; please refresh.")
            claim.complete()
            repo.update_claim(claim.id, claim)

            # Only the request that won the compare-and-set gets here: paid exactly once.
            # The worker captures the money, then pays the carrier and HaulLink.
            payment = repo.get_payment_by_claim(claim.id)
            repo.add_outbox_entry(OutboxEntryType.CAPTURE_FUNDS, payment.id,
                                  OutboxPayload.for_claim(load, claim, payment))
            return load_dto(load, full=True)

        return self._do_once(user, idempotency_key, f"deliver:{load_id}", 200, deliver)

    def cancel(self, user: AuthUser, load_id: str) -> dict:
        with self.unit_of_work() as repo:
            load = self._get_load_for(repo, user, load_id)
            previous_status = load.status
            load.cancel(user.user_id)                            # who may cancel, and when
            if not repo.transition_load_status(load_id, previous_status, LoadStatus.CANCELED):
                raise InvalidStateTransition("Load state changed; please refresh.")
            if previous_status == LoadStatus.CLAIMED:
                claim = repo.get_active_claim_for_load(load_id)
                if claim is not None:
                    claim.cancel_claim()
                    repo.update_claim(claim.id, claim)
                    payment = repo.get_payment_by_claim(claim.id)
                    if(payment):
                        repo.add_outbox_entry(OutboxEntryType.RELEASE_HOLD, payment.id,
                                              OutboxPayload.for_claim(load, claim, payment))
        return load_dto(load, full=True)

    def list_carrier_claims(self, user: AuthUser, carrier_id: str) -> list[dict]:
        user.require_role(Role.CARRIER)
        if user.user_id != carrier_id:
            raise NotOwner()
        with self.unit_of_work() as repo:
            claims = repo.list_claims_by_carrier(carrier_id)
            loads = [repo.get_load(claim.load_id) for claim in claims]
        return [claim_dto(claim, with_money=True, load=load) for claim, load in zip(claims, loads)]

    # ======================= carrier payout account ========================== 
    def get_carrier_account(self, user: AuthUser, carrier_id: str) -> dict:
        """The carrier's name, payout setup and Stripe balance (only for that carrier)."""
        with self.unit_of_work() as repo:
            carrier = self._get_own_carrier(repo, user, carrier_id)
        if carrier.stripe_onboarded:
            balance = self.payment_gateway.carrier_balance(carrier.stripe_account_id)
        else:
            balance = Money(Decimal("0.00"), "CAD")
        return {"id": carrier.id, "name": carrier.name, "onboarded": carrier.stripe_onboarded,
                "balance": f"{balance.amount:.2f}", "currency": balance.currency}

    def start_onboarding(self, user: AuthUser, carrier_id: str, return_url: str, refresh_url: str) -> str:
        """The Stripe page where the carrier sets up payouts (return_url if it is already done)."""
        with self.unit_of_work() as repo:
            carrier = self._get_own_carrier(repo, user, carrier_id)
            if carrier.stripe_account_id is None:          # accounts made before Stripe was added
                carrier.stripe_account_id = self.payment_gateway.create_carrier_account(
                    name=carrier.name, email=carrier.email)
                repo.update_carrier(carrier.id, carrier)
        if carrier.stripe_onboarded:
            return return_url
        return self.payment_gateway.onboarding_link(account_id=carrier.stripe_account_id,
                                                    return_url=return_url, refresh_url=refresh_url)

    def finish_onboarding(self, user: AuthUser, carrier_id: str) -> dict:
        """Stripe sends the carrier back here. Ask Stripe if the account is ready and save the answer."""
        with self.unit_of_work() as repo:
            carrier = self._get_own_carrier(repo, user, carrier_id)
            if carrier.stripe_account_id and not carrier.stripe_onboarded:
                carrier.stripe_onboarded = self.payment_gateway.is_onboarded(carrier.stripe_account_id)
                repo.update_carrier(carrier.id, carrier)
        return self.get_carrier_account(user, carrier_id)

    # ======================== small helpers ================================ 

    # Called by every idempotent operation (create_load, claim_load, pick_up, deliver) to ensure that
    # the same request is not processed twice.
    def _do_once(self, user: AuthUser, idempotency_key: str, request: str, status: int, action) -> tuple[dict, bool]:
        """Idempotency: run action(repo) only once for this key.
        Sending the same key again gives back the first answer, with replayed=True."""
        if not idempotency_key or len(idempotency_key) > 100:
            raise ValidationError("An Idempotency-Key (1-100 characters) is required.")
        request_hash = hashlib.sha256(request.encode()).hexdigest()

        earlier_answer = self._find_earlier_answer(user.user_id, idempotency_key, request_hash)
        if earlier_answer is not None:
            return earlier_answer, True
        try:
            with self.unit_of_work() as repo:
                answer = action(repo)

                is_existing = not repo.save_idempotency_key(idempotency_key, user.user_id, request_hash, status, answer)
                if is_existing:
                    raise IdempotencyConflict()        # the same request finished first: undo ours
        except (IdempotencyConflict):
            # maybe our own duplicate request (double click) won a moment ago
            earlier_answer = self._find_earlier_answer(user.user_id, idempotency_key, request_hash)
            if earlier_answer is not None:
                return earlier_answer, True
            raise
        except (InvalidStateTransition, LoadAlreadyClaimed, Exception):
            raise

        return answer, False

    def _find_earlier_answer(self, user_id: str, key: str, request_hash: str) -> Optional[dict]:
        """Was this exact request already done by this user? Then return its answer."""
        with self.unit_of_work() as repo:
            stored = repo.get_idempotency_key(key, user_id)        # keys are per user
        if stored is None:
            return None
        stored_hash, response = stored
        if stored_hash != request_hash:
            raise IdempotencyConflict()           # same key, different request -> 422
        return response["body"]

    def _get_own_carrier(self, repo, user: AuthUser, carrier_id: str) -> Carrier:
        """The logged-in carrier's own account (403 for anyone else)."""
        user.require_role(Role.CARRIER)
        if user.user_id != carrier_id:
            raise NotOwner()
        carrier = repo.get_carrier(carrier_id)
        if carrier is None:
            raise Unauthenticated("Unknown account.")
        return carrier

    def _get_load_for(self, repo, user: AuthUser, load_id: str, with_for_update = True) -> Load:
        """Read the load with SELECT ... FOR UPDATE by default"""
        load = repo.get_load(load_id, for_update=with_for_update)
        if load is None or not load.is_participant(user.user_id):
            raise LoadNotFound()
        return load


# ===================== Data Transfer Objects (DTO) ======================================= 

# The DTO's / JSON object sent back to the caller.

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

def claim_dto(claim: Claim, with_money: bool, load: Optional[Load] = None) -> dict:
    """What the API sends back for a claim. The money is shown to the carrier only.
    Pass the load to also send its title and status (used by the carrier's claim list)."""
    dto = {"id": claim.id, "loadId": claim.load_id, "status": claim.status.value,
           "claimedAt": claim.claimed_at.isoformat(),
           "completedAt": claim.completed_at.isoformat() if claim.completed_at else None}
    if with_money:
        dto.update({"carrierId": claim.carrier_id,
                    "totalPrice": f"{claim.revenue.total.amount:.2f}",
                    "fee": f"{claim.revenue.fee.amount:.2f}",
                    "payout": f"{claim.revenue.payout.amount:.2f}",
                    "currency": claim.revenue.total.currency})
    if load is not None:
        dto.update({"loadTitle": load.title, "loadStatus": load.status.value})
    return dto
