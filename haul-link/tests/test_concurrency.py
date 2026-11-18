"""Concurrency tests: many users doing the same thing at the SAME moment.

Each "user" is a separate Python process (see run_at_same_time in helpers.py). They all
get ready, wait for the same moment on the clock, and then fire together.

Run (app must be running; -s shows the printed results):
    pytest -v -s tests/test_concurrency.py

Part 1 goes through the real API over HTTP.
Part 2 talks to the database directly to SHOW the race condition: first the wrong way
(read, then write), then the way HaulLink does it (one conditional UPDATE).
"""
import time
from collections import Counter
from decimal import Decimal

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.domains.enums import LoadStatus
from app.repositories.postgresql_haul_link_repo import PostgresqlHaulLinkRepo, unit_of_work
from helpers import (DATABASE_URL, http_post_worker, post_load, register_and_login,
                     run_at_same_time, wait_until)

N = 10   # how many users race each time


# ============================================================ Part 1: through the API
def test_ten_carriers_claim_the_same_load_and_only_one_wins(api, shipper):
    load = post_load(api, shipper)
    carriers = [register_and_login(api, "carrier") for _ in range(N)]

    results = run_at_same_time(http_post_worker,
                               [(f"/loads/{load['id']}/claims", c.token) for c in carriers])
    codes = [code for code, _ in results]
    print(f"\n  status codes from {N} carriers at once: {sorted(codes)}")

    assert codes.count(201) == 1, "exactly one carrier gets the load"
    assert codes.count(409) == N - 1, "everyone else is told it is already claimed"
    winner_index = codes.index(201)
    winner = carriers[winner_index]
    print(f"  winner: carrier #{winner_index + 1}")

    # the database agrees: claimed by the winner, and only the winner has a claim
    r = api.get(f"/loads/{load['id']}", headers=shipper.headers)
    assert r.json()["status"] == "claimed"
    assert r.json()["claimedByCarrierId"] == winner.id
    for c in carriers:
        claims = api.get(f"/carriers/{c.id}/claims", headers=c.headers).json()
        assert len(claims) == (1 if c is winner else 0)


def test_double_click_with_the_same_idempotency_key_makes_one_claim(api, shipper, carrier):
    """The same carrier sends the same request 5 times at once (a nervous double click
    or a phone retrying on a bad network). It must still be ONE claim."""
    load = post_load(api, shipper)
    key = {"Idempotency-Key": f"double-click-{load['id']}"}
    results = run_at_same_time(http_post_worker,
                               [(f"/loads/{load['id']}/claims", carrier.token, key)] * 5)
    codes = [code for code, _ in results]
    print(f"\n  status codes for 5 identical requests: {sorted(codes)}")

    assert codes.count(201) == 1
    assert set(codes) <= {200, 201, 409}       # 200 = replay of the first answer
    claims = api.get(f"/carriers/{carrier.id}/claims", headers=carrier.headers).json()
    assert len(claims) == 1

    # a later retry with the same key gives back the same claim
    r = api.post(f"/loads/{load['id']}/claims", headers={**carrier.headers, **key})
    assert r.status_code == 200 and r.json()["id"] == claims[0]["id"]


def test_delivering_five_times_at_once_pays_the_carrier_once(api, db, shipper, carrier):
    load = post_load(api, shipper, price="600.00")
    lid = load["id"]
    assert api.post(f"/loads/{lid}/claims", headers=carrier.headers).status_code == 201
    assert api.post(f"/loads/{lid}/claims/pickup", headers=carrier.headers).status_code == 200

    results = run_at_same_time(http_post_worker, [(f"/loads/{lid}/claims/deliver", carrier.token)] * 5)
    codes = [code for code, _ in results]
    print(f"\n  status codes for 5 deliveries at once: {sorted(codes)}")
    assert codes.count(200) == 1
    assert codes.count(409) == 4

    with db() as session:
        balance = PostgresqlHaulLinkRepo(session).get_carrier(carrier.id).balance.amount
    print(f"  carrier balance: {balance}  (payout for one $600 load is $525.00)")
    assert balance == Decimal("525.00"), "paid once, not five times"


# ============================================================ Part 2: the race itself
def naive_claim_worker(start_at: float, load_id: str, carrier_id: str) -> bool:
    """THE WRONG WAY: read the load, check it is open, then write. Between the read and
    the write, other carriers can read the same "open" status."""
    engine = create_engine(DATABASE_URL)
    session_factory = sessionmaker(bind=engine)
    with session_factory() as session:
        session.execute(text("SELECT 1"))             # connect now, before the start signal
    wait_until(start_at)
    told_they_won = False
    with unit_of_work(session_factory) as repo:               # one transaction
        load = repo.get_load(load_id)                         # 1. read
        if load.status == LoadStatus.OPEN:                    # 2. check
            time.sleep(0.5)                                   #    (a slow moment: network, CPU...)
            load.status = LoadStatus.ON_HOLD                  # 3. write
            load.claimed_by_carrier_id = carrier_id
            repo.update_load(load_id, load)
            told_they_won = True                              # "you got the load!"
    engine.dispose()
    return told_they_won


def safe_claim_worker(start_at: float, load_id: str, carrier_id: str) -> bool:
    """THE HAULLINK WAY: check and write in ONE statement (repo.hold_if_open)."""
    engine = create_engine(DATABASE_URL)
    session_factory = sessionmaker(bind=engine)
    with session_factory() as session:
        session.execute(text("SELECT 1"))
    wait_until(start_at)
    with unit_of_work(session_factory) as repo:
        won = repo.hold_if_open(load_id, carrier_id)
    engine.dispose()
    return won


def test_demo_race_condition_with_read_then_write(api, db, shipper):
    """This test PASSES when the bug HAPPENS: it shows why the naive way is wrong."""
    load = post_load(api, shipper)
    carriers = [register_and_login(api, "carrier") for _ in range(5)]

    told_they_won = run_at_same_time(naive_claim_worker, [(load["id"], c.id) for c in carriers])
    winners = told_they_won.count(True)

    with db() as session:
        final = PostgresqlHaulLinkRepo(session).get_load(load["id"])
    owner = [c.id for c in carriers].index(final.claimed_by_carrier_id) + 1
    print(f"\n  read-then-write: {winners} of 5 carriers were told they won the SAME load")
    print(f"  but the database only remembers carrier #{owner} (the last one to write)")
    assert winners > 1, "the race condition: more than one 'winner'"


def test_demo_one_conditional_update_has_exactly_one_winner(api, db, shipper):
    load = post_load(api, shipper)
    carriers = [register_and_login(api, "carrier") for _ in range(5)]

    won = run_at_same_time(safe_claim_worker, [(load["id"], c.id) for c in carriers])
    print(f"\n  conditional UPDATE: results {won} -> {won.count(True)} winner")
    assert Counter(won) == {True: 1, False: 4}

    with db() as session:
        final = PostgresqlHaulLinkRepo(session).get_load(load["id"])
    assert final.status == LoadStatus.ON_HOLD
    assert final.claimed_by_carrier_id == carriers[won.index(True)].id
