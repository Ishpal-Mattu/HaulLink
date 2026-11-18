import json
import uuid

import httpx

# =============================================================== SETTINGS
BASE_URL = "http://localhost:8000"
PASSWORD = "Passw0rd!123"            # 8-128 characters

# A random ending makes the emails new on every run (an email can only be used once)
# RUN_ID = 0101
# shipper-0101@example.com
# carrier-0101@example.com
# carrier2-0101@example.com
RUN_ID = uuid.uuid4().hex[:6]
SHIPPER = {"name": "Maple Freight", "email": f"shipper-{RUN_ID}@example.com", "password": PASSWORD}
CARRIER = {"name": "Fast Trucks", "email": f"carrier-{RUN_ID}@example.com", "password": PASSWORD}
CARRIER_2 = {"name": "Slow Trucks", "email": f"carrier2-{RUN_ID}@example.com", "password": PASSWORD}

# The load the shipper posts
LOAD = {
    "title": "Furniture to Toronto",
    "description": "12 pallets of office chairs",
    "weightKg": 1800,
    "equipmentType": "dry_van",      # dry_van, reefer, flatbed, step_deck, box_truck
    "palletCount": 12,
    "instructions": "Call 30 minutes before arrival",
    "pickup": {
        "address": "100 Rue Sherbrooke O", "city": "Montreal", "region": "QC",
        "postalCode": "H3A 0G4", "country": "CA",
        "contactName": "Marie Tremblay", "contactPhone": "514-555-0100",
    },
    "delivery": {
        "address": "200 King St W", "city": "Toronto", "region": "ON",
        "postalCode": "M5H 3T4", "country": "CA",
        "contactName": "John Smith", "contactPhone": "416-555-0200",
    },
    # Times need a time zone. The delivery must end after the pickup
    "pickupWindowStart": "2026-12-01T08:00:00-05:00",
    "pickupWindowEnd": "2026-12-01T12:00:00-05:00",
    "deliveryWindowStart": "2026-12-02T08:00:00-05:00",
    "deliveryWindowEnd": "2026-12-02T17:00:00-05:00",
    "totalPrice": "600.00",          # text, not a float, so money is exact
    "currency": "CAD",               # CAD or USD
}

IDEMPOTENCY_KEY = f"claim-{RUN_ID}"  # the same key twice = "this is a retry"

PAUSE = True


# ================================ helpers ================================
client = httpx.Client(base_url=BASE_URL, headers={"Accept": "application/json"})


def bearer(token: str) -> dict:
    """The header that proves who you are: Authorization: Bearer <token>."""
    return {"Authorization": f"Bearer {token}"}


def show(title: str, response: httpx.Response) -> dict:
    """Print one request and its answer, then return the JSON body."""
    print(f"\n=== {title}")
    print(f"{response.request.method} {response.request.url.path}"
          f"{'?' + response.request.url.query.decode() if response.request.url.query else ''}"
          f"  ->  {response.status_code}")
    body = response.json() if response.content else None
    print(json.dumps(body, indent=2))
    if PAUSE:
        input("press Enter for the next request...")
    return body


# ========================================================
# GET /health
# Response 200: {"status": "ok"}
show("Health check", client.get("/health"))


# ===================1. accounts==================================== 
# POST /auth/register/{role}      role : shipper or carrier
# Response 201: {"id": "4f1c...-uuid", "role": "shipper"}
shipper = show("Register a shipper", client.post("/auth/register/shipper", json=SHIPPER))

# Response 201: {"id": "9b2e...-uuid", "role": "carrier"}
carrier = show("Register a carrier", client.post("/auth/register/carrier", json=CARRIER))
carrier_2 = show("Register a second carrier", client.post("/auth/register/carrier", json=CARRIER_2))

# POST /auth/login
# Response 200: {"accessToken": "eyJhbGciOiJSUzI1NiIs...", "tokenType": "bearer"}
# The token is a JWT
login = {"email": SHIPPER["email"], "password": SHIPPER["password"]}
shipper_token = show("Shipper logs in", client.post("/auth/login", json=login))["accessToken"]

login = {"email": CARRIER["email"], "password": CARRIER["password"]}
carrier_token = show("Carrier logs in", client.post("/auth/login", json=login))["accessToken"]

login = {"email": CARRIER_2["email"], "password": CARRIER_2["password"]}
carrier_2_token = show("Second carrier logs in", client.post("/auth/login", json=login))["accessToken"]


# =========================2. loads=============================== 
# POST /loads                      shippers only
# Response 201 (the full load, because you are its shipper):
# {"id": "c7d1...", "title": "Furniture to Toronto", "description": "12 pallets of office chairs",
#  "weightKg": 1800.0, "equipmentType": "dry_van", "palletCount": 12, "status": "open",
#  "totalPrice": "600.00", "currency": "CAD",
#  "pickupWindow": {"start": "2026-12-01T08:00:00-05:00", "end": "2026-12-01T12:00:00-05:00"},
#  "deliveryWindow": {"start": "2026-12-02T08:00:00-05:00", "end": "2026-12-02T17:00:00-05:00"},
#  "createdAt": "2026-11-18T22:10:00.123456+00:00",
#  "shipperId": "4f1c...", "claimedByCarrierId": null, "instructions": "Call 30 minutes before arrival",
#  "pickup": {"address": "100 Rue Sherbrooke O", "city": "Montreal", "region": "QC",
#             "postalCode": "H3A 0G4", "country": "CA",
#             "contactName": "Marie Tremblay", "contactPhone": "514-555-0100"},
#  "delivery": {...same fields...}}
# (Later GETs show the same times in UTC: 08:00-05:00 comes back as 13:00+00:00.)
load = show("Shipper posts a load", client.post("/loads", json=LOAD, headers=bearer(shipper_token)))
load_id = load["id"]

# GET /loads?equipmentType=&limit=&offset=     any logged-in user
# Response 200: a list of OPEN loads in PUBLIC form (city only: no street, contacts or shipperId)
# [{"id": "c7d1...", "title": "Furniture to Toronto", ..., "status": "open",
#   "totalPrice": "600.00", "currency": "CAD", "pickupWindow": {...}, "deliveryWindow": {...},
#   "createdAt": "...",
#   "pickup": {"city": "Montreal", "region": "QC", "country": "CA"},
#   "delivery": {"city": "Toronto", "region": "ON", "country": "CA"}},
#  ...]
open_loads = show("Carrier browses open dry vans",client.get("/loads", params={"equipmentType": "dry_van", "limit": 5},headers=bearer(carrier_token)))

# GET /loads/{load_id}
# Response 200 for the carrier (not on the load yet): the PUBLIC form, like above.
show("Carrier opens the load", client.get(f"/loads/{load_id}", headers=bearer(carrier_token)))

# Response 200 for the shipper who owns it: the FULL form, like the POST /loads response.
show("Shipper opens the load", client.get(f"/loads/{load_id}", headers=bearer(shipper_token)))

# GET /shippers/{shipper_id}/loads           only your own (403 for someone else's)
# Response 200: a list of FULL loads, any status: [{"id": "c7d1...", ..., "shipperId": "4f1c..."}]
show("Shipper lists their loads",
     client.get(f"/shippers/{shipper['id']}/loads", headers=bearer(shipper_token)))


# ======================3. claiming (the race)================================== 
# POST /loads/{load_id}/claims     carriers only, optional Idempotency-Key header
# Response 201 (new claim; the carrier sees the money):
# {"id": "e5a9...", "loadId": "c7d1...", "status": "claimed",
#  "claimedAt": "2026-11-18T22:10:01.456+00:00", "completedAt": null,
#  "carrierId": "9b2e...", "totalPrice": "600.00", "fee": "75.00", "payout": "525.00",
#  "currency": "CAD"}
claim_headers = {**bearer(carrier_token), "Idempotency-Key": IDEMPOTENCY_KEY}
claim = show("Carrier claims the load", client.post(f"/loads/{load_id}/claims", headers=claim_headers))

# Same request, same Idempotency-Key (a double click or a retry)
# Response 200 (not 201): the SAME claim as above, same "id". No second claim is made.
show("Same carrier retries (same key)", client.post(f"/loads/{load_id}/claims", headers=claim_headers))

# Another carrier is too late
# Response 409: {"error": {"code": "LOAD_ALREADY_CLAIMED", "message": "This load is no longer available."}}
show("Second carrier is too late",
     client.post(f"/loads/{load_id}/claims", headers=bearer(carrier_2_token)))

# GET /loads/{load_id}/claim       the shipper or the carrier on the load
# Response 200 for the carrier: the claim WITH money (like the 201 above)
show("Carrier views the claim", client.get(f"/loads/{load_id}/claim", headers=bearer(carrier_token)))

# Response 200 for the shipper: the claim WITHOUT money
# {"id": "e5a9...", "loadId": "c7d1...", "status": "claimed", "claimedAt": "...", "completedAt": null}
show("Shipper views the claim", client.get(f"/loads/{load_id}/claim", headers=bearer(shipper_token)))


# ===================4. pick up and deliver===================================== 
# POST /loads/{load_id}/claims/pickup        the carrier on the load
# Response 200: the FULL load with "status": "picked_up" and "claimedByCarrierId": "9b2e..."
show("Carrier picks up", client.post(f"/loads/{load_id}/claims/pickup", headers=bearer(carrier_token)))

# POST /loads/{load_id}/claims/deliver       the carrier on the load
# Response 200: the FULL load with "status": "delivered". The carrier is paid $525.00 (once).
show("Carrier delivers", client.post(f"/loads/{load_id}/claims/deliver", headers=bearer(carrier_token)))

# Delivering twice is refused, so the carrier can't be paid twice
# Response 409: {"error": {"code": "INVALID_STATE_TRANSITION", "message": "Only picked-up loads can be delivered."}}
show("Carrier delivers again", client.post(f"/loads/{load_id}/claims/deliver", headers=bearer(carrier_token)))

# GET /carriers/{carrier_id}/claims          only your own
# Response 200: [{"id": "e5a9...", "loadId": "c7d1...", "status": "completed",
#                 "claimedAt": "...", "completedAt": "2026-11-18T22:10:03+00:00",
#                 "carrierId": "9b2e...", "totalPrice": "600.00", "fee": "75.00",
#                 "payout": "525.00", "currency": "CAD"}]
show("Carrier lists their claims",
     client.get(f"/carriers/{carrier['id']}/claims", headers=bearer(carrier_token)))


# =====================5. cancel=================================== 
second_load = client.post("/loads", json={**LOAD, "title": "Second load"},
                          headers=bearer(shipper_token)).json()

# POST /loads/{load_id}/cancel     the shipper (open or claimed load) or the carrier (claimed load)
# Response 200: the FULL load with "status": "canceled"
show("Shipper cancels a second load",
     client.post(f"/loads/{second_load['id']}/cancel", headers=bearer(shipper_token)))


# ===================== 6. errors===================================
# No token at all
# Response 401: {"error": {"code": "UNAUTHENTICATED", "message": "Missing token. Log in first."}}
show("No token", client.get("/loads"))

# Right person, wrong role (a carrier can't post loads)
# Response 403: {"error": {"code": "FORBIDDEN", "message": "You are not allowed to perform this action."}}
show("Carrier tries to post a load", client.post("/loads", json=LOAD, headers=bearer(carrier_token)))

# Someone else's list
# Response 403: {"error": {"code": "FORBIDDEN", "message": "You are not allowed to perform this action."}}
show("Carrier 2 reads carrier 1's claims",
     client.get(f"/carriers/{carrier['id']}/claims", headers=bearer(carrier_2_token)))

# Extra field the client is not allowed to set
# Response 422 (FastAPI's own validation format):
# {"detail": [{"type": "extra_forbidden", "loc": ["body", "status"],
#              "msg": "Extra inputs are not permitted", "input": "delivered"}]}
show("Shipper tries to set the status",
     client.post("/loads", json={**LOAD, "status": "delivered"}, headers=bearer(shipper_token)))

# Wrong password (same answer as an unknown email, so nobody can guess which emails exist)
# Response 401: {"error": {"code": "INVALID_CREDENTIALS", "message": "Invalid email or password."}}
show("Wrong password",
     client.post("/auth/login", json={"email": SHIPPER["email"], "password": "wrong-password"}))

# A load that doesn't exist
# Response 404: {"error": {"code": "LOAD_NOT_FOUND", "message": "Load not found."}}
show("Unknown load", client.get(f"/loads/{uuid.uuid4()}", headers=bearer(carrier_token)))


# ===================== 7. log out===================================
# POST /auth/logout
# Response 204, no body (prints null). (A JSON client logs out by throwing its token away;
# for a browser, this deletes the login cookie.)
show("Log out", client.post("/auth/logout", headers=bearer(carrier_token)))
