"""HaulLink HTTP server: builds the FastAPI app and plugs in the routes.
"""
import logging

from fastapi import FastAPI

from app.api.errors import register_error_handlers
from app.api.routes import auth, claims, loads
from app.api.schemas import HealthResponse
from app.web import pages

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DESCRIPTION = """
Shippers post loads at a fixed price, carriers claim them (first one wins), and HaulLink
holds the shipper's money and pays the carrier on delivery, minus its fee.

- **Log in** with `POST /auth/login`, then send `Authorization: Bearer <accessToken>` on every call.
- **Errors** all look like `{"error": {"code": "LOAD_ALREADY_CLAIMED", "message": "..."}}`.
  Check the `code`, not the message.
- **Idempotency-Key** is required on `POST /loads`, `/claims`, `/claims/pickup` and `/claims/deliver`.
  Send the same key again to retry safely: you get the first answer back instead of a second action.
- Browsers get HTML pages from the same routes. Everyone else gets JSON.
"""

app = FastAPI(title="HaulLink", version="0.2.0", description=DESCRIPTION)
register_error_handlers(app)


@app.get("/health", tags=["meta"], response_model=HealthResponse)
def health():
    return {"status": "ok"}


# pages first, so /loads/new is matched before /loads/{load_id}
app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(loads.router)
app.include_router(claims.router)


def build_openapi() -> dict:
    """FastAPI's contract, plus: Idempotency-Key is required. (In the code it is optional only
    because the browser forms send it as a form field instead of a header.)"""
    if app.openapi_schema is None:
        schema = FastAPI.openapi(app)
        for path in schema["paths"].values():
            for operation in path.values():
                for parameter in operation.get("parameters", []):
                    if parameter["name"] == "Idempotency-Key":
                        parameter["required"] = True
                        parameter["schema"] = {"type": "string", "minLength": 1, "maxLength": 100}
                        parameter["description"] = "Any unique string, for example a UUID."
                        if "application/json" not in operation.get("requestBody", {}).get("content", {}):
                            operation.pop("requestBody", None)   # only the browser form field
        for name in [name for name in schema["components"]["schemas"] if name.startswith("Body_")]:
            del schema["components"]["schemas"][name]
        app.openapi_schema = schema
    return app.openapi_schema


app.openapi = build_openapi


def create_default_app() -> FastAPI:
    return app
