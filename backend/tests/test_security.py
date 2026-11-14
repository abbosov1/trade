import pytest
from datetime import timedelta
from backend.app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password
)


def test_password_hashing():
    """Verify that bcrypt password hashing and verification works securely."""
    raw_password = "InstitutionalTradingPass2026!"
    hashed = hash_password(raw_password)
    assert hashed != raw_password
    assert verify_password(raw_password, hashed) is True
    assert verify_password("WrongPassword!", hashed) is False


def test_jwt_token_lifecycle():
    """Verify that JWT creation, role embedding, and decoding function accurately."""
    user_id = "test-uuid-12345"
    role = "trader"
    token = create_access_token(subject=user_id, role=role)
    payload = decode_access_token(token)
    assert payload["sub"] == user_id
    assert payload["role"] == role
    assert "exp" in payload


def test_jwt_token_expired():
    """Verify that expired JWT tokens raise ValueError."""
    user_id = "expired-user"
    expired_token = create_access_token(
        subject=user_id,
        role="trader",
        expires_delta=timedelta(seconds=-10)
    )
    with pytest.raises(ValueError) as exc:
        decode_access_token(expired_token)
    assert "Invalid or expired token" in str(exc.value)
