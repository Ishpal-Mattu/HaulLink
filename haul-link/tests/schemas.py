"""The API contract, written as JSON Schemas (draft 2020-12).

A conformance test sends a request and checks that the response matches one of these
schemas exactly: the right fields, the right types, and NO extra fields
("additionalProperties": false). Extra fields would mean the API leaks data,
for example a street address in the public listing.
"""
from __future__ import annotations

UUID = {"type": "string",
        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"}
MONEY = {"type": "string", "pattern": r"^\d+\.\d{2}$"}          # "600.00", never a float
DATETIME = {"type": "string", "format": "date-time"}
CURRENCY = {"enum": ["CAD", "USD"]}
EQUIPMENT = {"enum": ["dry_van", "reefer", "flatbed", "step_deck", "box_truck"]}
LOAD_STATUS = {"enum": ["open", "on_hold", "claimed", "picked_up", "delivered", "canceled"]}
CLAIM_STATUS = {"enum": ["claimed", "completed", "canceled", "payment_failed"]}


def obj(required: dict, optional: dict | None = None) -> dict:
    """An object with exactly these fields: `required` must be there, `optional` may be."""
    return {"type": "object", "properties": {**required, **(optional or {})},
            "required": list(required), "additionalProperties": False}


WINDOW = obj({"start": DATETIME, "end": DATETIME})

# ------------------------------------------------------------------ errors
ERROR = obj({"error": obj({"code": {"type": "string"}, "message": {"type": "string"}})})

# FastAPI's own 422 shape when the body does not match (unknown field, wrong type, ...)
REQUEST_VALIDATION_ERROR = obj({"detail": {
    "type": "array", "minItems": 1,
    "items": {"type": "object", "required": ["loc", "msg", "type"]},
}})

# -------------------------------------------------------------------- auth
REGISTERED = obj({"id": UUID, "role": {"enum": ["shipper", "carrier"]}})

TOKEN = obj({
    # a JWT: three base64url parts joined by dots (header.payload.signature)
    "accessToken": {"type": "string", "pattern": r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$"},
    "tokenType": {"const": "bearer"},
})

# What is inside the token (the payload part)
TOKEN_CLAIMS = obj({
    "iss": {"const": "haullink"}, "aud": {"const": "haullink-api"},
    "sub": UUID, "role": {"enum": ["shipper", "carrier"]},
    "iat": {"type": "integer"}, "exp": {"type": "integer"},
})

# ------------------------------------------------------------------- loads
CITY_ONLY = obj({"city": {"type": "string"}, "region": {"type": "string"},
                 "country": {"type": "string", "minLength": 2, "maxLength": 2}})

FULL_LOCATION = obj({"address": {"type": "string"}, "city": {"type": "string"},
                     "region": {"type": "string"}, "postalCode": {"type": "string"},
                     "country": {"type": "string", "minLength": 2, "maxLength": 2},
                     "contactName": {"type": "string"}, "contactPhone": {"type": "string"}})

_LOAD_COMMON = {
    "id": UUID, "title": {"type": "string"}, "description": {"type": "string"},
    "weightKg": {"type": "number", "exclusiveMinimum": 0}, "equipmentType": EQUIPMENT,
    "palletCount": {"type": ["integer", "null"]}, "status": LOAD_STATUS,
    "totalPrice": MONEY, "currency": CURRENCY,
    "pickupWindow": WINDOW, "deliveryWindow": WINDOW, "createdAt": DATETIME,
}

# What ANY logged-in user sees for an open load: city only, no address, no phone, no owner.
LOAD_PUBLIC = obj({**_LOAD_COMMON, "pickup": CITY_ONLY, "delivery": CITY_ONLY})

# What the load's shipper (or the carrier who claimed it) sees.
LOAD_FULL = obj({**_LOAD_COMMON, "pickup": FULL_LOCATION, "delivery": FULL_LOCATION,
                 "shipperId": UUID, "claimedByCarrierId": {"anyOf": [UUID, {"type": "null"}]},
                 "instructions": {"type": ["string", "null"]}})

LOAD_PUBLIC_LIST = {"type": "array", "items": LOAD_PUBLIC}
LOAD_FULL_LIST = {"type": "array", "items": LOAD_FULL}

# ------------------------------------------------------------------ claims
_CLAIM_COMMON = {"id": UUID, "loadId": UUID, "status": CLAIM_STATUS, "claimedAt": DATETIME,
                 "completedAt": {"anyOf": [DATETIME, {"type": "null"}]}}

# The carrier who owns the claim also sees the money split.
CLAIM_WITH_REVENUE = obj({**_CLAIM_COMMON, "carrierId": UUID, "totalPrice": MONEY,
                          "fee": MONEY, "payout": MONEY, "currency": CURRENCY})

# The shipper sees the claim, but not the carrier's payout.
CLAIM_PUBLIC = obj(_CLAIM_COMMON)

CLAIM_WITH_REVENUE_LIST = {"type": "array", "items": CLAIM_WITH_REVENUE}

ALL_SCHEMAS = [ERROR, REQUEST_VALIDATION_ERROR, REGISTERED, TOKEN, TOKEN_CLAIMS, LOAD_PUBLIC,
               LOAD_FULL, LOAD_PUBLIC_LIST, LOAD_FULL_LIST, CLAIM_WITH_REVENUE, CLAIM_PUBLIC,
               CLAIM_WITH_REVENUE_LIST]
