"""Login tokens (JWTs): making them and checking them.

Same idea as the course demo (auth.py, Listing 8.3):
- HaulLink signs every token with its PRIVATE key (RS256 = RSA signature over SHA-256).
- To check a token, it uses the PUBLIC key, pins the algorithm, and checks the
  issuer, the audience and the expiry time.

What is inside a HaulLink token (anyone can READ it; nobody can CHANGE it):
    sub  = the user's id               role = "shipper" or "carrier"
    iss  = who made the token          aud  = which API the token is for
    iat  = when it was made            exp  = when it stops working
"""
import datetime
import os

import jwt  # PyJWT
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.domains.enums import Role
from app.domains.errors import Unauthenticated
from app.security.principal import Principal

ISSUER = "haullink"
AUDIENCE = "haullink-api"
ALGORITHM = "RS256"
TOKEN_TTL_SECONDS = 1800          # a token works for 30 minutes

# The key pair is made once and saved to disk, so a server restart keeps the same keys
# (tokens you already have keep working). In production the public key would be published
# so other services could check HaulLink tokens. The private key must never leave the server.
PRIVATE_KEY_PATH = os.getenv("JWT_PRIVATE_KEY_PATH", "/tmp/haullink_private.pem")
PUBLIC_KEY_PATH = os.getenv("JWT_PUBLIC_KEY_PATH", "/tmp/haullink_public.pem")


def _load_or_create_keys() -> tuple[bytes, bytes]:
    if os.path.exists(PRIVATE_KEY_PATH) and os.path.exists(PUBLIC_KEY_PATH):
        with open(PRIVATE_KEY_PATH, "rb") as f:
            private_pem = f.read()
        with open(PUBLIC_KEY_PATH, "rb") as f:
            public_pem = f.read()
        return private_pem, public_pem

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
    public_pem = key.public_key().public_bytes(serialization.Encoding.PEM,
                                               serialization.PublicFormat.SubjectPublicKeyInfo)
    with open(PRIVATE_KEY_PATH, "wb") as f:
        f.write(private_pem)
    os.chmod(PRIVATE_KEY_PATH, 0o600)          # only the server's user can read it
    with open(PUBLIC_KEY_PATH, "wb") as f:
        f.write(public_pem)
    return private_pem, public_pem


PRIVATE_PEM, PUBLIC_PEM = _load_or_create_keys()


def issue(user_id: str, role: Role, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    """Make a signed token for a user who just proved their password."""
    now = datetime.datetime.now(datetime.timezone.utc)
    claims = {
        "iss": ISSUER, "aud": AUDIENCE,
        "sub": user_id, "role": role.value,
        "iat": now, "exp": now + datetime.timedelta(seconds=ttl_seconds),
    }
    return jwt.encode(claims, PRIVATE_PEM, algorithm=ALGORITHM)


def verify(token: str) -> dict:
    """Check the signature AND the issuer AND the audience AND the expiry, with the
    algorithm pinned. Returns the claims, or raises jwt.InvalidTokenError."""
    return jwt.decode(
        token, PUBLIC_PEM,
        algorithms=[ALGORITHM],              # never let the token pick its own algorithm
        issuer=ISSUER,
        audience=AUDIENCE,
        options={"require": ["exp", "iat", "iss", "aud", "sub", "role"]})


def principal_from_token(token: str) -> Principal:
    """Who is calling? Built ONLY from a verified token, never from the request body."""
    try:
        claims = verify(token)
        return Principal(user_id=claims["sub"], role=Role(claims["role"]))
    except (jwt.InvalidTokenError, ValueError):
        raise Unauthenticated("Invalid or expired token.")
