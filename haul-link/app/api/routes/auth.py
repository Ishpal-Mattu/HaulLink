"""The JSON API for accounts: register, log in, log out.

Logging in returns a token. The client sends it back on every request as
"Authorization: Bearer <token>". (Browsers log in through app/web/pages.py instead,
which puts the same token in a cookie.)
"""
from fastapi import APIRouter, Request, Response

from app.api.deps import service
from app.api.schemas import LoginRequest, RegisterRequest, RegisterResponse, TokenResponse, errors
from app.domains.enums import Role
from app.web.rendering import AUTH_COOKIE, redirect, wants_html

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register/{role}", status_code=201,
             responses={201: {"model": RegisterResponse}, **errors(409, 422)})
def register(role: Role, body: RegisterRequest):
    """The role comes from the URL the caller chose, never from the request body."""
    return service.register(role, body.name, body.email, body.password)


@router.post("/login", responses={200: {"model": TokenResponse}, **errors(401)})
def login(body: LoginRequest):
    token = service.login(body.email, body.password)
    return {"accessToken": token, "tokenType": "bearer"}


@router.post("/logout", status_code=204)
def logout(request: Request):
    """A Bearer token cannot be "turned off" by the server: a JSON client logs out by
    throwing its token away. A browser logs out by having its cookie deleted."""
    response = redirect("/?notice=logged_out") if wants_html(request) else Response(status_code=204)
    response.delete_cookie(AUTH_COOKIE, path="/")
    return response
