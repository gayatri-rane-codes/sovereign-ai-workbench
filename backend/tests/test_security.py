"""Unit tests for Argon2id password hashing and PyJWT access token utilities."""

from datetime import timedelta

import jwt
import pytest

from app.core.config import Settings
from app.core.security import (
    TokenValidationError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_hash_password_uses_argon2id_and_unique_salts() -> None:
    """Password hashing produces Argon2id digests with per-hash random salts."""
    plain = "IndustrialStrongPass123"
    hash_one = hash_password(plain)
    hash_two = hash_password(plain)

    assert hash_one.startswith("$argon2id$")
    assert hash_two.startswith("$argon2id$")
    assert hash_one != hash_two
    assert plain not in hash_one


def test_verify_password_accepts_match_and_rejects_mismatch() -> None:
    """Password verification succeeds only for the matching plaintext password."""
    plain = "CorrectPass456!"
    hashed = hash_password(plain)

    assert verify_password(plain, hashed) is True
    assert verify_password("WrongPass456!", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password(plain, "not-a-valid-argon2-hash") is False


def test_hash_password_rejects_empty_or_whitespace() -> None:
    """Empty or whitespace-only passwords raise ValueError."""
    with pytest.raises(ValueError, match="empty"):
        hash_password("")
    with pytest.raises(ValueError, match="empty"):
        hash_password("    ")


def test_jwt_create_and_decode_roundtrip(valid_test_settings: Settings) -> None:
    """Access tokens include sub/exp/role claims and validate cleanly."""
    token, expires_in = create_access_token(
        subject="11111111-1111-1111-1111-111111111111",
        role="ENGINEER",
        settings=valid_test_settings,
    )
    assert expires_in == valid_test_settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60

    claims = decode_access_token(token, valid_test_settings)
    assert claims["sub"] == "11111111-1111-1111-1111-111111111111"
    assert claims["role"] == "ENGINEER"
    assert isinstance(claims["exp"], int)


def test_jwt_rejects_expired_token(valid_test_settings: Settings) -> None:
    """Expired JWT tokens are rejected with TokenValidationError."""
    expired_token, _ = create_access_token(
        subject="11111111-1111-1111-1111-111111111111",
        role="VIEWER",
        settings=valid_test_settings,
        expires_delta=timedelta(seconds=-10),
    )

    with pytest.raises(TokenValidationError, match="Invalid or expired"):
        decode_access_token(expired_token, valid_test_settings)


def test_jwt_rejects_invalid_signature_and_tampering(
    valid_test_settings: Settings,
) -> None:
    """Tokens signed with another secret or modified payloads fail signature check."""
    other_secret_token = jwt.encode(
        {
            "sub": "11111111-1111-1111-1111-111111111111",
            "role": "ADMIN",
            "exp": 9999999999,
        },
        "completely-different-jwt-secret-key-123456",
        algorithm="HS256",
    )

    with pytest.raises(TokenValidationError):
        decode_access_token(other_secret_token, valid_test_settings)

    valid_token, _ = create_access_token(
        subject="11111111-1111-1111-1111-111111111111",
        role="VIEWER",
        settings=valid_test_settings,
    )
    header, payload, signature = valid_token.split(".")
    tampered_sig = ("A" if signature[0] != "A" else "B") + signature[1:]
    with pytest.raises(TokenValidationError):
        decode_access_token(f"{header}.{payload}.{tampered_sig}", valid_test_settings)


def test_jwt_rejects_malformed_or_missing_sub_tokens(
    valid_test_settings: Settings,
) -> None:
    """Malformed strings, empty tokens, or tokens missing `sub` are rejected."""
    for bad_token in ("", "   ", "not.a.jwt", "abc.def"):
        with pytest.raises(TokenValidationError):
            decode_access_token(bad_token, valid_test_settings)

    missing_sub = jwt.encode(
        {"role": "ADMIN", "exp": 9999999999},
        valid_test_settings.JWT_SECRET_KEY.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(TokenValidationError):
        decode_access_token(missing_sub, valid_test_settings)
