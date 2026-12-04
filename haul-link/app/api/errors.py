"""where errors become HTTP responses, in the format the caller asked for.

JSON  -> {"error": {"code": ..., "message": ...}} with the matching status code
HTML  -> the error page with the same status code (401 sends the browser to the login page)
"""
import logging

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.domains.errors import DomainError
from app.web.rendering import AUTH_COOKIE, redirect, render, wants_html

log = logging.getLogger(__name__)

STATUS_BY_CODE = {
    "VALIDATION_ERROR": 422,
    "UNAUTHENTICATED": 401,
    "INVALID_CREDENTIALS": 401,
    "FORBIDDEN": 403,
    "ONBOARDING_REQUIRED": 403,
    "LOAD_NOT_FOUND": 404,
    "CLAIM_NOT_FOUND": 404,
    "LOAD_ALREADY_CLAIMED": 409,
    "INVALID_STATE_TRANSITION": 409,
    "EMAIL_ALREADY_REGISTERED": 409,
    "IDEMPOTENCY_KEY_REUSED": 422,
    "PAYMENT_FAILED": 402,
}


def error_page(request: Request, message: str, status: int):
    return render(request, "error.html", {"title": "Something went wrong", "error": message,
                                          "status": status}, status_code=status)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    def domain_error(request: Request, exc: DomainError):
        """Our own errors (LoadNotFound, LoadAlreadyClaimed, ...)."""
        status = STATUS_BY_CODE.get(exc.code, 400)
        if not wants_html(request):
            headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
            return JSONResponse({"error": {"code": exc.code, "message": exc.message}},
                                status_code=status, headers=headers)
        if exc.code == "UNAUTHENTICATED":
            response = redirect("/auth/login")
            response.delete_cookie(AUTH_COOKIE, path="/")      # drop an expired or bad cookie
            return response
        return error_page(request, exc.message, status)

    @app.exception_handler(StarletteHTTPException)
    def http_error(request: Request, exc: StarletteHTTPException):
        """FastAPI's own errors, e.g. 404 for a URL that does not exist."""
        if not wants_html(request):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                                headers=getattr(exc, "headers", None))
        message = "Page not found." if exc.status_code == 404 else str(exc.detail)
        return error_page(request, message, exc.status_code)

    @app.exception_handler(RequestValidationError)
    def bad_request(request: Request, exc: RequestValidationError):
        """The request body or URL did not match the expected shape (422)."""
        if not wants_html(request):
            return JSONResponse({"detail": jsonable_encoder(exc.errors())}, status_code=422)
        return error_page(request, "Page not found.", 404)     # e.g. /loads/not-a-uuid

    @app.exception_handler(Exception)
    def unexpected(request: Request, exc: Exception):
        log.error("unhandled error", exc_info=exc)       # details stay in the server log only
        if not wants_html(request):
            return JSONResponse({"error": {"code": "INTERNAL_ERROR", "message": "Something went wrong."}},
                                status_code=500)
        return error_page(request, "Something went wrong.", 500)
