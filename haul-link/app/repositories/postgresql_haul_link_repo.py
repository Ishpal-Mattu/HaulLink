from __future__ import annotations
import threading
from contextlib import contextmanager

from typing import Generator
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.domains.models import Load, Location, Shipper, Carrier, Payment, Claim, EquipmentType, TimeWindow, Contact
from app.repositories.haul_link_repo import HaulLinkRepository

from app.database.models import ClaimModel, LoadModel, CarrierModel, ShipperModel, PaymentModel, IdempotencyKeyModel
from app.domains.money import Money, Revenue
from app.domains.enums import ClaimStatus, EquipmentType, LoadStatus, PaymentStatus, Currency


class DomainConv:
    """Converts database models to domain models."""

    @staticmethod
    def claim_to_domain(claim_model: ClaimModel) -> Claim:

        total = Money(claim_model.total_revenue, claim_model.currency)
        fee = Money(claim_model.fee, claim_model.currency)
        payout = Money(claim_model.payout, claim_model.currency)

        return Claim(
            id=claim_model.id,
            load_id=claim_model.load_id,
            carrier_id=claim_model.carrier_id,
            revenue = Revenue(total, fee, payout),
            status = ClaimStatus(claim_model.status),
            claimed_at=claim_model.claimed_at,
            completed_at=claim_model.completed_at
        )

    @staticmethod
    def load_to_domain(load_model: LoadModel) -> Load:
        return Load(
            id=load_model.id,
            shipper_id=load_model.shipper_id,
            title=load_model.title,
            description=load_model.description,
            weight_kg=load_model.weight_kg,
            equipment_needed=EquipmentType(load_model.equipment_needed),
            pickup=Location(
                address = load_model.pickup_address,
                city = load_model.pickup_city,
                region=load_model.pickup_region,
                postal_code=load_model.pickup_postal_code,
                country=load_model.pickup_country,
                contact=Contact(
                    name=load_model.pickup_contact_name,
                    phone=load_model.pickup_contact_phone
                )
            ),
            delivery=Location(
                address = load_model.delivery_address,
                city = load_model.delivery_city,
                region=load_model.delivery_region,
                postal_code=load_model.delivery_postal_code,
                country=load_model.delivery_country,
                contact=Contact(
                    name=load_model.delivery_contact_name,
                    phone=load_model.delivery_contact_phone
                )
            ),
            pickup_window=TimeWindow(
                start=load_model.pickup_window_start,
                end=load_model.pickup_window_end
            ),
            delivery_window=TimeWindow(
                start=load_model.delivery_window_start,
                end=load_model.delivery_window_end
            ),
            price=Money(load_model.price, load_model.currency),
            status=LoadStatus(load_model.status),
            claimed_by_carrier_id=load_model.claimed_by_carrier_id,
            pallet_count=load_model.pallet_count,
            instructions=load_model.instructions,
            created_at=load_model.created_at
        )

    @staticmethod
    def carrier_to_domain(carrier_model: CarrierModel) -> Carrier:
        return Carrier(
            id=carrier_model.id,
            name=carrier_model.name,
            email=carrier_model.email,
            balance=Money(carrier_model.balance, Currency.CAD)
        )

    @staticmethod
    def shipper_to_domain(shipper_model: ShipperModel) -> Shipper:
        return Shipper(
            id=shipper_model.id,
            name=shipper_model.name,
            email=shipper_model.email
        )

    @staticmethod
    def payment_to_domain(payment_model: PaymentModel) -> Payment:
        return Payment(
            id=payment_model.id,
            claim_id=payment_model.claim_id,
            amount=Money(payment_model.amount, payment_model.currency),
            status=PaymentStatus(payment_model.status),
            gateway_reference=payment_model.gateway_reference,
            created_at=payment_model.created_at
        )


class PostgresqlHaulLinkRepo(HaulLinkRepository):
    """PostgreSQL implementation of the Haul Link repository."""

    def __init__(self, session_factory:sessionmaker, lock_rows = True):
        self._session_factory = session_factory
        self._lock_rows = lock_rows
        self._local = threading.local()

    @contextmanager
    def transaction(self) -> Generator[Session | None, None, None]:  #public method to be used by the service layer
        """Context manager for a database transaction."""
        
        if getattr(self._local, "session", None) is not None:
            # Already in a transaction, yield control to the existing session
            yield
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
        """Get the current session, or create a new one if not in a transaction."""
        if getattr(self._local, "session", None) is not None:
            yield self._local.session
            return
        else:
            session = self._session_factory()
            try:
                yield session
            finally:
                session.close()

    def get_claim(self, claim_id: str, for_update: bool = False) -> Claim | None:
        with self._get_session() as session:
            should_lock = for_update and self._lock_rows
            row = session.get(ClaimModel, claim_id, with_for_update=should_lock)

            if row is None:
                return None

            return DomainConv.claim_to_domain(row)

    
    def save_claim(self, claim: Claim):
        with self.transaction():
            with self._get_session() as session:
                claim_model = ClaimModel(
                    id=claim.id,
                    load_id=claim.load_id,
                    carrier_id=claim.carrier_id,
                    total_revenue=claim.revenue.total.amount,
                    fee=claim.revenue.fee.amount,
                    payout=claim.revenue.payout.amount,
                    currency=claim.revenue.total.currency,
                    status=claim.status.value,
                    claimed_at=claim.claimed_at,
                    completed_at=claim.completed_at
                )
                session.add(claim_model)
                session.flush()  # Ensure the claim is saved before proceeding

    def update_claim_status(self, claim_id: str, new_status: ClaimStatus):
        with self.transaction():
            with self._get_session() as session:
                stmt = (
                    update(ClaimModel)
                    .where(ClaimModel.id == claim_id)
                    .values(status=new_status.value)
                )
                session.execute(stmt)

    
    def update_claim(self, claim_id: str, claim: Claim):
        with self.transaction():
            with self._get_session() as session:
                stmt = (
                    update(ClaimModel)
                    .where(ClaimModel.id == claim_id)
                    .values(
                        load_id=claim.load_id,
                        carrier_id=claim.carrier_id,
                        total_revenue=claim.revenue.total.amount,
                        fee=claim.revenue.fee.amount,
                        payout=claim.revenue.payout.amount,
                        currency=claim.revenue.total.currency,
                        status=claim.status.value,
                        claimed_at=claim.claimed_at,
                        completed_at=claim.completed_at
                    )
                )
                session.execute(stmt)

    
    def get_load(self, load_id: str, for_update: bool = False) -> Load | None:
        with self._get_session() as session:
            load_model = session.get(LoadModel, load_id, with_for_update=for_update and self._lock_rows)
            if load_model is None:
                return None
            return DomainConv.load_to_domain(load_model)

    
    def save_load(self, load: Load):
        with self.transaction():
            with self._get_session() as session:
                load_model = LoadModel(
                    id=load.id,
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
                    price=load.price.amount,  # Store the amount in cents
                    currency=load.price.currency,  # Store the currency
                    status=load.status.value,  # Store the status as a string
                    claimed_by_carrier_id=load.claimed_by_carrier_id,  # Store the claimed_by_carrier_id
                    pallet_count=load.pallet_count,  # Store the pallet_count
                    instructions=load.instructions,  # Store the instructions
                )
                session.add(load_model)
                session.flush()  # Ensure the load is saved before proceeding

    
    def update_load(self, load_id: str, load: Load):
        with self.transaction():
            with self._get_session() as session:
                stmt = (
                    update(LoadModel)
                    .where(LoadModel.id == load_id)
                    .values(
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
                        price=load.price.amount,  # Store the amount in cents
                        currency=load.price.currency,  # Store the currency
                        status=load.status.value,  # Store the status as a string
                        claimed_by_carrier_id=load.claimed_by_carrier_id,  # Store the claimed_by_carrier_id
                        pallet_count=load.pallet_count,  # Store the pallet_count
                        instructions=load.instructions,  # Store the instructions
                    )
                )
                session.execute(stmt) # calls flush() internally

    
    def delete_load(self, load_id: str):
        with self.transaction():
            with self._get_session() as session:
                stmt = delete(LoadModel).where(LoadModel.id == load_id)
                session.execute(stmt)

        
    def get_carrier(self, carrier_id: str, for_update: bool = False) -> Carrier | None  :
        with self._get_session() as session:
            carrier_model = session.get(CarrierModel, carrier_id, with_for_update=for_update and self._lock_rows)
            if carrier_model is None:
                return None
            return DomainConv.carrier_to_domain(carrier_model)

    
    def save_carrier(self, carrier: Carrier):
        with self.transaction():
            with self._get_session() as session:
                carrier_model = CarrierModel(
                    id=carrier.id,
                    name=carrier.name,
                    email=carrier.email,
                    balance=carrier.balance.amount  # Store the balance in dollars (Decimal)
                )
                session.add(carrier_model)
                session.flush()  # Ensure the carrier is saved before proceeding

    
    def update_carrier(self, carrier_id: str, carrier: Carrier):
        with self.transaction():
            with self._get_session() as session:
                stmt = (
                    update(CarrierModel)
                    .where(CarrierModel.id == carrier_id)
                    .values(
                        name=carrier.name,
                        email=carrier.email,
                        balance=carrier.balance.amount  # Store the balance in dollars (Decimal)
                    )
                )
                session.execute(stmt) # calls flush() internally

    
    def delete_carrier(self, carrier_id: str):
        with self.transaction():
            with self._get_session() as session:
                stmt = delete(CarrierModel).where(CarrierModel.id == carrier_id)
                session.execute(stmt)

    
    def get_shipper(self, shipper_id: str, for_update: bool = False) -> Shipper | None:
        with self._get_session() as session:
            shipper_model = session.get(ShipperModel, shipper_id, with_for_update=for_update and self._lock_rows)
            if shipper_model is None:
                return None
            return DomainConv.shipper_to_domain(shipper_model)
        

    
    def save_shipper(self, shipper: Shipper):
        with self.transaction():
            with self._get_session() as session:
                shipper_model = ShipperModel(
                    id=shipper.id,
                    name=shipper.name,
                    email=shipper.email
                )
                session.add(shipper_model)
                session.flush()  # Ensure the shipper is saved before proceeding

    
    def update_shipper(self, shipper_id: str, shipper: Shipper):
        with self.transaction():
            with self._get_session() as session:
                stmt = (
                    update(ShipperModel)
                    .where(ShipperModel.id == shipper_id)
                    .values(
                        name=shipper.name,
                        email=shipper.email
                    )
                )
                session.execute(stmt) # calls flush() internally

    
    def delete_shipper(self, shipper_id: str):
        with self.transaction():
            with self._get_session() as session:
                stmt = delete(ShipperModel).where(ShipperModel.id == shipper_id)
                session.execute(stmt)

    
    def get_idempotency_key(self, key: str, with_for_update: bool = False) -> tuple[str, dict] | None:
        with self._get_session() as session:
            row = session.get(IdempotencyKeyModel, key, with_for_update=with_for_update and self._lock_rows)
            if row is None:
                return None
            
            return row.request_hash, {
                "key": row.key,
                "status": row.response_status,
                "carrier_id": row.carrier_id,
                "body": row.response_body    
            }

    
    def put_idempotency_key(self, key: str, request_hash: str, status: int, body: str):
        with self.transaction():
            with self._get_session() as session:
                stmt = pg_insert(IdempotencyKeyModel).values(
                    key=key,
                    request_hash=request_hash,
                    response_status=status,
                    response_body=body
                ).on_conflict_do_update(
                    index_elements=[IdempotencyKeyModel.key],
                    set_={
                        "request_hash": request_hash,
                        "response_status": status,
                        "response_body": body
                    }
                )
                session.execute(stmt)


    # Payment methods - TODO: Implement for Phase 3
    def get_payment(self, payment_id: str):
        ...

    
    def save_payment(self, payment: Payment):
        ...

    
    def update_payment(self, payment_id: str, payment: Payment):
        ...

    
    def delete_payment(self, payment_id: str):
        ...