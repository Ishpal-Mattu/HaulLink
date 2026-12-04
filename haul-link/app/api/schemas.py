"""The shapes of the request bodies, The app checks every request against this.

extra="forbid": unknown fields are refused

The response JSON is built in haul_link_service (load_dto / claim_dto). The response
models at the bottom only describe it in /openapi.json."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional, Union

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.domains.enums import ClaimStatus, Currency, EquipmentType, LoadStatus, Role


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


# ---------------- response shapes (used only to describe the API in /openapi.json) ----------------
class ResponseModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class HealthResponse(ResponseModel):
    status: str = Field(examples=["ok"])


class RegisterResponse(ResponseModel):
    id: str
    role: Role


class TokenResponse(ResponseModel):
    access_token: str
    token_type: str = Field(examples=["bearer"])


class TimeWindowOut(ResponseModel):
    start: datetime
    end: datetime
    tz: str = Field(examples=["America/Toronto"])


class PublicPlace(ResponseModel):
    city: str
    region: str
    country: str


class FullPlace(PublicPlace):
    address: str
    postal_code: str
    contact_name: str
    contact_phone: str


class PublicLoad(ResponseModel):
    """What any logged-in user sees for an open load: city level only."""
    id: str
    title: str
    description: str
    weight_kg: float
    equipment_type: EquipmentType
    pallet_count: Optional[int] = None
    status: LoadStatus
    total_price: str = Field(examples=["600.00"])
    currency: Currency
    pickup_window: TimeWindowOut
    delivery_window: TimeWindowOut
    created_at: datetime
    pickup: PublicPlace
    delivery: PublicPlace


class FullLoad(PublicLoad):
    """What the shipper who posted the load and the carrier who claimed it see."""
    shipper_id: str
    claimed_by_carrier_id: Optional[str] = None
    claimed_by_carrier_name: Optional[str] = Field(default=None, description="Only on GET /loads/{load_id}")
    instructions: Optional[str] = None
    pickup: FullPlace
    delivery: FullPlace


class ClaimResponse(ResponseModel):
    """The money fields are only sent to the carrier."""
    id: str
    load_id: str
    status: ClaimStatus
    claimed_at: datetime
    completed_at: Optional[datetime] = None
    carrier_id: Optional[str] = None
    total_price: Optional[str] = Field(default=None, examples=["600.00"])
    fee: Optional[str] = Field(default=None, examples=["75.00"])
    payout: Optional[str] = Field(default=None, examples=["525.00"])
    currency: Optional[Currency] = None


class CarrierClaimResponse(ClaimResponse):
    load_title: str
    load_status: LoadStatus


class OnboardingResponse(ResponseModel):
    onboarding_url: str


class CarrierAccountResponse(ResponseModel):
    id: str
    name: str
    onboarded: bool
    balance: str = Field(examples=["525.00"])
    currency: str = Field(examples=["CAD"])


class ErrorDetail(ResponseModel):
    code: str = Field(examples=["LOAD_ALREADY_CLAIMED"])
    message: str


class ErrorResponse(ResponseModel):
    error: ErrorDetail


class SchemaErrorResponse(ResponseModel):
    """FastAPI's answer when the body or URL does not match the schema."""
    detail: list[dict]


ERROR_CODES = {
    401: "UNAUTHENTICATED (no token, or a bad or expired one), INVALID_CREDENTIALS",
    402: "PAYMENT_FAILED",
    403: "FORBIDDEN (wrong role, or not your account), ONBOARDING_REQUIRED",
    404: "LOAD_NOT_FOUND, CLAIM_NOT_FOUND",
    409: "LOAD_ALREADY_CLAIMED, INVALID_STATE_TRANSITION, EMAIL_ALREADY_REGISTERED",
    422: "VALIDATION_ERROR, IDEMPOTENCY_KEY_REUSED. A body that does not match the schema "
         "gets FastAPI's {\"detail\": [...]} list instead.",
}


def errors(*statuses: int) -> dict:
    """The error responses a route can give, for the docs."""
    return {status: {"model": Union[ErrorResponse, SchemaErrorResponse] if status == 422 else ErrorResponse,
                     "description": ERROR_CODES[status]} for status in statuses}
