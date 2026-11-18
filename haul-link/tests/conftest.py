"""pytest fixtures: things a test can ask for by naming them as a parameter."""
import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from helpers import BASE_URL, DATABASE_URL, new_client, register_and_login


@pytest.fixture(scope="session")
def api():
    """An HTTP client for the running app. Stops everything if the app is not running."""
    client = new_client()
    try:
        client.get("/health")
    except httpx.ConnectError:
        pytest.exit(f"The app is not running at {BASE_URL}. Start it with: docker compose up")
    yield client
    client.close()


@pytest.fixture
def shipper(api):
    return register_and_login(api, "shipper")


@pytest.fixture
def carrier(api):
    return register_and_login(api, "carrier")


@pytest.fixture
def other_carrier(api):
    return register_and_login(api, "carrier")


@pytest.fixture(scope="session")
def db(api):
    """A way to open database sessions directly (only the concurrency tests use it).

    It must be the SAME database the app uses. To check, we create an account through the
    app and look for it in the database. If it is not there, the tests stop with a message."""
    engine = create_engine(DATABASE_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"Cannot reach the database at {engine.url}: {exc}")

    probe = register_and_login(api, "carrier")
    try:
        with engine.connect() as conn:
            found = conn.execute(text("SELECT 1 FROM carriers WHERE id = :id"), {"id": probe.id}).first()
    except Exception:
        found = None                       # e.g. that database has no carriers table at all
    if found is None:
        engine.dispose()
        pytest.fail(f"The tests are reading a different database than the app.\n"
                    f"  Tests use: {engine.url}\n"
                    f"  Point TEST_DATABASE_URL at the app's database "
                    f"(for docker compose: postgresql+psycopg://haullink:haullink@localhost:5432/haullink).",
                    pytrace=False)
    yield sessionmaker(bind=engine)
    engine.dispose()
