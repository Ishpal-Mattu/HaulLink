"""Conformance tests: does every response match the API contract (tests/schemas.py)?

Each test sends a real HTTP request to the running app, checks the status code, and
checks the JSON body against a JSON Schema with Draft202012Validator.

Run (app must be running):   pytest -v tests/test_conformance.py
"""
import base64
import datetime
import json
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jsonschema import Draft202012Validator

import schemas
from helpers import check_schema, load_body, post_load, PASSWORD


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


# ===================================================================== 0. the schemas
@pytest.mark.parametrize("schema", schemas.ALL_SCHEMAS)
def test_every_schema_is_a_valid_2020_12_schema(schema):
    Draft202012Validator.check_schema(schema)


def test_health(api):
    r = api.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


# ===================================================================== 1. accounts
def test_register_returns_id_and_role(api):
    email = f"acme-{uuid.uuid4().hex[:10]}@example.com"
    r = api.post("/auth/register/shipper", json={"name": "Acme", "email": email, "password": PASSWORD})
    assert r.status_code == 201
    check_schema(schemas.REGISTERED, r.json())
    assert r.json()["role"] == "shipper"


def test_register_same_email_twice_is_409(api, shipper):
    r = api.post("/auth/register/shipper", json={"name": "Again", "email": shipper.email,
                                                 "password": PASSWORD})
    assert r.status_code == 409
    check_schema(schemas.ERROR, r.json())
    assert r.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"


def test_register_cannot_pick_extra_fields(api):
    """No mass assignment: the role comes from the URL, a "role" field in the body is refused."""
    r = api.post("/auth/register/carrier", json={"name": "Sneaky", "email": "sneaky@example.com",
                                                 "password": PASSWORD, "role": "admin"})
    assert r.status_code == 422
    check_schema(schemas.REQUEST_VALIDATION_ERROR, r.json())


def test_login_returns_a_jwt(api, carrier):
    r = api.post("/auth/login", json={"email": carrier.email, "password": PASSWORD})
    assert r.status_code == 200
    check_schema(schemas.TOKEN, r.json())


def test_anyone_can_read_the_token_payload(carrier):
    """A JWT is signed, NOT encrypted: we can read it without any key (the "postcard" rule)."""
    claims = jwt.decode(carrier.token, options={"verify_signature": False})
    check_schema(schemas.TOKEN_CLAIMS, claims)
    assert claims["sub"] == carrier.id
    assert claims["role"] == "carrier"
    assert claims["exp"] > claims["iat"]


def test_login_with_wrong_password_is_401(api, carrier):
    r = api.post("/auth/login", json={"email": carrier.email, "password": "wrong-password"})
    assert r.status_code == 401
    check_schema(schemas.ERROR, r.json())
    assert r.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_login_with_unknown_email_gives_the_same_error(api):
    """Same message for "no such email" and "wrong password": an attacker cannot tell
    which emails have accounts."""
    r = api.post("/auth/login", json={"email": "nobody@example.com", "password": "whatever-123"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "INVALID_CREDENTIALS"


# ===================================================================== 2. tokens at the door
def test_no_token_is_401(api):
    r = api.get("/loads")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"
    check_schema(schemas.ERROR, r.json())
    assert r.json()["error"]["code"] == "UNAUTHENTICATED"


def test_tampered_token_is_401(api, carrier):
    """Attack A from the JWT demo: change the payload (carrier -> shipper), keep the old signature."""
    header, payload, signature = carrier.token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
    claims["role"] = "shipper"
    forged = f"{header}.{b64url(json.dumps(claims).encode())}.{signature}"
    r = api.post("/loads", json=load_body(), headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401
    check_schema(schemas.ERROR, r.json())


def test_unsigned_alg_none_token_is_401(api, carrier):
    """Attack B from the JWT demo: a token whose header says alg=none (no signature at all)."""
    claims = jwt.decode(carrier.token, options={"verify_signature": False})
    none_token = jwt.encode(claims, key=None, algorithm="none")
    r = api.get("/loads", headers={"Authorization": f"Bearer {none_token}"})
    assert r.status_code == 401


def test_token_signed_with_someone_elses_key_is_401(api, carrier):
    """An attacker makes their own key pair and signs a token. Our PUBLIC key says no."""
    attacker_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = attacker_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption())
    now = datetime.datetime.now(datetime.timezone.utc)
    fake = jwt.encode({"iss": "haullink", "aud": "haullink-api", "sub": carrier.id, "role": "shipper",
                       "iat": now, "exp": now + datetime.timedelta(minutes=5)}, pem, algorithm="RS256")
    r = api.get("/loads", headers={"Authorization": f"Bearer {fake}"})
    assert r.status_code == 401


def test_wrong_role_is_403(api, carrier):
    """401 = we don't know WHO you are. 403 = we know who you are, but you may not do THIS."""
    r = api.post("/loads", json=load_body(), headers=carrier.headers)
    assert r.status_code == 403
    check_schema(schemas.ERROR, r.json())
    assert r.json()["error"]["code"] == "FORBIDDEN"


# ===================================================================== 3. loads
def test_shipper_posts_a_load(api, shipper):
    r = api.post("/loads", json=load_body("600.00"), headers=shipper.headers)
    assert r.status_code == 201
    load = r.json()
    check_schema(schemas.LOAD_FULL, load)
    assert load["status"] == "open"
    assert load["shipperId"] == shipper.id          # taken from the token, not from the body
    assert load["claimedByCarrierId"] is None


def test_client_cannot_set_shipper_id_or_status(api, shipper, other_carrier):
    r = api.post("/loads", json=load_body(shipperId=other_carrier.id, status="delivered"),
                 headers=shipper.headers)
    assert r.status_code == 422
    check_schema(schemas.REQUEST_VALIDATION_ERROR, r.json())


def test_time_window_that_ends_before_it_starts_is_422(api, shipper):
    body = load_body()
    body["pickupWindowEnd"], body["pickupWindowStart"] = body["pickupWindowStart"], body["pickupWindowEnd"]
    r = api.post("/loads", json=body, headers=shipper.headers)
    assert r.status_code == 422
    check_schema(schemas.ERROR, r.json())
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_open_loads_list_shows_only_public_fields(api, shipper, carrier):
    load = post_load(api, shipper)
    r = api.get("/loads", params={"limit": 100}, headers=carrier.headers)
    assert r.status_code == 200
    check_schema(schemas.LOAD_PUBLIC_LIST, r.json())   # no address, phone or shipperId allowed
    assert load["id"] in [l["id"] for l in r.json()]


def test_filter_open_loads_by_equipment(api, shipper, carrier):
    post_load(api, shipper)
    r = api.get("/loads", params={"equipmentType": "reefer"}, headers=carrier.headers)
    assert r.status_code == 200
    check_schema(schemas.LOAD_PUBLIC_LIST, r.json())
    assert all(l["equipmentType"] == "reefer" for l in r.json())


def test_carrier_sees_open_load_in_public_form(api, shipper, carrier):
    load = post_load(api, shipper)
    r = api.get(f"/loads/{load['id']}", headers=carrier.headers)
    assert r.status_code == 200
    check_schema(schemas.LOAD_PUBLIC, r.json())


def test_unknown_load_is_404(api, carrier):
    r = api.get("/loads/00000000-0000-0000-0000-000000000000", headers=carrier.headers)
    assert r.status_code == 404
    check_schema(schemas.ERROR, r.json())
    assert r.json()["error"]["code"] == "LOAD_NOT_FOUND"


def test_shipper_lists_own_loads(api, shipper):
    post_load(api, shipper)
    r = api.get(f"/shippers/{shipper.id}/loads", headers=shipper.headers)
    assert r.status_code == 200
    check_schema(schemas.LOAD_FULL_LIST, r.json())
    assert len(r.json()) == 1


def test_shipper_cannot_list_another_shippers_loads(api, shipper):
    r = api.get("/shippers/00000000-0000-0000-0000-000000000000/loads", headers=shipper.headers)
    assert r.status_code == 403
    check_schema(schemas.ERROR, r.json())


# ===================================================================== 4. claim lifecycle
def test_full_claim_lifecycle(api, shipper, carrier, other_carrier):
    """open -> claimed -> picked_up -> delivered, checking every response on the way."""
    load = post_load(api, shipper, price="600.00")
    lid = load["id"]

    # claim: 12.5% commission -> $75.00 fee, $525.00 payout
    r = api.post(f"/loads/{lid}/claims", headers=carrier.headers)
    assert r.status_code == 201
    claim = r.json()
    check_schema(schemas.CLAIM_WITH_REVENUE, claim)
    assert (claim["totalPrice"], claim["fee"], claim["payout"]) == ("600.00", "75.00", "525.00")
    assert claim["status"] == "claimed" and claim["carrierId"] == carrier.id

    # a second carrier is too late
    r = api.post(f"/loads/{lid}/claims", headers=other_carrier.headers)
    assert r.status_code == 409
    check_schema(schemas.ERROR, r.json())
    assert r.json()["error"]["code"] == "LOAD_ALREADY_CLAIMED"

    # ...and can no longer see the load at all (404, not 403: no hint that it exists)
    assert api.get(f"/loads/{lid}", headers=other_carrier.headers).status_code == 404

    # the winning carrier and the shipper both see the full load
    r = api.get(f"/loads/{lid}", headers=carrier.headers)
    check_schema(schemas.LOAD_FULL, r.json())
    assert r.json()["status"] == "claimed" and r.json()["claimedByCarrierId"] == carrier.id

    # the shipper sees the claim, but not the carrier's payout
    r = api.get(f"/loads/{lid}/claim", headers=shipper.headers)
    assert r.status_code == 200
    check_schema(schemas.CLAIM_PUBLIC, r.json())

    # pick up, deliver
    r = api.post(f"/loads/{lid}/claims/pickup", headers=carrier.headers)
    assert r.status_code == 200
    check_schema(schemas.LOAD_FULL, r.json())
    assert r.json()["status"] == "picked_up"

    r = api.post(f"/loads/{lid}/claims/deliver", headers=carrier.headers)
    assert r.status_code == 200
    check_schema(schemas.LOAD_FULL, r.json())
    assert r.json()["status"] == "delivered"

    # delivering twice is refused
    r = api.post(f"/loads/{lid}/claims/deliver", headers=carrier.headers)
    assert r.status_code == 409
    check_schema(schemas.ERROR, r.json())
    assert r.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

    # the carrier's claim list shows the completed claim
    r = api.get(f"/carriers/{carrier.id}/claims", headers=carrier.headers)
    assert r.status_code == 200
    check_schema(schemas.CLAIM_WITH_REVENUE_LIST, r.json())
    assert [c["status"] for c in r.json()] == ["completed"]


def test_retry_with_same_idempotency_key_returns_the_same_claim(api, shipper, carrier):
    load = post_load(api, shipper)
    headers = {**carrier.headers, "Idempotency-Key": "retry-demo-1"}
    first = api.post(f"/loads/{load['id']}/claims", headers=headers)
    retry = api.post(f"/loads/{load['id']}/claims", headers=headers)
    assert first.status_code == 201
    assert retry.status_code == 200                 # 200 = "here is what you already got"
    check_schema(schemas.CLAIM_WITH_REVENUE, retry.json())
    assert retry.json()["id"] == first.json()["id"]


def test_shipper_cancels_open_load(api, shipper):
    load = post_load(api, shipper)
    r = api.post(f"/loads/{load['id']}/cancel", headers=shipper.headers)
    assert r.status_code == 200
    check_schema(schemas.LOAD_FULL, r.json())
    assert r.json()["status"] == "canceled"

    r = api.post(f"/loads/{load['id']}/cancel", headers=shipper.headers)
    assert r.status_code == 409
    check_schema(schemas.ERROR, r.json())


def test_carrier_cannot_list_another_carriers_claims(api, carrier, other_carrier):
    r = api.get(f"/carriers/{other_carrier.id}/claims", headers=carrier.headers)
    assert r.status_code == 403
    check_schema(schemas.ERROR, r.json())


# ===================================================================== 5. HTML or JSON
def test_same_url_gives_html_to_a_browser_and_json_to_a_program(api, carrier):
    as_browser = api.get("/loads", headers={**carrier.headers, "Accept": "text/html"})
    assert as_browser.status_code == 200
    assert as_browser.headers["content-type"].startswith("text/html")

    as_program = api.get("/loads", headers=carrier.headers)
    assert as_program.headers["content-type"].startswith("application/json")
    check_schema(schemas.LOAD_PUBLIC_LIST, as_program.json())
