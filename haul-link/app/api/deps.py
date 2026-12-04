"""The objects every route uses.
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
from app.integrations.payment_gateway import make_payment_gateway
from app.security.auth import auth_user_from_token
from app.security.principal import AuthUser
from app.services.haul_link_service import HaulLinkService
from app.web.rendering import AUTH_COOKIE


engine = create_engine(settings.database_url, pool_pre_ping=True)
session_factory = sessionmaker(bind=engine)
service = HaulLinkService(session_factory, settings.commission_bps, make_payment_gateway())

bearer = HTTPBearer(auto_error=False)
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def _same_origin(request: Request) -> bool:
    """refuse changes that come from another sites"""
    origin = request.headers.get("origin")
    return origin is None or urlparse(origin).netloc == request.headers.get("host")


def authenticated(request: Request,
                  credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer)) -> AuthUser:
    """Find the caller's token, check it, and return who they are."""
    if credentials is not None:
        return auth_user_from_token(credentials.credentials)

    token = request.cookies.get(AUTH_COOKIE)
    if not token:
        raise Unauthenticated("Missing token. Log in first.")
    user = auth_user_from_token(token)
    if request.method not in SAFE_METHODS and not _same_origin(request):
        raise NotOwner()
    return user


def requires_role(role: Role):
    """Check that lets only one kind of user through (403 for the others)."""
    def check(user: AuthUser = Depends(authenticated)) -> AuthUser:
        if user.role != role:
            raise NotOwner()
        return user
    return check


require_shipper = requires_role(Role.SHIPPER)
require_carrier = requires_role(Role.CARRIER)
