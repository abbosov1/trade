"""
Phase 8: Execution REST API Integration Tests.
Verifies:
1. GET /api/v1/execution/policy: Returns unapproved research assumption policy and fingerprint.
2. POST /api/v1/execution/orders: Dispatches order with risk reservation under local paper boundary.
3. GET /api/v1/execution/orders: Lists chronological orders for user.
4. POST /api/v1/execution/orders/{id}/cancel: Cancels pending order and releases reservation.
5. POST /api/v1/execution/reconcile: Triggers authoritative reconciliation.
6. GET /api/v1/execution/analytics: Computes execution performance and risk metrics.
"""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_get_execution_policy_api(client: AsyncClient, trader_auth_headers: dict):
    """Execution policy endpoint must return version, status, and fingerprint."""
    res = await client.get("/api/v1/execution/policy", headers=trader_auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == "v1.0.0-paper"
    assert data["status"] == "UNVALIDATED_RESEARCH_ASSUMPTION"
    assert data["is_production_approved"] is False
    assert data["execution_mode"] == "LOCAL_SIMULATION_ONLY"
    assert "fingerprint" in data


@pytest.mark.asyncio
async def test_dispatch_and_cancel_paper_order_api(client: AsyncClient, trader_auth_headers: dict):
    """Dispatches order via API and then cancels it."""
    # Dispatch paper order
    dispatch_payload = {
        "symbol": "XAUUSD",
        "side": "BUY",
        "requested_volume": 0.25,
        "entry_price_target": 2650.00,
        "stop_loss_price": 2645.00,
        "take_profit_price": 2660.00,
        "reserved_stop_risk": 125.00,
        "reserved_margin": 331.25,
    }

    res = await client.post("/api/v1/execution/orders", json=dispatch_payload, headers=trader_auth_headers)
    assert res.status_code == 201
    order_data = res.json()
    order_id = order_data["id"]
    assert order_data["symbol"] == "XAUUSD"
    assert order_data["requested_volume"] == 0.25
    assert order_data["execution_mode"] == "LOCAL_SIMULATION"
    assert order_data["status"] == "RESERVED"

    # List orders
    list_res = await client.get("/api/v1/execution/orders", headers=trader_auth_headers)
    assert list_res.status_code == 200
    orders_list = list_res.json()
    assert any(o["id"] == order_id for o in orders_list)

    # Get single order
    get_res = await client.get(f"/api/v1/execution/orders/{order_id}", headers=trader_auth_headers)
    assert get_res.status_code == 200
    assert get_res.json()["id"] == order_id

    # Cancel order
    cancel_res = await client.post(f"/api/v1/execution/orders/{order_id}/cancel", headers=trader_auth_headers)
    assert cancel_res.status_code == 200
    cancelled_data = cancel_res.json()
    assert cancelled_data["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_reconciliation_api(client: AsyncClient, trader_auth_headers: dict):
    """Triggers reconciliation endpoint and receives audit report."""
    res = await client.post("/api/v1/execution/reconcile", headers=trader_auth_headers)
    assert res.status_code == 200
    rec_data = res.json()
    assert "is_reconciled" in rec_data
    assert "checked_at" in rec_data
    assert "orders_checked" in rec_data


@pytest.mark.asyncio
async def test_execution_analytics_api(client: AsyncClient, trader_auth_headers: dict):
    """Fetches execution analytics metrics."""
    res = await client.get("/api/v1/execution/analytics", headers=trader_auth_headers)
    assert res.status_code == 200
    analytics_data = res.json()
    assert "total_orders" in analytics_data
    assert "fill_ratio" in analytics_data
    assert analytics_data["execution_mode"] == "LOCAL_SIMULATION_ONLY"
    assert analytics_data["risk_adjusted_performance"] == "METRIC_UNAVAILABLE_INSUFFICIENT_OBSERVATIONS"
