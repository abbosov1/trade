import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_market_quote_endpoint(client: AsyncClient):
    """Verify XAUUSD gold quote genuine-offline fail-closed behavior and explicit demo mode contract."""
    # 1. Default genuine mode when feed is disconnected must NOT fabricate synthetic prices
    res_genuine = await client.get("/api/v1/market/quote?symbol=XAUUSD")
    assert res_genuine.status_code == 200
    genuine_data = res_genuine.json()
    assert genuine_data["symbol"] == "XAUUSD"
    assert "session" in genuine_data
    assert genuine_data["provenance"] == "UNAVAILABLE"
    assert genuine_data["feed_state"] == "DISCONNECTED"
    assert genuine_data["is_available"] is False
    assert genuine_data["last_price"] == 0.0
    assert genuine_data["spread"] == 0.0

    # 2. Explicit demo mode returns DISPLAY_ONLY quote with valid gold scale and positive spread
    res_demo = await client.get("/api/v1/market/quote?symbol=XAUUSD&include_demo=true")
    assert res_demo.status_code == 200
    data = res_demo.json()
    assert data["symbol"] == "XAUUSD"
    assert data["provenance"] == "DISPLAY_ONLY"
    assert data["execution_eligible"] is False
    assert data["spread"] > 0
    assert "session" in data
    assert data["last_price"] > 1000.0  # Gold price scale


@pytest.mark.asyncio
async def test_signal_latest_default_wait(client: AsyncClient):
    """Verify default safe WAIT prediction response when model is uninitialized."""
    res = await client.get("/api/v1/signals/latest?symbol=XAUUSD&timeframe=M5")
    assert res.status_code == 200
    data = res.json()
    assert data["decision"] == "WAIT"
    assert "probabilities" in data
    assert data["calibration_method"] == "Platt_Scaling"


@pytest.mark.asyncio
async def test_position_sizing_calculation_gold(client: AsyncClient, trader_auth_headers: dict):
    """
    Verify institutional gold position sizing math:
    Equity = $10,000, Risk = 1% ($100), Entry = $2650.00, SL = $2645.00 ($5.00/oz stop distance).
    Spread = $0.25/oz, Slippage = $0.10/oz, Commission = $5/lot = $0.05/oz.
    Monetary risk/oz = $5.00 + $0.25 + $0.10 + $0.05 = $5.40/oz.
    Position ounces = 100 / 5.40 = 18.518 oz.
    Raw lots = 18.518 / 100 = 0.1851 -> rounded to 0.18 lots (18 troy ounces).
    Estimated loss at SL = 18 * $5.40 = $97.20 <= $100.00.
    """
    res = await client.post(
        "/api/v1/risk/calculate-sizing",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "entry_price": 2650.00,
            "sl_price": 2645.00,
            "side": "BUY",
            "account_equity": 10000.0,
            "risk_pct": 0.01
        }
    )
    assert res.status_code == 200
    data = res.json()
    assert data["is_valid"] is True
    assert data["stop_distance_usd"] == 5.00
    assert data["stop_distance_pips"] == 50.0  # 10 cents = 1 pip
    assert data["rounded_lots"] == 0.18
    assert data["position_ounces"] == 18.0
    assert data["estimated_monetary_loss_at_sl"] <= 100.0


@pytest.mark.asyncio
async def test_position_sizing_gold_stop_too_close_rejected(client: AsyncClient, trader_auth_headers: dict):
    """Verify rejection when gold stop-loss is narrower than $1.50/oz (market noise boundary)."""
    res = await client.post(
        "/api/v1/risk/calculate-sizing",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "entry_price": 2650.00,
            "sl_price": 2649.00,  # $1.00 distance (< $1.50 minimum)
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
    res_trader = await client.post(
        "/api/v1/admin/killswitch?enabled=true",
        headers=trader_auth_headers
    )
    assert res_trader.status_code == 403

    res_admin = await client.post(
        "/api/v1/admin/killswitch?enabled=true",
        headers=admin_auth_headers
    )
    assert res_admin.status_code == 200
    assert res_admin.json()["global_kill_switch_active"] is True
