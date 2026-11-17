from __future__ import annotations

from contextlib import AbstractContextManager
import uuid
from typing import Callable, cast

from app.domains.enums import Role
from app.domains.errors import EmailAlreadyRegistered, InvalidCredentials, ValidationError
from app.domains.models import Carrier, Shipper
from app.repositories.haul_link_repo import HaulLinkRepository
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.security.auth import TokenService


def _default_hash(password: str) -> str:
    from app.security.passwords import hash_password
    return hash_password(password)


def _default_verify(password: str, password_hash: str | None) -> bool:
    from app.security.passwords import verify_password
    return verify_password(password, password_hash)


class AuthService:
    def __init__(self, repo: HaulLinkRepository, tokens: "TokenService",
                 hash_fn: Callable[[str], str] = _default_hash,
                 verify_fn: Callable[[str, str | None], bool] = _default_verify):
        self._repo = repo
        self._tokens = tokens
        self._hash = hash_fn
        self._verify = verify_fn

    def register(self, role: Role, name: str, email: str, password: str) -> str:
        """Returns the new user's id. The role comes from the endpoint, never from the client body."""
        email = email.strip().lower()
        if not name.strip() or "@" not in email:
            raise ValidationError("A name and a valid email are required.")
        password_hash = self._hash(password)
        
        transaction = self._repo.transaction()
        with transaction:
            if self._repo.get_credentials_by_email(email) is not None:
                raise EmailAlreadyRegistered()
            user_id = str(uuid.uuid4())
            if role == Role.SHIPPER:
                self._repo.save_shipper(Shipper(id=user_id, name=name.strip(), email=email), password_hash)
            else:
                self._repo.save_carrier(Carrier(id=user_id, name=name.strip(), email=email), password_hash)
        return user_id

    def login(self, email: str, password: str) -> str:
        creds = self._repo.get_credentials_by_email(email.strip().lower())
        ok = self._verify(password, creds.password_hash if creds else None)
        if creds is None or not ok:
            raise InvalidCredentials()      # same error for unknown email and wrong password
        return self._tokens.create_token(creds.user_id, creds.role)
