"""HaulLink HTTP server: builds the FastAPI app and plugs in the routes.

Run:   uvicorn app.main:app --reload
Docs:  http://localhost:8000/docs   (Swagger UI: click "Authorize" and paste the accessToken)

The service object the routes call lives in app/api/deps.py.

Every GET route answers in two formats:
  - HTML when a browser asks for it ("Accept: text/html"); the browser logs in with a cookie
  - JSON otherwise (curl, tests, Swagger), or with ?format=json; logs in with a Bearer token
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
    """Kept so the docker-compose command (uvicorn app.main:create_default_app --factory) still works."""
    return app
