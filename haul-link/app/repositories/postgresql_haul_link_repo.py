from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Generator, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import (
    CarrierModel, ClaimModel, IdempotencyKeyModel, LoadModel, PaymentModel, ShipperModel,
)
from app.domains.enums import ClaimStatus, EquipmentType, LoadStatus, PaymentStatus, Role
from app.domains.models import Carrier, Claim, Contact, Load, Location, Payment, Shipper, TimeWindow
from app.domains.money import Money, Revenue
from app.repositories.haul_link_repo import Credentials, HaulLinkRepository

from sqlalchemy.exc import SQLAlchemyError

LIVE_CLAIM_STATUSES = (ClaimStatus.CLAIMED.value, ClaimStatus.COMPLETED.value)


class DomainConv:
    """Converts database rows to domain objects."""

    @staticmethod
    def claim_to_domain(m: ClaimModel) -> Claim:
        return Claim(
            id=m.id,
            load_id=m.load_id,
            carrier_id=m.carrier_id,
            revenue=Revenue(
                total=Money(m.total_revenue, m.currency),
                fee=Money(m.fee, m.currency),
                payout=Money(m.payout, m.currency),
            ),
            status=ClaimStatus(m.status),
            claimed_at=m.claimed_at,
            completed_at=m.completed_at,
        )

    @staticmethod
    def load_to_domain(m: LoadModel) -> Load:
        return Load(
            id=m.id,
            shipper_id=m.shipper_id,
            title=m.title,
            description=m.description,
            weight_kg=m.weight_kg,
            equipment_needed=EquipmentType(m.equipment_needed),
            pickup=Location(
                address=m.pickup_address, city=m.pickup_city, region=m.pickup_region,
                postal_code=m.pickup_postal_code, country=m.pickup_country,
                contact=Contact(name=m.pickup_contact_name, phone=m.pickup_contact_phone),
            ),
            delivery=Location(
                address=m.delivery_address, city=m.delivery_city, region=m.delivery_region,
                postal_code=m.delivery_postal_code, country=m.delivery_country,
                contact=Contact(name=m.delivery_contact_name, phone=m.delivery_contact_phone),
            ),
            pickup_window=TimeWindow(start=m.pickup_window_start, end=m.pickup_window_end),
            delivery_window=TimeWindow(start=m.delivery_window_start, end=m.delivery_window_end),
            price=Money(m.price, m.currency),
            status=LoadStatus(m.status),
            claimed_by_carrier_id=m.claimed_by_carrier_id,
            pallet_count=m.pallet_count,
            instructions=m.instructions,
            created_at=m.created_at,
        )

    @staticmethod
    def carrier_to_domain(m: CarrierModel) -> Carrier:
        return Carrier(id=m.id, name=m.name, email=m.email, balance=Money(m.balance, "CAD"))

    @staticmethod
    def shipper_to_domain(m: ShipperModel) -> Shipper:
        return Shipper(id=m.id, name=m.name, email=m.email)

    @staticmethod
    def payment_to_domain(m: PaymentModel) -> Payment:
        return Payment(
            id=m.id,
            claim_id=m.claim_id,
            amount=Money(m.amount, m.currency),
            status=PaymentStatus(m.status),
            gateway_reference=m.gateway_reference,
            created_at=m.created_at,
        )


def _load_values(load: Load) -> dict:
    return dict(
        shipper_id=load.shipper_id,
        title=load.title,
        description=load.description,
        weight_kg=load.weight_kg,
        equipment_needed=load.equipment_needed.value,
        pickup_address=load.pickup.address,
        pickup_city=load.pickup.city,
        pickup_region=load.pickup.region,
        pickup_postal_code=load.pickup.postal_code,
        pickup_country=load.pickup.country,
        pickup_contact_name=load.pickup.contact.name,
        pickup_contact_phone=load.pickup.contact.phone,
        delivery_address=load.delivery.address,
        delivery_city=load.delivery.city,
        delivery_region=load.delivery.region,
        delivery_postal_code=load.delivery.postal_code,
        delivery_country=load.delivery.country,
        delivery_contact_name=load.delivery.contact.name,
        delivery_contact_phone=load.delivery.contact.phone,
        pickup_window_start=load.pickup_window.start,
        pickup_window_end=load.pickup_window.end,
        delivery_window_start=load.delivery_window.start,
        delivery_window_end=load.delivery_window.end,
        price=load.price.amount,
        currency=load.price.currency,
        status=load.status.value,
        claimed_by_carrier_id=load.claimed_by_carrier_id,
        pallet_count=load.pallet_count,
        instructions=load.instructions,
    )


def _claim_values(claim: Claim) -> dict:
    return dict(
        load_id=claim.load_id,
        carrier_id=claim.carrier_id,
        total_revenue=claim.revenue.total.amount,
        fee=claim.revenue.fee.amount,
        payout=claim.revenue.payout.amount,
        currency=claim.revenue.total.currency,
        status=claim.status.value,
        claimed_at=claim.claimed_at,
        completed_at=claim.completed_at,
    )


class PostgresqlHaulLinkRepo(HaulLinkRepository):
    """PostgreSQL implementation.

    Thread-local session: use it from synchronous request handlers (FastAPI `def` routes run
    in a thread pool, one thread per request). Do NOT call it from `async def` routes.
    Wrap each use case in `with repo.transaction():` so row locks are actually held.
    """

    def __init__(self, session_factory: sessionmaker, lock_rows: bool = True):
        self._session_factory = session_factory
        self._lock_rows = lock_rows
        self._local = threading.local()

    @contextmanager
    def transaction(self) -> Generator[None, None, None]:
        if getattr(self._local, "session", None) is not None:
            yield                       # already inside a transaction: join it
            return

        session = self._session_factory()
        self._local.session = session
        try:
            yield
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            self._local.session = None
            session.close()

    @contextmanager
    def _get_session(self) -> Generator[Session, None, None]:
        current = getattr(self._local, "session", None)
        if current is not None:
            yield current
            return
        session = self._session_factory()
        try:
            yield session
        finally:
            session.close()

    def _lock(self, for_update: bool) -> bool:
        return for_update and self._lock_rows

    # ---- claims -------------------------------------------------------
    def get_claim(self, claim_id: str, for_update: bool = False) -> Optional[Claim]:
        with self._get_session() as session:
            row = session.get(ClaimModel, claim_id, with_for_update=self._lock(for_update))
            return DomainConv.claim_to_domain(row) if row else None

    def save_claim(self, claim: Claim):
        with self.transaction(), self._get_session() as session:
            session.add(ClaimModel(id=claim.id, **_claim_values(claim)))
            session.flush()

    def update_claim_status(self, claim_id: str, new_status: ClaimStatus):
        with self.transaction(), self._get_session() as session:
            session.execute(
                update(ClaimModel).where(ClaimModel.id == claim_id).values(status=new_status.value))

    def update_claim(self, claim_id: str, claim: Claim):
        with self.transaction(), self._get_session() as session:
            session.execute(
                update(ClaimModel).where(ClaimModel.id == claim_id).values(**_claim_values(claim)))

    def delete_claim(self, claim_id: str):
        with self.transaction(), self._get_session() as session:
            session.execute(delete(ClaimModel).where(ClaimModel.id == claim_id))

    def get_active_claim_for_load(self, load_id: str) -> Optional[Claim]:
        with self._get_session() as session:
            row = session.execute(
                select(ClaimModel).where(ClaimModel.load_id == load_id,
                                         ClaimModel.status.in_(LIVE_CLAIM_STATUSES))).scalars().first()
            return DomainConv.claim_to_domain(row) if row else None

    def list_claims_by_carrier(self, carrier_id: str) -> list[Claim]:
        with self._get_session() as session:
            rows = session.execute(
                select(ClaimModel).where(ClaimModel.carrier_id == carrier_id)
                .order_by(ClaimModel.claimed_at.desc())).scalars().all()
            return [DomainConv.claim_to_domain(r) for r in rows]

    # ---- loads --------------------------------------------------------
    def get_load(self, load_id: str, for_update: bool = False) -> Optional[Load]:
        with self._get_session() as session:
            row = session.get(LoadModel, load_id, with_for_update=self._lock(for_update))
            return DomainConv.load_to_domain(row) if row else None

    def save_load(self, load: Load):
        with self.transaction(), self._get_session() as session:
            session.add(LoadModel(id=load.id, **_load_values(load)))
            session.flush()

    def update_load(self, load_id: str, load: Load):
        with self.transaction(), self._get_session() as session:
            session.execute(
                update(LoadModel).where(LoadModel.id == load_id).values(**_load_values(load)))

    def delete_load(self, load_id: str):
        with self.transaction(), self._get_session() as session:
            session.execute(delete(LoadModel).where(LoadModel.id == load_id))

    def hold_if_open(self, load_id: str, carrier_id: str) -> bool:
        """Race guard #1. Exactly one concurrent caller sees rowcount == 1."""
        try:
            with self.transaction(), self._get_session() as session:
                result = session.execute(
                    update(LoadModel)
                    .where(LoadModel.id == load_id, LoadModel.status == LoadStatus.OPEN.value)
                    .values(status=LoadStatus.ON_HOLD.value, claimed_by_carrier_id=carrier_id))
                session.flush()
            return True
        except SQLAlchemyError as e:
            # Log the error for debugging purposes
            print(f"Database error occurred: {e}")
            return False

        
    def transition_load_status(self, load_id: str, expected: LoadStatus, new: LoadStatus,
                               only_if_carrier: Optional[str] = None,
                               clear_carrier: bool = False) -> bool:
        """Compare-and-set on the load status (optionally on the holding carrier too)."""
        conditions = [LoadModel.id == load_id, LoadModel.status == expected.value]
        if only_if_carrier is not None:
            conditions.append(LoadModel.claimed_by_carrier_id == only_if_carrier)
        values: dict = {"status": new.value}
        if clear_carrier:
            values["claimed_by_carrier_id"] = None

        try:    
            with self.transaction(), self._get_session() as session:
                result = session.execute(update(LoadModel).where(*conditions).values(**values))
            return True
        except SQLAlchemyError as e:
            # Log the error for debugging purposes
            print(f"Database error occurred: {e}")
            return False

    # In case error happens during a third party payment process, we need to release the hold on the load and make it available for other carriers to claim. 
    # This method will reopen loads that have been stuck in the "on_hold" status since before a specified cutoff time.
    def release_stale_holds(self, cutoff: datetime) -> bool:
        try:
            with self.transaction(), self._get_session() as session:
                result = session.execute(
                    update(LoadModel)
                    .where(LoadModel.status == LoadStatus.ON_HOLD.value, LoadModel.updated_at < cutoff)
                    .values(status=LoadStatus.OPEN.value, claimed_by_carrier_id=None))
            return True
        except SQLAlchemyError as e:
            # Log the error for debugging purposes
            print(f"Database error occurred: {e}")
            return False

    def list_open_loads(self, equipment: Optional[EquipmentType] = None,
                        limit: int = 50, offset: int = 0) -> list[Load]:
        stmt = select(LoadModel).where(LoadModel.status == LoadStatus.OPEN.value)
        if equipment is not None:
            stmt = stmt.where(LoadModel.equipment_needed == equipment.value)
        stmt = stmt.order_by(LoadModel.created_at.desc()).limit(limit).offset(offset)
        with self._get_session() as session:
            return [DomainConv.load_to_domain(r) for r in session.execute(stmt).scalars().all()]

    def list_loads_by_shipper(self, shipper_id: str) -> list[Load]:
        with self._get_session() as session:
            rows = session.execute(
                select(LoadModel).where(LoadModel.shipper_id == shipper_id)
                .order_by(LoadModel.created_at.desc())).scalars().all()
            return [DomainConv.load_to_domain(r) for r in rows]

    # ---- carriers -----------------------------------------------------
    def get_carrier(self, carrier_id: str, for_update: bool = False) -> Optional[Carrier]:
        with self._get_session() as session:
            row = session.get(CarrierModel, carrier_id, with_for_update=self._lock(for_update))
            return DomainConv.carrier_to_domain(row) if row else None

    def save_carrier(self, carrier: Carrier, password_hash: str):
        with self.transaction(), self._get_session() as session:
            session.add(CarrierModel(
                id=carrier.id, name=carrier.name, email=carrier.email,
                password_hash=password_hash, balance=carrier.balance.amount))
            session.flush()

    def update_carrier(self, carrier_id: str, carrier: Carrier):
        """Profile fields only. Balance changes go through credit_carrier_balance()."""
        with self.transaction(), self._get_session() as session:
            session.execute(
                update(CarrierModel).where(CarrierModel.id == carrier_id)
                .values(name=carrier.name, email=carrier.email))

    def delete_carrier(self, carrier_id: str):
        with self.transaction(), self._get_session() as session:
            session.execute(delete(CarrierModel).where(CarrierModel.id == carrier_id))

    def credit_carrier_balance(self, carrier_id: str, amount: Money) -> None:
        with self.transaction(), self._get_session() as session:
            session.execute(
                update(CarrierModel).where(CarrierModel.id == carrier_id)
                .values(balance=CarrierModel.balance + amount.amount))

    # ---- shippers -----------------------------------------------------
    def get_shipper(self, shipper_id: str, for_update: bool = False) -> Optional[Shipper]:
        with self._get_session() as session:
            row = session.get(ShipperModel, shipper_id, with_for_update=self._lock(for_update))
            return DomainConv.shipper_to_domain(row) if row else None

    def save_shipper(self, shipper: Shipper, password_hash: str):
        with self.transaction(), self._get_session() as session:
            session.add(ShipperModel(
                id=shipper.id, name=shipper.name, email=shipper.email, password_hash=password_hash))
            session.flush()

    def update_shipper(self, shipper_id: str, shipper: Shipper):
        with self.transaction(), self._get_session() as session:
            session.execute(
                update(ShipperModel).where(ShipperModel.id == shipper_id)
                .values(name=shipper.name, email=shipper.email))

    def delete_shipper(self, shipper_id: str):
        with self.transaction(), self._get_session() as session:
            session.execute(delete(ShipperModel).where(ShipperModel.id == shipper_id))

    # ---- credentials (login) -------------------------------------------
    def get_credentials_by_email(self, email: str) -> Optional[Credentials]:
        with self._get_session() as session:
            row = session.execute(
                select(ShipperModel.id, ShipperModel.password_hash)
                .where(ShipperModel.email == email)).first()
            if row:
                return Credentials(user_id=row.id, role=Role.SHIPPER, password_hash=row.password_hash)
            row = session.execute(
                select(CarrierModel.id, CarrierModel.password_hash)
                .where(CarrierModel.email == email)).first()
            if row:
                return Credentials(user_id=row.id, role=Role.CARRIER, password_hash=row.password_hash)
            return None

    # ---- idempotency keys ----------------------------------------------
    def get_idempotency_key(self, key: str, carrier_id: str,
                            with_for_update: bool = False) -> Optional[tuple[str, dict]]:
        with self._get_session() as session:
            row = session.get(IdempotencyKeyModel, (key, carrier_id),
                              with_for_update=self._lock(with_for_update))
            if row is None:
                return None
            return row.request_hash, {"status": row.response_status, "body": row.response_body}

    def save_idempotency_key(self, key: str, carrier_id: str, request_hash: str,
                             status: int, body: dict) -> bool:
        with self.transaction(), self._get_session() as session:
            result = session.execute(
                pg_insert(IdempotencyKeyModel)
                .values(key=key, carrier_id=carrier_id, request_hash=request_hash,
                        response_status=status, response_body=body)
                .on_conflict_do_nothing(index_elements=["key", "carrier_id"]))
            return result.rowcount == 1

    # ---- payments (TODO: Phase 3) -----------------------------------------
    def get_payment(self, payment_id: str):
        raise NotImplementedError

    def save_payment(self, payment: Payment):
        raise NotImplementedError

    def update_payment(self, payment_id: str, payment: Payment):
        raise NotImplementedError

    def delete_payment(self, payment_id: str):
        raise NotImplementedError
