"""JWT creation and verification. A Principal is built ONLY from a verified token,
never from request bodies, query strings, or path parameters.

Token claims: sub = caller's id, role = "shipper" | "carrier", plus iat/exp/iss/aud.
Requires PyJWT: pip install PyJWT
"""
from __future__ import annotations

import time
import jwt  # PyJWT

from app.domains.enums import Role
from app.domains.errors import Unauthenticated
from app.security.principal import Principal

ALGORITHM = "HS256"
MIN_SECRET_LEN = 32


class TokenService:
    def __init__(self, secret: str, ttl_seconds: int = 1800,
                 issuer: str = "haullink", audience: str = "haullink-api"):
        if len(secret) < MIN_SECRET_LEN:
            raise ValueError(f"JWT secret must be at least {MIN_SECRET_LEN} characters.")
        self._secret = secret
        self._ttl = ttl_seconds
        self._issuer = issuer
        self._audience = audience

    def create_token(self, user_id: str, role: Role) -> str:
        now = int(time.time())
        payload = {"sub": user_id, "role": role.value, "iat": now, "exp": now + self._ttl,
                   "iss": self._issuer, "aud": self._audience}
        return jwt.encode(payload, self._secret, algorithm=ALGORITHM)

    def verify(self, token: str) -> Principal:
        try:
            claims = jwt.decode(
                token, self._secret,
                algorithms=[ALGORITHM],                      # never trust the token's own "alg"
                audience=self._audience, issuer=self._issuer,
                options={"require": ["exp", "iat", "sub", "role", "iss", "aud"]},
            )
            return Principal(user_id=str(claims["sub"]), role=Role(claims["role"]))
        except (jwt.PyJWTError, ValueError, KeyError):
            raise Unauthenticated("Invalid or expired token.")
