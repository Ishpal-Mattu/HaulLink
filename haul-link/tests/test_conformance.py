"""Conformance tests: call the running service and check every answer against its own
contract (/openapi.json), using JSON Schema 2020-12.

Run (the app and the outbox worker must be running):
    pytest tests/test_conformance.py
"""
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jsonschema import Draft202012Validator
from sqlalchemy import create_engine, text

from helpers import DATABASE_URL, load_body, new_client, post_load, register_and_login, with_key


@pytest.fixture(scope="module")
def api():
    client = new_client()
    yield client
    client.close()


@pytest.fixture(scope="module")
def contract(api):
    return api.get("/openapi.json").json()


@pytest.fixture
def shipper(api):
    return register_and_login(api, "shipper")


@pytest.fixture
def carrier(api):
    """A carrier who finished payout setup (with real Stripe a new carrier has not),
    so the test marks them as onboarded in the database."""
    user = register_and_login(api, "carrier")
    with create_engine(DATABASE_URL).begin() as connection:
        connection.execute(text("UPDATE carriers SET stripe_onboarded = true WHERE id = :id"), {"id": user.id})
    return user


def check(contract, response, method, path, status):
    """The status is the one we expect, it is in the contract, and the body matches the contract."""
    assert response.status_code == status, response.text
    answers = contract["paths"][path][method]["responses"]
    assert str(status) in answers, f"{method.upper()} {path} answered {status}, which is not in the contract"
    schema = answers[str(status)].get("content", {}).get("application/json", {}).get("schema")
    if schema is not None:
        Draft202012Validator({**schema, "components": contract["components"]}).validate(response.json())


def wait_for_status(api, user, load_id, status, seconds=30):
    """The worker holds the shipper's money in the background, then the load becomes 'claimed'."""
    for _ in range(seconds * 2):
        if api.get(f"/loads/{load_id}", headers=user.headers).json()["status"] == status:
            return
        time.sleep(0.5)
    pytest.fail(f"load {load_id} never became {status}. Is the outbox worker running?")


# ------------------------------- the contract itself -------------------------------
def test_contract_schemas_are_valid_2020_12(contract):
    for name, schema in contract["components"]["schemas"].items():
        Draft202012Validator.check_schema(schema)


def test_health(api, contract):
    check(contract, api.get("/health"), "get", "/health", 200)


# ------------------------------------ accounts ------------------------------------
def test_register_and_login(api, contract):
    email = f"new-{uuid.uuid4().hex[:10]}@example.com"
    account = {"name": "New shipper", "email": email, "password": "correct-horse-battery"}
    check(contract, api.post("/auth/register/shipper", json=account), "post", "/auth/register/{role}", 201)
    check(contract, api.post("/auth/register/shipper", json=account), "post", "/auth/register/{role}", 409)
    check(contract, api.post("/auth/register/carrier", json={**account, "role": "admin"}),
          "post", "/auth/register/{role}", 422)                        # unknown fields are refused
    login = {"email": email, "password": account["password"]}
    check(contract, api.post("/auth/login", json=login), "post", "/auth/login", 200)
    check(contract, api.post("/auth/login", json={**login, "password": "wrong-password"}), "post", "/auth/login", 401)
    check(contract, api.post("/auth/logout"), "post", "/auth/logout", 204)


def test_bad_tokens_are_refused(api, contract, shipper):
    claims = jwt.decode(shipper.token, options={"verify_signature": False})
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    bad_tokens = [None,
                  shipper.token[:-4] + "AAAA",                                    # tampered signature
                  jwt.encode(claims, "", algorithm="none"),                        # no signature at all
                  jwt.encode(claims, other_key, algorithm="RS256")]                # someone else's key
    for token in bad_tokens:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = api.get("/loads", headers=headers)
        check(contract, response, "get", "/loads", 401)
        assert response.json()["error"]["code"] == "UNAUTHENTICATED"


# -------------------------------------- loads --------------------------------------
def test_post_and_read_loads(api, contract, shipper, carrier):
    key = with_key(shipper.headers)
    first = api.post("/loads", json=load_body(), headers=key)
    check(contract, first, "post", "/loads", 201)
    again = api.post("/loads", json=load_body(), headers=key)                      # a retry
    check(contract, again, "post", "/loads", 200)
    assert again.json()["id"] == first.json()["id"]
    load_id = first.json()["id"]

    check(contract, api.post("/loads", json=load_body(), headers=shipper.headers), "post", "/loads", 422)   # no key
    check(contract, api.post("/loads", json=load_body(status="claimed"), headers=with_key(shipper.headers)),
          "post", "/loads", 422)                                                   # cannot set the status
    check(contract, api.post("/loads", json=load_body(), headers=with_key(carrier.headers)), "post", "/loads", 403)

    check(contract, api.get("/loads", headers=carrier.headers), "get", "/loads", 200)
    check(contract, api.get("/loads?equipmentType=reefer", headers=carrier.headers), "get", "/loads", 200)
    check(contract, api.get(f"/loads/{load_id}", headers=carrier.headers), "get", "/loads/{load_id}", 200)
    full = api.get(f"/loads/{load_id}", headers=shipper.headers)
    check(contract, full, "get", "/loads/{load_id}", 200)
    assert "contactPhone" in full.json()["pickup"]                                 # the owner sees everything
    public = api.get(f"/loads/{load_id}", headers=carrier.headers).json()
    assert "address" not in public["pickup"] and "shipperId" not in public         # others see the city only
    check(contract, api.get(f"/loads/{uuid.uuid4()}", headers=carrier.headers), "get", "/loads/{load_id}", 404)

    check(contract, api.get(f"/shippers/{shipper.id}/loads", headers=shipper.headers),
          "get", "/shippers/{shipper_id}/loads", 200)
    check(contract, api.get(f"/shippers/{shipper.id}/loads", headers=carrier.headers),
          "get", "/shippers/{shipper_id}/loads", 403)


# ------------------------------------- claims -------------------------------------
def test_full_claim_lifecycle(api, contract, shipper, carrier):
    other_carrier = register_and_login(api, "carrier")
    load_id = post_load(api, shipper)["id"]

    key = with_key(carrier.headers)
    claim = api.post(f"/loads/{load_id}/claims", headers=key)
    check(contract, claim, "post", "/loads/{load_id}/claims", 201)
    assert claim.json()["totalPrice"] == "600.00"
    check(contract, api.post(f"/loads/{load_id}/claims", headers=key), "post", "/loads/{load_id}/claims", 200)
    check(contract, api.get(f"/loads/{load_id}/claim", headers=carrier.headers), "get", "/loads/{load_id}/claim", 200)
    check(contract, api.get(f"/loads/{load_id}/claim", headers=shipper.headers), "get", "/loads/{load_id}/claim", 200)

    wait_for_status(api, carrier, load_id, "claimed")
    check(contract, api.post(f"/loads/{load_id}/claims/deliver", headers=with_key(carrier.headers)),
          "post", "/loads/{load_id}/claims/deliver", 409)                          # not picked up yet
    check(contract, api.post(f"/loads/{load_id}/claims/pickup", headers=with_key(carrier.headers)),
          "post", "/loads/{load_id}/claims/pickup", 200)
    check(contract, api.post(f"/loads/{load_id}/claims/deliver", headers=with_key(carrier.headers)),
          "post", "/loads/{load_id}/claims/deliver", 200)
    check(contract, api.post(f"/loads/{load_id}/cancel", headers=shipper.headers), "post", "/loads/{load_id}/cancel", 409)

    claims = api.get(f"/carriers/{carrier.id}/claims", headers=carrier.headers)
    check(contract, claims, "get", "/carriers/{carrier_id}/claims", 200)
    assert claims.json()[0]["loadStatus"] == "delivered"
    check(contract, api.get(f"/carriers/{carrier.id}/claims", headers=other_carrier.headers),
          "get", "/carriers/{carrier_id}/claims", 403)


def test_two_carriers_claim_the_same_load(api, contract, shipper, carrier):
    second_carrier = register_and_login(api, "carrier")
    with create_engine(DATABASE_URL).begin() as connection:
        connection.execute(text("UPDATE carriers SET stripe_onboarded = true WHERE id = :id"), {"id": second_carrier.id})
    load_id = post_load(api, shipper)["id"]
    check(contract, api.post(f"/loads/{load_id}/claims", headers=with_key(carrier.headers)),
          "post", "/loads/{load_id}/claims", 201)
    lost = api.post(f"/loads/{load_id}/claims", headers=with_key(second_carrier.headers))
    check(contract, lost, "post", "/loads/{load_id}/claims", 409)
    assert lost.json()["error"]["code"] == "LOAD_ALREADY_CLAIMED"


def test_shipper_cancels_an_open_load(api, contract, shipper, carrier):
    load_id = post_load(api, shipper)["id"]
    check(contract, api.post(f"/loads/{load_id}/cancel", headers=carrier.headers), "post", "/loads/{load_id}/cancel", 404)
    canceled = api.post(f"/loads/{load_id}/cancel", headers=shipper.headers)
    check(contract, canceled, "post", "/loads/{load_id}/cancel", 200)
    assert canceled.json()["status"] == "canceled"


# ------------------------------- carrier payout setup ------------------------------
def test_carrier_payout_setup(api, contract, carrier):
    check(contract, api.get(f"/carriers/{carrier.id}/onboarding", headers=carrier.headers, follow_redirects=False),
          "get", "/carriers/{carrier_id}/onboarding", 200)
    check(contract, api.get(f"/carriers/{carrier.id}/onboarding/done", headers=carrier.headers),
          "get", "/carriers/{carrier_id}/onboarding/done", 200)
    stranger = register_and_login(api, "carrier")
    check(contract, api.get(f"/carriers/{carrier.id}/onboarding", headers=stranger.headers),
          "get", "/carriers/{carrier_id}/onboarding", 403)
