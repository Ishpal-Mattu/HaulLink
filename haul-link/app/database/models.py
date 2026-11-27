"""SQLAlchemy table definitions (persistence only, no business rules).

Repositories translate between these rows and the dataclasses in app.domains.
All money columns are NUMERIC(19,4) dollars; the domain keeps them at 2 decimals.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Optional

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer,
    Numeric, String, Text, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.domains.enums import ClaimStatus, Currency, EquipmentType, LoadStatus, PaymentStatus


class Base(DeclarativeBase):
    pass


ID_PK_DATA = dict(primary_key=True, server_default=text("gen_random_uuid()"))
ZERO = Decimal("0.0000")


def ts(**kw):
    return mapped_column(DateTime(timezone=True), **kw)


def money(**kw):
    return mapped_column(Numeric(precision=19, scale=4), nullable=False, **kw)


def sql_in(enum_cls: type[Enum], exclude: tuple = ()) -> str:
    """'a','b','c' built from enum values, for CHECK constraints."""
    return ",".join(f"'{m.value}'" for m in enum_cls if m not in exclude)


class HaulLinkBankModel(Base):
    __tablename__ = "haul_link_bank"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), **ID_PK_DATA)
    name: Mapped[str] = mapped_column(String(200))
    account_number: Mapped[str] = mapped_column(String(20))
    routing_number: Mapped[str] = mapped_column(String(9))
    balance: Mapped[Decimal] = money(default=ZERO, server_default="0")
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
    password_hash: Mapped[str] = mapped_column(String(255))
    balance: Mapped[Decimal] = money(default=ZERO, server_default="0")
    created_at: Mapped[datetime] = ts(server_default=func.now())

    __table_args__ = (
        CheckConstraint("balance >= 0", name="balance_nonnegative"),
    )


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
    pickup_window_tz: Mapped[str] = mapped_column(String(64), default="UTC")

    delivery_address: Mapped[str] = mapped_column(String(300))
    delivery_city: Mapped[str] = mapped_column(String(100))
    delivery_region: Mapped[str] = mapped_column(String(100))
    delivery_postal_code: Mapped[str] = mapped_column(String(20))
    delivery_country: Mapped[str] = mapped_column(String(2))
    delivery_contact_name: Mapped[str] = mapped_column(String(200))
    delivery_contact_phone: Mapped[str] = mapped_column(String(40))
    delivery_window_start: Mapped[datetime] = ts()
    delivery_window_end: Mapped[datetime] = ts()
    delivery_window_tz: Mapped[str] = mapped_column(String(64), default="UTC")

    price: Mapped[Decimal] = money(default=ZERO)
    currency: Mapped[str] = mapped_column(String(3))

    status: Mapped[str] = mapped_column(String(20), server_default=LoadStatus.OPEN.value)
    created_at: Mapped[datetime] = ts(server_default=func.now())
    updated_at: Mapped[datetime] = ts(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(f"status IN ({sql_in(LoadStatus)})", name="status_valid"),
        CheckConstraint(f"equipment_needed IN ({sql_in(EquipmentType)})", name="equipment_valid"),
        CheckConstraint(f"currency IN ({sql_in(Currency)})", name="currency_valid"),
        CheckConstraint("price > 0", name="price_positive"),
        CheckConstraint("weight_kg > 0", name="weight_positive"),
        CheckConstraint("pallet_count IS NULL OR pallet_count > 0", name="pallets_positive"),
        CheckConstraint("pickup_window_end > pickup_window_start", name="pickup_window_order"),
        CheckConstraint("delivery_window_end > delivery_window_start", name="delivery_window_order"),
        CheckConstraint("delivery_window_end > pickup_window_end", name="delivery_after_pickup"),
        CheckConstraint("delivery_window_start > pickup_window_start", name="delivery_after_pickup_start"),
        CheckConstraint(
            f"(status = '{LoadStatus.OPEN.value}' AND claimed_by_carrier_id IS NULL) OR "
            f"(status NOT IN ('{LoadStatus.OPEN.value}', '{LoadStatus.CANCELED.value}') "
            f"AND claimed_by_carrier_id IS NOT NULL) OR "
            f"(status = '{LoadStatus.CANCELED.value}')",
            name="claimed_by_matches_status",
        ),
        # Fast listing of the marketplace: open loads, filtered by equipment.
        Index("ix_loads_open_listing", "equipment_needed", "created_at",
              postgresql_where=text(f"status = '{LoadStatus.OPEN.value}'")),
    )


class ClaimModel(Base):
    __tablename__ = "claims"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), **ID_PK_DATA)
    load_id: Mapped[str] = mapped_column(ForeignKey("loads.id"), index=True)
    carrier_id: Mapped[str] = mapped_column(ForeignKey("carriers.id"), index=True)

    total_revenue: Mapped[Decimal] = money(default=ZERO)
    fee: Mapped[Decimal] = money(default=ZERO)
    payout: Mapped[Decimal] = money(default=ZERO)
    currency: Mapped[str] = mapped_column(String(3))

    status: Mapped[str] = mapped_column(String(20), server_default=ClaimStatus.CLAIMED.value)
    claimed_at: Mapped[datetime] = ts(server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = ts(nullable=True)

    __table_args__ = (
        CheckConstraint(f"status IN ({sql_in(ClaimStatus)})", name="status_valid"),
        CheckConstraint(f"currency IN ({sql_in(Currency)})", name="currency_valid"),
        CheckConstraint("fee >= 0 AND payout >= 0", name="amounts_nonnegative"),
        CheckConstraint("fee + payout = total_revenue", name="split_adds_up"),
        # Second line of defense: at most one live claim per load, even if app code is wrong.
        Index("uq_claims_one_active_per_load", "load_id", unique=True,
              postgresql_where=text(
                  f"status IN ('{ClaimStatus.CLAIMED.value}','{ClaimStatus.COMPLETED.value}')")),
    )


class PaymentModel(Base):
    __tablename__ = "payments"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), **ID_PK_DATA)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.id"), index=True)
    amount: Mapped[Decimal] = money(default=ZERO)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(20), server_default=PaymentStatus.PENDING.value)
    gateway_reference: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
    created_at: Mapped[datetime] = ts(server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"status IN ({sql_in(PaymentStatus)})", name="status_valid"),
        CheckConstraint(f"currency IN ({sql_in(Currency)})", name="currency_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
    )


class EscrowLedgerModel(Base):
    """Append-only. Never UPDATE or DELETE rows; correct mistakes with a new entry."""
    __tablename__ = "escrow_ledger"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.id"), index=True)
    payment_id: Mapped[Optional[str]] = mapped_column(ForeignKey("payments.id"))
    entry_type: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = money(default=ZERO)
    currency: Mapped[str] = mapped_column(String(3))
    created_at: Mapped[datetime] = ts(server_default=func.now())

    __table_args__ = (
        CheckConstraint("entry_type IN ('authorize','capture','fee','payout','refund')", name="entry_type_valid"),
        CheckConstraint(f"currency IN ({sql_in(Currency)})", name="currency_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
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
    """Scoped per carrier: the same key string from two carriers never collides."""
    __tablename__ = "idempotency_keys"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    carrier_id: Mapped[str] = mapped_column(ForeignKey("carriers.id"), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[Optional[int]] = mapped_column(Integer)
    response_body: Mapped[Optional[dict]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = ts(server_default=func.now())
