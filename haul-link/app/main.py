"""HaulLink HTTP server: builds the FastAPI app and plugs in the routes.

Run:   uvicorn app.main:app --reload
OR
Run: Docker compose up --build
"""
import logging

from fastapi import FastAPI

from app.api.errors import register_error_handlers
from app.api.routes import auth, claims, loads
from app.web import pages

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="HaulLink", version="0.2.0")
register_error_handlers(app)


@app.get("/health", tags=["meta"])
def health():
    return {"status": "ok"}


# pages first, so /loads/new is matched before /loads/{load_id}
app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(loads.router)
app.include_router(claims.router)


def create_default_app() -> FastAPI:
    return app
