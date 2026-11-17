from __future__ import annotations

from dataclasses import dataclass

from app.domains.enums import Role
from app.domains.errors import NotOwner


@dataclass(frozen=True)
class Principal:
    """The authenticated caller. Built ONLY from a verified JWT, never from request data."""
    user_id: str
    role: Role

    def require_role(self, *roles: Role) -> "Principal":
        if self.role not in roles:
            raise NotOwner()
        return self
