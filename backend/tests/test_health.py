import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_root_endpoint(client: AsyncClient):
    """Verify root endpoint provides status and API metadata."""
    res = await client.get("/")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "operational"
    assert "/api/v1" in data["v1_api"]


@pytest.mark.asyncio
async def test_health_check(client: AsyncClient):
    """Verify general platform health check."""
    res = await client.get("/api/v1/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "online"
    assert data["trading_mode"] == "paper"
    assert data["zero_budget_enforced"] is True


@pytest.mark.asyncio
async def test_liveness_probe(client: AsyncClient):
    """Verify process liveness probe."""
    res = await client.get("/api/v1/health/live")
    assert res.status_code == 200
    assert res.json() == {"status": "alive"}


@pytest.mark.asyncio
async def test_readiness_probe(client: AsyncClient):
    """Verify database readiness probe."""
    res = await client.get("/api/v1/health/ready")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ready"
    assert data["database"]["status"] == "healthy"
    assert data["primary_symbol"] == "EURUSD"
