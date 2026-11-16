from __future__ import annotations
from decimal import Decimal

from sqlalchemy import (
    NUMERIC, BigInteger, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, Numeric,
    String, Text, func, text
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column



from datetime import datetime
from typing import Optional

from app.domains.enums import EquipmentType, LoadStatus, ClaimStatus, PaymentStatus




class Base(DeclarativeBase):
    pass

"""SQLAlchemy table definitions (persistence only, no business rules).

Repositories translate between these rows and the dataclasses in app.domains.
"""


ID_PK_DATA = dict(primary_key=True, server_default=text("gen_random_uuid()"))


def ts(**kw):
    return mapped_column(DateTime(timezone=True), **kw)

# A bank account for HauLink (demo purpose)
class HaulLinkBankModel(Base):
    __tablename__ = "haul_link_bank"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), **ID_PK_DATA)
    name: Mapped[str] = mapped_column(String(200))
    account_number: Mapped[str] = mapped_column(String(20))
    routing_number: Mapped[str] = mapped_column(String(9))
    balance: Mapped[Decimal] = mapped_column(Numeric(precision=19, scale=4), default=Decimal("0.0000"), nullable=False)  # 4 digit after decimal since it's money (no bad trimming of cents)
    created_at: Mapped[datetime] = ts(server_default=func.now())


class ShipperModel(Base):
    __tablename__ = "shippers"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), **ID_PK_DATA)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = ts(server_default=func.now())


class CarrierModel(Base):
    __tablename__ = "carriers"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), **ID_PK_DATA)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), unique=True)
    balance: Mapped[Decimal] = mapped_column(Numeric(precision=19, scale=4), default=Decimal("0.0000"), nullable=False)  # 4 digit after decimal since it's money (no bad trimming of cents)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = ts(server_default=func.now())


class LoadModel(Base):
    __tablename__ = "loads"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), **ID_PK_DATA)
    shipper_id: Mapped[str] = mapped_column(ForeignKey("shippers.id"), index=True)
    claimed_by_carrier_id: Mapped[Optional[str]] = mapped_column(ForeignKey("carriers.id"), index=True)

    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    weight_kg: Mapped[float] = mapped_column(Float)
    equipment_needed: Mapped[str] = mapped_column(String(20))
    pallet_count: Mapped[Optional[int]] = mapped_column(Integer)
    instructions: Mapped[Optional[str]] = mapped_column(Text)

    pickup_address: Mapped[str] = mapped_column(String(300))
    pickup_city: Mapped[str] = mapped_column(String(100))
    pickup_region: Mapped[str] = mapped_column(String(100))
    pickup_postal_code: Mapped[str] = mapped_column(String(20))
    pickup_country: Mapped[str] = mapped_column(String(2))
    pickup_contact_name: Mapped[str] = mapped_column(String(200))
    pickup_contact_phone: Mapped[str] = mapped_column(String(40))
    pickup_window_start: Mapped[datetime] = ts()
    pickup_window_end: Mapped[datetime] = ts()

    delivery_address: Mapped[str] = mapped_column(String(300))
    delivery_city: Mapped[str] = mapped_column(String(100))
    delivery_region: Mapped[str] = mapped_column(String(100))
    delivery_postal_code: Mapped[str] = mapped_column(String(20))
    delivery_country: Mapped[str] = mapped_column(String(2))
    delivery_contact_name: Mapped[str] = mapped_column(String(200))
    delivery_contact_phone: Mapped[str] = mapped_column(String(40))
    delivery_window_start: Mapped[datetime] = ts()
    delivery_window_end: Mapped[datetime] = ts()

    price: Mapped[Decimal] = mapped_column(Numeric(precision=19, scale=4), default=Decimal("0.0000"), nullable=False)  # 4 digit after decimal since it's money (no bad trimming of cents)
    currency: Mapped[str] = mapped_column(String(3))

    status: Mapped[str] = mapped_column(String(20), server_default="open") # open, on_hold ,claimed, delivered
    created_at: Mapped[datetime] = ts(server_default=func.now())
    updated_at: Mapped[datetime] = ts(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(f"status IN ('{LoadStatus.OPEN.value}', '{LoadStatus.CANCELED.value}', '{LoadStatus.ON_HOLD.value}','{LoadStatus.CLAIMED.value}','{LoadStatus.DELIVERED.value}', '{LoadStatus.PICKED_UP.value}')", name="status_valid"),
        CheckConstraint(f"equipment_needed IN ('{EquipmentType.DRY_VAN.value}','{EquipmentType.REEFER.value}','{EquipmentType.FLATBED.value}','{EquipmentType.STEP_DECK.value}','{EquipmentType.BOX_TRUCK.value}')", name="equipment_valid"),
        CheckConstraint("currency IN ('CAD','USD')", name="currency_valid"),
        CheckConstraint("price > 0", name="price_positive"),
        CheckConstraint("weight_kg > 0", name="weight_positive"),
        CheckConstraint("pallet_count IS NULL OR pallet_count > 0", name="pallets_positive"),
        CheckConstraint("pickup_window_end > pickup_window_start", name="pickup_window_order"),
        CheckConstraint("delivery_window_end > delivery_window_start", name="delivery_window_order"),
        CheckConstraint("delivery_window_end > pickup_window_end", name="delivery_after_pickup"),
        CheckConstraint("delivery_window_start > pickup_window_start", name="delivery_after_pickup_start"),
        CheckConstraint(
            f"(status = '{LoadStatus.OPEN.value}' AND claimed_by_carrier_id IS NULL) OR "
            f"(status <> '{LoadStatus.OPEN.value}' AND status <> '{LoadStatus.CANCELED.value}' AND claimed_by_carrier_id IS NOT NULL) OR "
            f"(status = '{LoadStatus.CANCELED.value}')",
            name="claimed_by_matches_status",
        ),
        # Fast listing of the marketplace: open loads, filtered by equipment.
        Index("ix_loads_open_listing", "equipment_needed", "created_at",
              postgresql_where=text("status = 'open'")),
    )


class ClaimModel(Base):
    __tablename__ = "claims"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), **ID_PK_DATA)
    load_id: Mapped[str] = mapped_column(ForeignKey("loads.id"), index=True)
    carrier_id: Mapped[str] = mapped_column(ForeignKey("carriers.id"), index=True)
    # shipper_id: Mapped[str] = mapped_column(ForeignKey("shippers.id"), index=True)

    total_revenue: Mapped[Decimal] = mapped_column(NUMERIC(precision=19, scale=4), default=Decimal("0.0000"), nullable=False)
    fee: Mapped[Decimal] = mapped_column(NUMERIC(precision=19, scale=4), default=Decimal("0.0000"), nullable=False)
    payout: Mapped[Decimal] = mapped_column(NUMERIC(precision=19, scale=4), default=Decimal("0.0000"), nullable=False)
    currency: Mapped[str] = mapped_column(String(3))

    status: Mapped[str] = mapped_column(String(20), server_default="claimed")
    claimed_at: Mapped[datetime] = ts(server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = ts(nullable=True)

    __table_args__ = (
        CheckConstraint(f"status IN ('{ClaimStatus.CLAIMED.value}','{ClaimStatus.COMPLETED.value}','{ClaimStatus.CANCELLED.value}','{ClaimStatus.PAYMENT_FAILED.value}')", name="status_valid"),
        CheckConstraint("fee_cents >= 0 AND payout_cents >= 0", name="amounts_nonnegative"),
        CheckConstraint("fee_cents + payout_cents = total_cents", name="split_adds_up"),
        # Second line of defense: at most one live claim per load, even if app code is wrong.
        Index("uq_claims_one_active_per_load", "load_id", unique=True,
              postgresql_where=text(f"status IN ('{ClaimStatus.CLAIMED.value}','{ClaimStatus.COMPLETED.value}')")),
    )


class PaymentModel(Base):
    __tablename__ = "payments"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), **ID_PK_DATA)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(NUMERIC(precision=19, scale=4), default=Decimal("0.0000"), nullable=False)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    gateway_reference: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
    created_at: Mapped[datetime] = ts(server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"status IN ('{PaymentStatus.PENDING.value}','{PaymentStatus.AUTHORIZED.value}','{PaymentStatus.CAPTURED.value}','{PaymentStatus.REFUNDED.value}','{PaymentStatus.FAILED.value}')", name="status_valid"),
        CheckConstraint("amount_cents > 0", name="amount_positive"),
    )


class EscrowLedgerModel(Base):
    """Append-only. Never UPDATE or DELETE rows; correct mistakes with a new entry."""
    __tablename__ = "escrow_ledger"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.id"), index=True)
    payment_id: Mapped[Optional[str]] = mapped_column(ForeignKey("payments.id"))
    entry_type: Mapped[str] = mapped_column(String(20))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    created_at: Mapped[datetime] = ts(server_default=func.now())

    __table_args__ = (
        CheckConstraint("entry_type IN ('authorize','capture','fee','payout','refund')", name="entry_type_valid"),
        CheckConstraint("amount_cents > 0", name="amount_positive"),
    )


class OutboxModel(Base):
    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    aggregate_id: Mapped[str] = mapped_column(UUID(as_uuid=False), index=True)
    event_type: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(12), server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime] = ts(server_default=func.now())
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = ts(server_default=func.now())
    processed_at: Mapped[Optional[datetime]] = ts(nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('pending','processing','done','dead')", name="status_valid"),
        # Worker polls: SELECT ... WHERE status='pending' AND next_attempt_at <= now() FOR UPDATE SKIP LOCKED
        Index("ix_outbox_due", "next_attempt_at", postgresql_where=text("status = 'pending'")),
    )


class IdempotencyKeyModel(Base):
    __tablename__ = "idempotency_keys"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    carrier_id: Mapped[str] = mapped_column(ForeignKey("carriers.id"))
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[Optional[int]] = mapped_column(Integer)
    response_body: Mapped[Optional[dict]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = ts(server_default=func.now())
