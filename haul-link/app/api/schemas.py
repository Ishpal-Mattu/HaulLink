"""The shapes of the request bodies. FastAPI checks every request against them (422 if wrong).

extra="forbid": unknown fields are refused, so a client cannot sneak in shipperId, status,
fee, payout, ... (mass assignment). The JSON we send BACK is built in
app/services/haul_link_service.py (load_dto / claim_dto)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.domains.enums import Currency, EquipmentType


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
