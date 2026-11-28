from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Generator, Iterator, Optional
from typing import cast
from zoneinfo import ZoneInfo

from sqlalchemy.engine import CursorResult
from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import (
    CarrierModel, ClaimModel, EscrowLedgerModel, HaulLinkBankModel, IdempotencyKeyModel, LoadModel,
    OutboxModel, PaymentModel, ShipperModel,
)
from app.domains.enums import (
    ClaimStatus, EquipmentType, LedgerEntryType, LoadStatus, OutboxEvent, PaymentStatus, Role,
)
from app.domains.models import (
    Carrier, Claim, Contact, Load, Location, OutboxEntry, Payment, Shipper, TimeWindow,
)
from app.domains.money import Money, Revenue
from app.repositories.haul_link_repo import Credentials, HaulLinkRepository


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

        pick_window = TimeWindow(start=m.pickup_window_start, end=m.pickup_window_end)
        pick_window.start = pick_window.start.astimezone(ZoneInfo(m.pickup_window_tz))
        pick_window.end = pick_window.end.astimezone(ZoneInfo(m.pickup_window_tz))

        del_window = TimeWindow(start=m.delivery_window_start, end=m.delivery_window_end)
        del_window.start = del_window.start.astimezone(ZoneInfo(m.delivery_window_tz))
        del_window.end = del_window.end.astimezone(ZoneInfo(m.delivery_window_tz))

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
            pickup_window=pick_window,
            delivery_window=del_window,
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

    pickup_tz = load.pickup_window.start.tzinfo
    del_tz = load.delivery_window.start.tzinfo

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
        pickup_window_tz=pickup_tz.key if isinstance(pickup_tz, ZoneInfo) else "UTC",
        delivery_window_tz=del_tz.key if isinstance(del_tz, ZoneInfo) else "UTC"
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
    """All the SQL lives here. Every method works inside ONE database session.

    The methods never commit by themselves. You open a unit of work, call as many
    methods as you need, and they are all saved together at the end (see unit_of_work below).
    """

    def __init__(self, session: Session):
        self._session = session

    # ---- claims -------------------------------------------------------
    def get_claim(self, claim_id: str, for_update: bool = False) -> Optional[Claim]:
        row = self._session.get(ClaimModel, claim_id, with_for_update=for_update, populate_existing=for_update)
        return DomainConv.claim_to_domain(row) if row else None

    def save_claim(self, claim: Claim):
        self._session.add(ClaimModel(id=claim.id, **_claim_values(claim)))
        self._session.flush()

    def update_claim_status(self, claim_id: str, new_status: ClaimStatus):
        self._session.execute(
            update(ClaimModel).where(ClaimModel.id == claim_id).values(status=new_status.value))

    def update_claim(self, claim_id: str, claim: Claim):
        self._session.execute(
            update(ClaimModel).where(ClaimModel.id == claim_id).values(**_claim_values(claim)))

    def delete_claim(self, claim_id: str):
        self._session.execute(delete(ClaimModel).where(ClaimModel.id == claim_id))

    def get_active_claim_for_load(self, load_id: str) -> Optional[Claim]:
        row = self._session.execute(
            select(ClaimModel).where(ClaimModel.load_id == load_id,
                                     ClaimModel.status.in_(LIVE_CLAIM_STATUSES))).scalars().first()
        return DomainConv.claim_to_domain(row) if row else None

    def list_claims_by_carrier(self, carrier_id: str) -> list[Claim]:
        rows = self._session.execute(
            select(ClaimModel).where(ClaimModel.carrier_id == carrier_id)
            .order_by(ClaimModel.claimed_at.desc())).scalars().all()
        return [DomainConv.claim_to_domain(r) for r in rows]

    # ---- loads --------------------------------------------------------
    def get_load(self, load_id: str, for_update: bool = False) -> Optional[Load]:
        row = self._session.get(LoadModel, load_id, with_for_update=for_update, populate_existing=for_update)
        return DomainConv.load_to_domain(row) if row else None

    def save_load(self, load: Load):
        self._session.add(LoadModel(id=load.id, **_load_values(load)))
        self._session.flush()

    def update_load(self, load_id: str, load: Load):
        self._session.execute(
            update(LoadModel).where(LoadModel.id == load_id).values(**_load_values(load)))

    def delete_load(self, load_id: str):
        self._session.execute(delete(LoadModel).where(LoadModel.id == load_id))

    def hold_if_open(self, load_id: str, carrier_id: str) -> bool:
        """Race guard #1. The check and the change happen in ONE SQL statement:

            UPDATE loads SET status = 'on_hold', claimed_by_carrier_id = :carrier
            WHERE id = :id AND status = 'open'

        PostgreSQL locks the row while it updates it. If 10 carriers send this at the
        same moment, the first one changes the row; the other 9 wait, then see that the
        status is no longer 'open', so they change 0 rows. Exactly one caller gets True."""
        
        result = cast(CursorResult, self._session.execute(
            update(LoadModel)
            .where(LoadModel.id == load_id, LoadModel.status == LoadStatus.OPEN.value)
            .values(status=LoadStatus.ON_HOLD.value, claimed_by_carrier_id=carrier_id)))
        return result.rowcount == 1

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

        result = cast(CursorResult, self._session.execute(
            update(LoadModel).where(*conditions).values(**values)))
        return result.rowcount == 1

    # In case an error happens during a third party payment process, we need to release the hold on the load and make it available for other carriers to claim.
    # This method will reopen loads that have been stuck in the "on_hold" status since before a specified cutoff time.
    # Not called anywhere yet: the sweeper that uses it comes in a later stage of the project.
    def release_stale_holds(self, cutoff: datetime) -> int:
        result = cast(CursorResult, self._session.execute(
            update(LoadModel)
            .where(LoadModel.status == LoadStatus.ON_HOLD.value, LoadModel.updated_at < cutoff)
            .values(status=LoadStatus.OPEN.value, claimed_by_carrier_id=None)))
        return result.rowcount

    def list_open_loads(self, equipment: Optional[EquipmentType] = None,
                        limit: int = 50, offset: int = 0) -> list[Load]:
        stmt = select(LoadModel).where(LoadModel.status == LoadStatus.OPEN.value)
        if equipment is not None:
            stmt = stmt.where(LoadModel.equipment_needed == equipment.value)
        stmt = stmt.order_by(LoadModel.created_at.desc()).limit(limit).offset(offset)
        return [DomainConv.load_to_domain(r) for r in self._session.execute(stmt).scalars().all()]

    def list_loads_by_shipper(self, shipper_id: str) -> list[Load]:
        rows = self._session.execute(
            select(LoadModel).where(LoadModel.shipper_id == shipper_id)
            .order_by(LoadModel.created_at.desc())).scalars().all()
        return [DomainConv.load_to_domain(r) for r in rows]

    # ---- carriers -----------------------------------------------------
    def get_carrier(self, carrier_id: str, for_update: bool = False) -> Optional[Carrier]:
        row = self._session.get(CarrierModel, carrier_id, with_for_update=for_update, populate_existing=for_update)
        return DomainConv.carrier_to_domain(row) if row else None

    def save_carrier(self, carrier: Carrier, password_hash: str):
        self._session.add(CarrierModel(
            id=carrier.id, name=carrier.name, email=carrier.email,
            password_hash=password_hash, balance=carrier.balance.amount))
        self._session.flush()

    def update_carrier(self, carrier_id: str, carrier: Carrier):
        """Profile fields only. Balance changes go through credit_carrier_balance()."""
        self._session.execute(
            update(CarrierModel).where(CarrierModel.id == carrier_id)
            .values(name=carrier.name, email=carrier.email))

    def delete_carrier(self, carrier_id: str):
        self._session.execute(delete(CarrierModel).where(CarrierModel.id == carrier_id))

    def credit_carrier_balance(self, carrier_id: str, amount: Money) -> None:
        self._session.execute(
            update(CarrierModel).where(CarrierModel.id == carrier_id)
            .values(balance=CarrierModel.balance + amount.amount))

    # ---- shippers -----------------------------------------------------
    def get_shipper(self, shipper_id: str, for_update: bool = False) -> Optional[Shipper]:
        row = self._session.get(ShipperModel, shipper_id, with_for_update=for_update, populate_existing=for_update)
        return DomainConv.shipper_to_domain(row) if row else None

    def save_shipper(self, shipper: Shipper, password_hash: str):
        self._session.add(ShipperModel(
            id=shipper.id, name=shipper.name, email=shipper.email, password_hash=password_hash))
        self._session.flush()

    def update_shipper(self, shipper_id: str, shipper: Shipper):
        self._session.execute(
            update(ShipperModel).where(ShipperModel.id == shipper_id)
            .values(name=shipper.name, email=shipper.email))

    def delete_shipper(self, shipper_id: str):
        self._session.execute(delete(ShipperModel).where(ShipperModel.id == shipper_id))

    # ---- credentials (login) -------------------------------------------
    def get_credentials_by_email(self, email: str) -> Optional[Credentials]:
        row = self._session.execute(
            select(ShipperModel.id, ShipperModel.password_hash)
            .where(ShipperModel.email == email)).first()
        if row:
            return Credentials(user_id=row.id, role=Role.SHIPPER, password_hash=row.password_hash)
        row = self._session.execute(
            select(CarrierModel.id, CarrierModel.password_hash)
            .where(CarrierModel.email == email)).first()
        if row:
            return Credentials(user_id=row.id, role=Role.CARRIER, password_hash=row.password_hash)
        return None

    # ---- idempotency keys ----------------------------------------------
    def get_idempotency_key(self, key: str, carrier_id: str,
                            with_for_update: bool = False) -> Optional[tuple[str, dict]]:
        row = self._session.get(IdempotencyKeyModel, (key, carrier_id),
                          with_for_update=with_for_update)
        if row is None:
            return None
        return row.request_hash, {"status": row.response_status, "body": row.response_body}

    def save_idempotency_key(self, key: str, carrier_id: str, request_hash: str,
                             status: int, body: dict) -> bool:
        result = self._session.execute(
            pg_insert(IdempotencyKeyModel)
            .values(key=key, carrier_id=carrier_id, request_hash=request_hash,
                    response_status=status, response_body=body)
            .on_conflict_do_nothing(index_elements=["key", "carrier_id"]))
        return result.rowcount == 1

    # ---- payments -------------------------------------------------------
    def get_payment(self, payment_id: str, for_update: bool = False) -> Optional[Payment]:
        row = self._session.get(PaymentModel, payment_id, with_for_update=for_update, populate_existing=for_update)
        return DomainConv.payment_to_domain(row) if row else None

    def get_payment_by_claim(self, claim_id: str) -> Optional[Payment]:
        row = self._session.execute(
            select(PaymentModel).where(PaymentModel.claim_id == claim_id)).scalars().first()
        return DomainConv.payment_to_domain(row) if row else None

    def save_payment(self, payment: Payment):
        self._session.add(PaymentModel(
            id=payment.id, claim_id=payment.claim_id, amount=payment.amount.amount,
            currency=payment.amount.currency, status=payment.status.value,
            gateway_reference=payment.gateway_reference))
        self._session.flush()

    def update_payment(self, payment_id: str, payment: Payment):
        """Only the status and the gateway reference ever change."""
        self._session.execute(
            update(PaymentModel).where(PaymentModel.id == payment_id)
            .values(status=payment.status.value, gateway_reference=payment.gateway_reference))

    def delete_payment(self, payment_id: str):
        self._session.execute(delete(PaymentModel).where(PaymentModel.id == payment_id))

    # ---- escrow ledger (append-only) -----------------------------------
    def add_ledger_entry(self, payment: Payment, entry_type: LedgerEntryType, amount: Money):
        self._session.add(EscrowLedgerModel(
            claim_id=payment.claim_id, payment_id=payment.id, entry_type=entry_type.value,
            amount=amount.amount, currency=amount.currency))

    # ---- HaulLink bank ---------------------------------------------------
    def credit_bank_balance(self, amount: Money) -> None:
        """There is only one bank row (added by a migration)."""
        self._session.execute(
            update(HaulLinkBankModel).values(balance=HaulLinkBankModel.balance + amount.amount))

    # ---- outbox ----------------------------------------------------------
    def add_outbox_entry(self, event_type: OutboxEvent, payment_id: str, payload: dict):
        self._session.add(OutboxModel(aggregate_id=payment_id, event_type=event_type.value, payload=payload))

    def take_due_outbox_entries(self, limit: int = 10, lease_seconds: int = 60) -> list[OutboxEntry]:
        """Take the entries that are due and mark them 'processing'"""
        now = datetime.now(timezone.utc)
        rows = self._session.execute(
            select(OutboxModel)
            .where(or_(OutboxModel.status == "pending", OutboxModel.status == "processing"),
                   OutboxModel.next_attempt_at <= now)
            .order_by(OutboxModel.id).limit(limit)
            .with_for_update(skip_locked=True)).scalars().all()
        for row in rows:
            row.status = "processing"
            row.next_attempt_at = now + timedelta(seconds=lease_seconds)
        return [OutboxEntry(id=r.id, event_type=OutboxEvent(r.event_type), payment_id=r.aggregate_id,
                            payload=r.payload, attempts=r.attempts) for r in rows]

    def mark_outbox_done(self, entry_id: int):
        self._session.execute(
            update(OutboxModel).where(OutboxModel.id == entry_id)
            .values(status="done", processed_at=datetime.now(timezone.utc)))

    def record_outbox_failure(self, entry_id: int, error: str, retry_at: Optional[datetime]):
        """retry_at=None means we gave up and the entry is 'dead' and is never retried."""
        values: dict = {"attempts": OutboxModel.attempts + 1, "last_error": error[:500]}
        if retry_at is None:
            values.update(status="dead", processed_at=datetime.now(timezone.utc))
        else:
            values.update(status="pending", next_attempt_at=retry_at)
        self._session.execute(update(OutboxModel).where(OutboxModel.id == entry_id).values(**values))


@contextmanager
def unit_of_work(session_factory: sessionmaker) -> Generator[PostgresqlHaulLinkRepo]:
    """One database transaction.
    """
    session = session_factory()
    try:
        yield PostgresqlHaulLinkRepo(session)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
