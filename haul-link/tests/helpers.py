"""Small helpers shared by the tests.

The tests talk to the REAL running app over HTTP (start it first with docker compose up).
The concurrency tests also open the database directly, to look at balances and to show
what a race condition looks like.
"""
from __future__ import annotations

import os
import time
import uuid
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from jsonschema import Draft202012Validator

BASE_URL = os.getenv("HAULLINK_URL", "http://localhost:8000")
DATABASE_URL = os.getenv("TEST_DATABASE_URL",
                         "postgresql+psycopg://haullink:haullink@localhost:5432/haullink")
PASSWORD = "correct-horse-battery"


# ------------------------------------------------------------------ schemas
def check_schema(schema: dict, data) -> None:
    """Fail the test with a readable list of problems if `data` does not match `schema`."""
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    problems = [f"at {'/'.join(str(p) for p in e.absolute_path) or '(top)'}: {e.message}"
                for e in validator.iter_errors(data)]
    assert not problems, "Response does not match the schema:\n  " + "\n  ".join(problems)


# -------------------------------------------------------------------- users
@dataclass
class User:
    id: str
    role: str
    email: str
    token: str

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}


def new_client() -> httpx.Client:
    # Accept: application/json -> the app answers with JSON, not HTML pages
    return httpx.Client(base_url=BASE_URL, headers={"Accept": "application/json"}, timeout=30)


def register_and_login(client: httpx.Client, role: str) -> User:
    """Make a brand-new account (unique email every time) and log in."""
    email = f"{role}-{uuid.uuid4().hex[:10]}@example.com"
    r = client.post(f"/auth/register/{role}", json={"name": f"Test {role}", "email": email,
                                                    "password": PASSWORD})
    assert r.status_code == 201, r.text
    user_id = r.json()["id"]
    r = client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return User(id=user_id, role=role, email=email, token=r.json()["accessToken"])


# -------------------------------------------------------------------- loads
def load_body(price: str = "600.00", **changes) -> dict:
    """A valid "post a load" request body. Pass keyword arguments to change fields."""
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=2)

    def place(city: str) -> dict:
        return {"address": "100 Main St", "city": city, "region": "QC", "postalCode": "H1A 1A1",
                "country": "CA", "contactName": "Dock Manager", "contactPhone": "514-555-0100"}

    body = {
        "title": "10 pallets of furniture", "description": "Boxed furniture, no stacking.",
        "weightKg": 1200.0, "equipmentType": "dry_van", "palletCount": 10,
        "instructions": "Call 30 minutes before arrival.",
        "pickup": place("Montreal"), "delivery": place("Toronto"),
        "pickupWindowStart": start.isoformat(),
        "pickupWindowEnd": (start + timedelta(hours=4)).isoformat(),
        "deliveryWindowStart": (start + timedelta(days=1)).isoformat(),
        "deliveryWindowEnd": (start + timedelta(days=1, hours=4)).isoformat(),
        "totalPrice": price, "currency": "CAD",
    }
    body.update(changes)
    return body


def post_load(client: httpx.Client, shipper: User, price: str = "600.00") -> dict:
    r = client.post("/loads", json=load_body(price), headers=shipper.headers)
    assert r.status_code == 201, r.text
    return r.json()


# -------------------------------------------------------- "all at once" runner
def wait_until(start_at: float) -> None:
    """Sleep until the clock reaches start_at, like runners waiting for the starting gun."""
    time.sleep(max(0.0, start_at - time.time()))


def run_at_same_time(worker, jobs: list[tuple], warmup_seconds: float = 3.0) -> list:
    """Run worker(start_at, *job) for every job, each in its OWN Python process.

    Every process first gets ready (opens its connection), then waits for the same moment
    on the clock (start_at) and fires. So all the requests reach the server together.
    Processes, not threads: each one is a separate program running at the same time."""
    start_at = time.time() + warmup_seconds
    with ProcessPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [pool.submit(worker, start_at, *job) for job in jobs]
        return [f.result() for f in futures]


# Workers must be plain top-level functions so another process can run them.
def http_post_worker(start_at: float, path: str, token: str, extra_headers: dict | None = None):
    """One 'user' in its own process: get ready, wait for the start signal, then POST."""
    headers = {"Authorization": f"Bearer {token}", **(extra_headers or {})}
    with new_client() as client:
        client.get("/health")              # open the connection now, so the POST is fast later
        wait_until(start_at)
        r = client.post(path, headers=headers)
        return r.status_code, r.json()
