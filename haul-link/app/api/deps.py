"""The objects every route uses.

service                 : the ONE HaulLinkService, created once when the app starts
                          (like `service = EncoreService(...)` in the course's app.py).
authenticated           : WHO is calling?   -> 401 if there is no valid token
requires_role(role)     : may they do THIS? -> 403 if they have the wrong role

authenticated() plays the part of the doorman decorator in the course JWT demo, and
requires_role() the part of requires_scope().
"""
from typing import Optional
from urllib.parse import urlparse

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.domains.enums import Role
from app.domains.errors import NotOwner, Unauthenticated
from app.integrations.payment_gateway import StubPaymentGateway
from app.security.auth import principal_from_token
from app.security.principal import Principal
from app.services.haul_link_service import HaulLinkService
from app.web.rendering import AUTH_COOKIE

# ------------------------------------------------------------------ the service
# The engine keeps a pool of database connections. session_factory makes a new session
# for every unit of work, so two requests never share one.
engine = create_engine(settings.database_url, pool_pre_ping=True)
session_factory = sessionmaker(bind=engine)
service = HaulLinkService(session_factory, StubPaymentGateway(), settings.commission_bps)

# Reads "Authorization: Bearer <token>". auto_error=False: we decide what happens if it is missing.
bearer = HTTPBearer(auto_error=False)

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


# ---------------------------------------------------------------------- auth
def _same_origin(request: Request) -> bool:
    """Browsers send cookies automatically, even when ANOTHER website makes the request
    (an attack called CSRF). Browsers also send an Origin header saying which site made
    the request, so we refuse changes that come from another site."""
    origin = request.headers.get("origin")
    return origin is None or urlparse(origin).netloc == request.headers.get("host")


def authenticated(request: Request,
                  credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer)) -> Principal:
    """Find the caller's token, check it, and return who they are.

    API clients (curl, tests, Swagger) send:  Authorization: Bearer <token>
    Browsers send the same token in the HttpOnly login cookie.
    The user's id NEVER comes from the body, the query string, or the URL."""
    if credentials is not None:
        return principal_from_token(credentials.credentials)

    token = request.cookies.get(AUTH_COOKIE)
    if not token:
        raise Unauthenticated("Missing token. Log in first.")
    user = principal_from_token(token)
    if request.method not in SAFE_METHODS and not _same_origin(request):
        raise NotOwner()
    return user


def requires_role(role: Role):
    """Build a dependency that lets only one kind of user through (403 for the others)."""
    def check(user: Principal = Depends(authenticated)) -> Principal:
        if user.role != role:
            raise NotOwner()
        return user
    return check


require_shipper = requires_role(Role.SHIPPER)
require_carrier = requires_role(Role.CARRIER)
