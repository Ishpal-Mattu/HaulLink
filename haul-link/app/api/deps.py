from dataclasses import dataclass

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.domains.enums import Role
from app.domains.errors import Unauthenticated
from app.security.auth import TokenService
from app.security.principal import Principal
from app.services.auth_service import AuthService
from app.services.claim_service import ClaimService
from app.services.load_service import LoadService

bearer = HTTPBearer(auto_error=False)


@dataclass
class Services:
    tokens: TokenService
    auth: AuthService
    loads: LoadService
    claims: ClaimService


def get_services(request: Request) -> Services:
    return request.app.state.services


def get_principal(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                  services: Services = Depends(get_services)) -> Principal:
    """Identity comes from the verified JWT only (sub = id, role = role)."""
    if creds is None or creds.scheme.lower() != "bearer":
        raise Unauthenticated()
    return services.tokens.verify(creds.credentials)


def require_shipper(p: Principal = Depends(get_principal)) -> Principal:
    return p.require_role(Role.SHIPPER)


def require_carrier(p: Principal = Depends(get_principal)) -> Principal:
    return p.require_role(Role.CARRIER)
