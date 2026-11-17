"""HaulLink HTTP server (JSON only for now).

Run:   uvicorn app.main:create_default_app --factory --reload
Docs:  http://localhost:8000/docs   (Swagger UI: click "Authorize" and paste the accessToken)
"""
import logging
import threading
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Optional

from fastapi import FastAPI

from app.api.deps import Services
from app.api.errors import register_error_handlers
from app.api.routes import auth, claims, loads
from app.config import Settings
from app.integrations.payment_gateway import PaymentGateway, StubPaymentGateway
from app.repositories.haul_link_repo import HaulLinkRepository
from app.security.auth import TokenService
from app.services.auth_service import AuthService
from app.services.claim_service import ClaimService
from app.services.load_service import LoadService
from app.services.payment_service import PaymentService

log = logging.getLogger("haullink")


def build_repo(settings: Settings) -> HaulLinkRepository:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.repositories.postgresql_haul_link_repo import PostgresqlHaulLinkRepo
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    return PostgresqlHaulLinkRepo(sessionmaker(bind=engine, expire_on_commit=False))


def create_app(settings: Settings, repo: Optional[HaulLinkRepository] = None,
               gateway: Optional[PaymentGateway] = None) -> FastAPI:
    """Wires repository -> services -> routes. Pass a fake repo/gateway in tests."""
    repo = repo or build_repo(settings)
    tokens = TokenService(settings.jwt_secret, ttl_seconds=settings.jwt_ttl_seconds)
    claim_service = ClaimService(repo, PaymentService(gateway or StubPaymentGateway()),
                                 commission_bps=settings.commission_bps,
                                 hold_ttl=timedelta(seconds=settings.hold_ttl_seconds))
    stop = threading.Event()

    def sweep_loop():
        while not stop.wait(settings.sweep_interval_seconds):
            try:
                n = claim_service.release_stale_holds()
                if n:
                    log.warning("reopened %d stale held load(s)", n)
            except Exception:
                log.exception("stale-hold sweep failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        thread = threading.Thread(target=sweep_loop, daemon=True, name="hold-sweeper")
        thread.start()
        yield
        stop.set()

    app = FastAPI(title="HaulLink", version="0.1.0", lifespan=lifespan)
    app.state.services = Services(tokens=tokens, auth=AuthService(repo, tokens),
                                  loads=LoadService(repo), claims=claim_service)
    register_error_handlers(app)

    @app.get("/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    for router in (auth.router, loads.router, claims.router):
        app.include_router(router)
    return app


def create_default_app() -> FastAPI:
    """uvicorn --factory entry point: reads DATABASE_URL, JWT_SECRET, ... from the environment."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app(Settings.from_env())
