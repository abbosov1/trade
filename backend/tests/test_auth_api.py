import pytest
from httpx import AsyncClient
from backend.app.models.user import User


@pytest.mark.asyncio
async def test_user_registration(client: AsyncClient):
    """Verify new user registration with valid email domain."""
    res = await client.post(
        "/api/v1/auth/register",
        json={"email": "new_trader@example.com", "password": "SuperSecurePassword123!"}
    )
    assert res.status_code == 201
    data = res.json()
    assert data["email"] == "new_trader@example.com"
    assert data["role"] == "trader"
    assert "id" in data


@pytest.mark.asyncio
async def test_user_registration_duplicate(client: AsyncClient, test_trader: User):
    """Verify duplicate email rejection."""
    res = await client.post(
        "/api/v1/auth/register",
        json={"email": test_trader.email, "password": "AnyPassword123!"}
    )
    assert res.status_code == 400
    assert "already exists" in res.json()["detail"]


@pytest.mark.asyncio
async def test_login_success(client: AsyncClient, test_trader: User):
    """Verify JSON authentication and JWT issuance."""
    res = await client.post(
        "/api/v1/auth/login",
        json={"email": test_trader.email, "password": "TraderPass123!"}
    )
    assert res.status_code == 200
    data = res.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"


@pytest.mark.asyncio
async def test_login_invalid_password(client: AsyncClient, test_trader: User):
    """Verify incorrect credentials rejection."""
    res = await client.post(
        "/api/v1/auth/login",
        json={"email": test_trader.email, "password": "IncorrectPassword!"}
    )
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_authenticated_me_route(client: AsyncClient, trader_auth_headers: dict):
    """Verify authenticated user profile retrieval."""
    res = await client.get("/api/v1/auth/me", headers=trader_auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["email"] == "trader@institutional-quant.com"


@pytest.mark.asyncio
async def test_unauthenticated_protected_route(client: AsyncClient):
    """Verify access rejection for unauthenticated requests."""
    res = await client.get("/api/v1/auth/me")
    assert res.status_code == 401
