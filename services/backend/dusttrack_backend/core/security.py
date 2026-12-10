"""Password hashing and token handling for the LOCAL development auth adapter.

This is deliberately simple and is NOT a production identity system: there is
no account lockout, no password reset and no MFA. Phase 2 replaces it with an
Amazon Cognito JWT adapter (verify tokens against the user pool JWKS).
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import jwt

_PBKDF2_ITERATIONS = 210_000
_ALGORITHM = "HS256"
# Tolerance for clock differences when checking "iat"/"exp". PyJWT rejects a
# token whose "iat" is even 1 s in the future, and wall clocks do step
# backwards (VM clock resync on Docker Desktop/WSL2 was measured at ~3 s; pods
# on different nodes also drift). Without leeway a just-issued token can fail
# with "The token is not yet valid (iat)".
CLOCK_SKEW_LEEWAY_SECONDS = 30


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt, expected = stored.split("$")
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), int(iterations))
    return hmac.compare_digest(digest.hex(), expected)


def create_token(secret: str, user_id: str, role: str, ttl_minutes: int) -> tuple[str, datetime]:
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)
    payload = {"sub": user_id, "role": role, "exp": expires_at, "iat": datetime.now(timezone.utc), "iss": "dusttrack-local"}
    return jwt.encode(payload, secret, algorithm=_ALGORITHM), expires_at


def decode_token(secret: str, token: str) -> dict:
    """Raises jwt.PyJWTError on any invalid, expired or tampered token."""
    return jwt.decode(token, secret, algorithms=[_ALGORITHM], issuer="dusttrack-local",
                      options={"require": ["exp", "sub"]}, leeway=CLOCK_SKEW_LEEWAY_SECONDS)
