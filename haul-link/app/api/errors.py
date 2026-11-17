"""The one place where domain errors become HTTP responses."""
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.domains.errors import DomainError

log = logging.getLogger(__name__)

STATUS_BY_CODE = {
    "VALIDATION_ERROR": 422,
    "UNAUTHENTICATED": 401,
    "INVALID_CREDENTIALS": 401,
    "FORBIDDEN": 403,
    "LOAD_NOT_FOUND": 404,
    "CLAIM_NOT_FOUND": 404,
    "LOAD_ALREADY_CLAIMED": 409,
    "INVALID_STATE_TRANSITION": 409,
    "EMAIL_ALREADY_REGISTERED": 409,
    "IDEMPOTENCY_KEY_REUSED": 422,
    "PAYMENT_FAILED": 402,
}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError):
        status = STATUS_BY_CODE.get(exc.code, 400)
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}},
                            status_code=status, headers=headers)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception):
        log.exception("unhandled error")          # details stay in the server log only
        return JSONResponse({"error": {"code": "INTERNAL_ERROR", "message": "Something went wrong."}},
                            status_code=500)
