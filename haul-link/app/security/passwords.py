"""Password hashing with Argon2id via pwdlib (pip install "pwdlib[argon2]").

Only the hash is ever stored. Never log, return, or put passwords/hashes in JWTs.
"""
from __future__ import annotations

from pwdlib import PasswordHash

from app.domains.errors import ValidationError

MIN_LEN, MAX_LEN = 8, 128
_hasher = PasswordHash.recommended()
_DUMMY_HASH = _hasher.hash("not-a-real-password")   # keeps login timing similar for unknown emails 
                                                             # (recommended by pwdlib docs https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/#hash-and-verify-the-passwords)


def hash_password(password: str) -> str:
    if not MIN_LEN <= len(password) <= MAX_LEN:
        raise ValidationError(f"Password must be {MIN_LEN}-{MAX_LEN} characters.")
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if password_hash is None:
        _hasher.verify(password, _DUMMY_HASH)
        return False
    return _hasher.verify(password, password_hash)
