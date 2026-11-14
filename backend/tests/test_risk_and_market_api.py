import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_market_quote_endpoint(client: AsyncClient):
    """Verify quote and session classification."""
    res = await client.get("/api/v1/market/quote?symbol=EURUSD")
    assert res.status_code == 200
    data = res.json()
    assert data["symbol"] == "EURUSD"
    assert data["spread"] > 0
    assert "session" in data


@pytest.mark.asyncio
async def test_signal_latest_default_wait(client: AsyncClient):
    """Verify default safe WAIT prediction response when model is uninitialized."""
    res = await client.get("/api/v1/signals/latest?symbol=EURUSD&timeframe=M5")
    assert res.status_code == 200
    data = res.json()
    assert data["decision"] == "WAIT"
    assert "probabilities" in data
    assert data["calibration_method"] == "Platt_Scaling"


@pytest.mark.asyncio
async def test_position_sizing_calculation(client: AsyncClient, trader_auth_headers: dict):
    """
    Verify institutional position sizing math:
    Equity = $10,000, Risk = 1% ($100), Entry = 1.0850, SL = 1.0820 (30 pips).
    Pip Value for 1.0 lot = $10/pip.
    Monetary risk/lot = 30 * $10 + $5 comm + $2 slip = $307.
    Raw lots = 100 / 307 = 0.3257 -> rounded to 0.32 lots.
    """
    res = await client.post(
        "/api/v1/risk/calculate-sizing",
        headers=trader_auth_headers,
        json={
            "symbol": "EURUSD",
            "entry_price": 1.0850,
            "sl_price": 1.0820,
            "side": "BUY",
            "account_equity": 10000.0,
            "risk_pct": 0.01
        }
    )
    assert res.status_code == 200
    data = res.json()
    assert data["is_valid"] is True
    assert data["stop_distance_pips"] == 30.0
    assert data["rounded_lots"] == 0.32
    assert data["estimated_monetary_loss_at_sl"] <= 100.0


@pytest.mark.asyncio
async def test_position_sizing_stop_too_close_rejected(client: AsyncClient, trader_auth_headers: dict):
    """Verify rejection when stop-loss is narrower than 3 pips (friction boundary)."""
    res = await client.post(
        "/api/v1/risk/calculate-sizing",
        headers=trader_auth_headers,
        json={
            "symbol": "EURUSD",
            "entry_price": 1.08500,
            "sl_price": 1.08490,  # 1 pip distance
            "side": "BUY"
        }
    )
    assert res.status_code == 200
    data = res.json()
    assert data["is_valid"] is False
    assert "STOP_LOSS_TOO_CLOSE_TO_ENTRY" in data["rejection_reason"]


@pytest.mark.asyncio
async def test_admin_killswitch_rbac(
    client: AsyncClient,
    trader_auth_headers: dict,
    admin_auth_headers: dict
):
    """Verify role-based access control: traders blocked from kill switch, admins permitted."""
    # Trader attempt -> 403 Forbidden
    res_trader = await client.post(
        "/api/v1/admin/killswitch?enabled=true",
        headers=trader_auth_headers
    )
    assert res_trader.status_code == 403

    # Admin attempt -> 200 OK
    res_admin = await client.post(
        "/api/v1/admin/killswitch?enabled=true",
        headers=admin_auth_headers
    )
    assert res_admin.status_code == 200
    assert res_admin.json()["global_kill_switch_active"] is True
