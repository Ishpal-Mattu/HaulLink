# HaulLink

HaulLink is a freight marketplace back-end. Shippers post loads that need to be moved, and carriers (truck owner-operators) claim them, pick them up and deliver them. HaulLink holds the shipper's money when a load is claimed, pays the carrier after delivery, and keeps a 12.5% fee.

| | |
|---|---|
| Company | WebCore |
| Product | HaulLink |
| Founder | Ishpal Mattu (solo) |
| Course | SOEN 387, Section F, Fall 2026 |

## Tech stack

- Python 3.12 and FastAPI (REST API + OpenAPI contract at `/openapi.json` and `/docs`)
- PostgreSQL 16, SQLAlchemy 2 and Alembic migrations
- Pydantic for request and response models
- JWT login signed with RS256 (PyJWT), passwords hashed with Argon2
- Jinja2 pages with Bootstrap for the browser view
- Stripe in test mode (Customers, PaymentIntents, Connect Accounts v2, Transfers, Refunds)
- An outbox table and a worker process for the Stripe calls
- Docker and Docker Compose
- pytest, httpx and jsonschema (`Draft202012Validator`) for the tests

## Features

- Sign up as a shipper or a carrier, then log in and log out. The API uses a Bearer token and the web pages use an HttpOnly cookie.
- Shippers post loads with pickup and delivery places, time windows, equipment type, weight and price.
- Carriers browse open loads and can filter them by equipment type. Full addresses and contacts are only shown after the claim.
- Claiming a load is safe under a race. If many carriers claim the same load at once, exactly one wins (201) and the others get 409 `LOAD_ALREADY_CLAIMED`.
- Load life cycle: open, on hold, claimed, picked up, delivered (or cancelled / payment failed).
- An `Idempotency-Key` is required on post, claim, pickup and deliver. A retry with the same key gives back the first answer instead of doing the action twice.
- Payments with Stripe:
  - the shipper's card is held when a load is claimed
  - the carrier gets the payout after delivery, and HaulLink keeps the fee
  - the shipper is refunded if the load is cancelled
- Carriers set up their payout account with Stripe's hosted onboarding before they can claim.
- The Stripe calls happen in a separate worker (outbox pattern), with retries (2, 4, 8, 16 seconds) and Stripe idempotency keys. If Stripe is down, carriers can still claim.
- Every route returns JSON or an HTML page, based on the `Accept` header.
- One error format for every error: `{"error": {"code": "...", "message": "..."}}`.
- Per-user access checks. You can only see and change your own loads and claims.

## Main endpoints

| Method | Path | Who |
|---|---|---|
| POST | `/auth/register/{shipper or carrier}` | anyone |
| POST | `/auth/login`, `/auth/logout` | anyone |
| GET | `/loads` | logged in |
| POST | `/loads` | shipper |
| GET | `/loads/{load_id}` | logged in |
| POST | `/loads/{load_id}/cancel` | shipper who owns it |
| POST | `/loads/{load_id}/claims` | carrier |
| GET | `/loads/{load_id}/claim` | the shipper or the carrier on that load |
| POST | `/loads/{load_id}/claims/pickup` | carrier who claimed it |
| POST | `/loads/{load_id}/claims/deliver` | carrier who claimed it |
| GET | `/shippers/{shipper_id}/loads` | that shipper |
| GET | `/carriers/{carrier_id}/claims` | that carrier |
| GET | `/carriers/{carrier_id}/onboarding` | that carrier |
| GET | `/health` | anyone |

You can find the full contract at http://localhost:8000/docs once the app is running.

## Setup and run

You need Docker Desktop and Git. To run the tests you also need Python 3.12 or newer.

1. Get the code.

   ```bash
   git clone https://github.com/Ishpal-Mattu/HaulLink.git
   cd HaulLink/haul-link
   ```

2. Make your `.env` file.

   ```bash
   cp .env.example .env
   ```

   Open `.env` and set `STRIPE_SECRET_KEY` to your Stripe test key (`sk_test_...`). It's on the Stripe dashboard under Developers > API keys. You can also leave it empty (`STRIPE_SECRET_KEY=`) to use the fake payment gateway, which needs no Stripe account.

3. Start everything.

   ```bash
   docker compose up --build
   ```

   This starts PostgreSQL (on host port 5433), runs the migrations, starts the API on port 8000, and starts the outbox worker.

4. Open the app.

   - Web pages: http://localhost:8000
   - API docs: http://localhost:8000/docs
   - Contract: http://localhost:8000/openapi.json

5. To stop, press `Ctrl+C`, or run `docker compose down`. Running `docker compose down -v` also deletes the database.

## Running the tests

Keep `docker compose up` running in one terminal, then in another terminal:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

The conformance test checks every route's status code and JSON body against `/openapi.json`:

```bash
TEST_DATABASE_URL="postgresql+psycopg2://haullink:haullink@localhost:5433/haullink" pytest tests/test_conformance.py
```

The concurrency demo has 10 carriers claim the same load at the same moment. You should see one 201, nine 409, and one claim saved:

```bash
TEST_DATABASE_URL="postgresql+psycopg2://haullink:haullink@localhost:5433/haullink" pytest -s tests/test_concurrency.py
```

With a real Stripe key, the worker logs may show failed payout jobs for the test carriers. They are only marked as onboarded in the database, so Stripe refuses to send them money. This doesn't affect the tests.

## Project layout

```
app/
  api/            routes, request/response models, error handling
  web/            HTML page routes and rendering
  templates/      Jinja2 + Bootstrap pages
  services/       business logic (haul_link_service.py) and the outbox worker
  domains/        models, rules, money, errors
  repositories/   all database operations (postgresql_haul_link_repo.py)
  database/       SQLAlchemy tables
  integrations/   Stripe gateway and the fake gateway
  security/       JWT, passwords, current user
migrations/       Alembic migrations
tests/            conformance and concurrency tests
```
