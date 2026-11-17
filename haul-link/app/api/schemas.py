"""Request/response shapes. Requests forbid unknown fields (no mass assignment: a client
cannot send shipperId, status, fee, payout, ...). Responses are built field by field."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.domains.enums import Currency, EquipmentType
from app.domains.models import Claim, Load
from app.services.claim_service import ClaimView
from app.services.load_service import LoadView, NewLoad, NewLocation


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class RegisterRequest(CamelModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(CamelModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=128)


class LocationIn(CamelModel):
    address: str = Field(min_length=1, max_length=300)
    city: str = Field(min_length=1, max_length=100)
    region: str = Field(min_length=1, max_length=100)
    postal_code: str = Field(min_length=1, max_length=20)
    country: str = Field(min_length=2, max_length=2)
    contact_name: str = Field(min_length=1, max_length=200)
    contact_phone: str = Field(min_length=3, max_length=40)


class NewLoadRequest(CamelModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=5000)
    weight_kg: float = Field(gt=0, le=100_000)
    equipment_type: EquipmentType
    pallet_count: Optional[int] = Field(default=None, gt=0, le=1000)
    instructions: Optional[str] = Field(default=None, max_length=5000)
    pickup: LocationIn
    delivery: LocationIn
    pickup_window_start: datetime
    pickup_window_end: datetime
    delivery_window_start: datetime
    delivery_window_end: datetime
    total_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    currency: Currency

    def to_service(self) -> NewLoad:
        loc = lambda l: NewLocation(l.address, l.city, l.region, l.postal_code, l.country,
                                    l.contact_name, l.contact_phone)
        return NewLoad(
            title=self.title, description=self.description, weight_kg=self.weight_kg,
            equipment_needed=self.equipment_type, pickup=loc(self.pickup), delivery=loc(self.delivery),
            pickup_window_start=self.pickup_window_start, pickup_window_end=self.pickup_window_end,
            delivery_window_start=self.delivery_window_start, delivery_window_end=self.delivery_window_end,
            price=self.total_price, currency=self.currency.value,
            pallet_count=self.pallet_count, instructions=self.instructions)


def _money(m) -> str:
    return f"{m.amount:.2f}"


def _window(w) -> dict:
    return {"start": w.start.isoformat(), "end": w.end.isoformat()}


def load_out(view: LoadView) -> dict:
    l: Load = view.load
    base = {
        "id": l.id, "title": l.title, "description": l.description, "weightKg": l.weight_kg,
        "equipmentType": l.equipment_needed.value, "palletCount": l.pallet_count,
        "status": l.status.value, "totalPrice": _money(l.price), "currency": l.price.currency,
        "pickupWindow": _window(l.pickup_window), "deliveryWindow": _window(l.delivery_window),
        "createdAt": l.created_at.isoformat(),
    }
    if not view.full:       # public listing: city level only, no street address, contacts or owner id
        base["pickup"] = {"city": l.pickup.city, "region": l.pickup.region, "country": l.pickup.country}
        base["delivery"] = {"city": l.delivery.city, "region": l.delivery.region, "country": l.delivery.country}
        return base
    loc = lambda x: {"address": x.address, "city": x.city, "region": x.region, "postalCode": x.postal_code,
                     "country": x.country, "contactName": x.contact.name, "contactPhone": x.contact.phone}
    base.update({"shipperId": l.shipper_id, "claimedByCarrierId": l.claimed_by_carrier_id,
                 "instructions": l.instructions, "pickup": loc(l.pickup), "delivery": loc(l.delivery)})
    return base


def claim_out(view: ClaimView) -> dict:
    c: Claim = view.claim
    out = {"id": c.id, "loadId": c.load_id, "status": c.status.value,
           "claimedAt": c.claimed_at.isoformat(),
           "completedAt": c.completed_at.isoformat() if c.completed_at else None}
    if view.include_revenue:     # owning carrier only
        out.update({"carrierId": c.carrier_id, "totalPrice": _money(c.revenue.total),
                    "fee": _money(c.revenue.fee), "payout": _money(c.revenue.payout),
                    "currency": c.revenue.total.currency})
    return out
