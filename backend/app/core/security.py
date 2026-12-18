"""Password hashing (Argon2id via pwdlib) and JWT utilities (PyJWT)."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from jwt import InvalidTokenError
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.config import Settings

ALLOWED_JWT_ALGORITHMS = frozenset({"HS256", "HS384", "HS512"})

_password_hasher = PasswordHash((Argon2Hasher(),))
# Pre-computed Argon2id hash used to equalize timing when login emails are unknown.
_DUMMY_PASSWORD_HASH = _password_hasher.hash("sovereign-workbench-timing-guard")


class TokenValidationError(Exception):
    """Raised when an access token is missing, expired, malformed, or untrusted."""


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    if not plain_password or not plain_password.strip():
        raise ValueError("Password must not be empty.")
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against an Argon2id hash safely."""
    if not plain_password or not hashed_password:
        return False
    try:
        return bool(_password_hasher.verify(plain_password, hashed_password))
    except Exception:
        return False


def verify_dummy_password(plain_password: str) -> None:
    """Run constant-work verification against a dummy hash for unknown accounts."""
    verify_password(plain_password, _DUMMY_PASSWORD_HASH)


def create_access_token(
    *,
    subject: str,
    role: str,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Create a signed JWT access token returning `(token, expires_in_seconds)`."""
    algorithm = settings.JWT_ALGORITHM.strip().upper()
    if algorithm not in ALLOWED_JWT_ALGORITHMS:
        raise ValueError(f"Unsupported JWT algorithm: {algorithm}")

    now = datetime.now(tz=UTC)
    ttl = (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    expire_at = now + ttl
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(expire_at.timestamp()),
        "jti": str(uuid.uuid4()),
    }
    encoded = jwt.encode(
        payload,
        settings.JWT_SECRET_KEY.get_secret_value(),
        algorithm=algorithm,
    )
    return encoded, max(int(ttl.total_seconds()), 0)


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Decode and strictly validate a JWT access token without logging secrets."""
    algorithm = settings.JWT_ALGORITHM.strip().upper()
    if algorithm not in ALLOWED_JWT_ALGORITHMS:
        raise TokenValidationError("Token algorithm configuration is invalid.")

    if not token or not token.strip():
        raise TokenValidationError("Access token is missing.")

    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY.get_secret_value(),
            algorithms=[algorithm],
            options={"require": ["sub", "exp"]},
        )
    except InvalidTokenError as exc:
        raise TokenValidationError("Invalid or expired access token.") from exc

    if not isinstance(payload.get("sub"), str) or not payload["sub"].strip():
        raise TokenValidationError("Token subject is missing.")

    return payload
