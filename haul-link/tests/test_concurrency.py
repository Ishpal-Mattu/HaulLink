"""Concurrency demonstration: 10 carriers claim the same load at the same moment.
The load must not be oversold: exactly one carrier gets it.

Run (the app and the outbox worker must be running; -s shows the printed results):
    pytest -s tests/test_concurrency.py
"""
from sqlalchemy import create_engine, text

from helpers import (DATABASE_URL, http_post_worker, new_client, post_load, register_and_login,
                     run_at_same_time, with_key)

NUMBER_OF_CARRIERS = 10


def new_carrier(client, database):
    """With real Stripe, a new carrier has not finished onboarding and cannot claim yet,
    so the demo marks them as onboarded in the database."""
    carrier = register_and_login(client, "carrier")
    with database.begin() as connection:
        connection.execute(text("UPDATE carriers SET stripe_onboarded = true WHERE id = :id"),
                           {"id": carrier.id})
    return carrier


def test_only_one_carrier_gets_the_load():
    client = new_client()
    database = create_engine(DATABASE_URL)

    shipper = register_and_login(client, "shipper")
    load = post_load(client, shipper)
    carriers = [new_carrier(client, database) for _ in range(NUMBER_OF_CARRIERS)]

    # every carrier sends "claim this load" at the same moment
    requests = [(f"/loads/{load['id']}/claims", carrier.token, with_key({})) for carrier in carriers]
    status_codes = [status_code for status_code, _ in run_at_same_time(http_post_worker, requests)]
    print(f"\n  answers to {NUMBER_OF_CARRIERS} carriers: {sorted(status_codes)}")

    # the database has only one claim for this load
    with database.connect() as connection:
        claim_count = connection.execute(text("SELECT count(*) FROM claims WHERE load_id = :id"),
                                         {"id": load["id"]}).scalar()
    print(f"  claims saved for the load: {claim_count}")

    client.close()
    database.dispose()
    assert status_codes.count(201) == 1, "exactly one carrier gets the load"
    assert status_codes.count(409) == NUMBER_OF_CARRIERS - 1, "everyone else is told it is taken"
    assert claim_count == 1, "the load is not oversold"
