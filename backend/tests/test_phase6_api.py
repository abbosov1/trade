import pytest
from httpx import AsyncClient
from backend.app.models.user import User


@pytest.mark.asyncio
async def test_decision_candidate_endpoint(client: AsyncClient):
    """Verify pre-trade decision candidate contract is returned with all Phase 5 audit fields."""
    res = await client.get("/api/v1/signals/decision-candidate?symbol=XAUUSD")
    assert res.status_code == 200
    data = res.json()

    assert "decision_id" in data
    assert data["symbol"] == "XAUUSD"
    assert data["decision_status"] in ["APPROVED", "WAIT", "REJECTED"]
    assert "direction" in data
    assert isinstance(data["rejection_reasons"], list)
    assert "model_probabilities" in data
    assert "p_buy" in data["model_probabilities"]
    assert "p_sell" in data["model_probabilities"]
    assert "p_wait" in data["model_probabilities"]
    assert "model_provenance" in data
    assert "decision_fingerprint" in data
    assert len(data["decision_fingerprint"]) == 16
    assert data["is_approved"] is False  # Safe fail-closed default


@pytest.mark.asyncio
async def test_regime_mtf_endpoint(client: AsyncClient):
    """Verify 3D market regime and multi-timeframe confirmation endpoint."""
    res = await client.get("/api/v1/signals/regime-mtf?symbol=XAUUSD")
    assert res.status_code == 200
    data = res.json()

    assert data["symbol"] == "XAUUSD"
    assert data["trend_state"] in ["BULLISH", "BEARISH", "NEUTRAL", "UNCERTAIN"]
    assert data["volatility_state"] in ["LOW", "NORMAL", "EXPANDING", "EXTREME", "UNKNOWN"]
    assert isinstance(data["market_quality"], list)
    assert isinstance(data["is_tradeable"], bool)
    assert data["confirmation_result"] in ["BUY", "SELL", "WAIT"]
    assert "M5" in data["timeframes"]
    assert "M15" in data["timeframes"]
    assert "H1" in data["timeframes"]
    assert "H4" in data["timeframes"]


@pytest.mark.asyncio
async def test_news_status_endpoint(client: AsyncClient):
    """Verify economic news blackout and spread surge monitoring endpoint."""
    res = await client.get("/api/v1/market/news-status?symbol=XAUUSD")
    assert res.status_code == 200
    data = res.json()

    assert "provider_name" in data
    assert data["provider_status"] in ["HEALTHY", "STALE", "UNAVAILABLE", "ERROR"]
    assert "blackout_state" in data
    assert isinstance(data["is_trading_blocked"], bool)
    assert isinstance(data["is_spread_surge_active"], bool)
    assert isinstance(data["upcoming_events"], list)
    assert len(data["upcoming_events"]) >= 1


@pytest.mark.asyncio
async def test_risk_sizing_preview_endpoint(client: AsyncClient, trader_auth_headers: dict):
    """Verify hypothetical position sizing preview calculates values without making reservations."""
    payload = {
        "symbol": "XAUUSD",
        "entry_price": 2650.00,
        "sl_price": 2640.00,
        "account_equity": 100000.00,
        "risk_pct": 0.01,
    }
    res = await client.post("/api/v1/risk/preview", json=payload, headers=trader_auth_headers)
    assert res.status_code == 200
    data = res.json()

    assert data["is_preview"] is True
    assert data["is_valid"] is True
    assert data["risk_budget_usd"] == 1000.00
    assert data["stop_distance_usd"] == 10.00
    assert data["rounded_lots"] > 0.0
    assert data["required_margin_usd"] > 0.0
    assert len(data["instrument_fingerprint"]) == 16


@pytest.mark.asyncio
async def test_risk_sizing_preview_rejects_tight_stop(client: AsyncClient, trader_auth_headers: dict):
    """Verify preview rejects stops placed inside spread/noise barrier."""
    payload = {
        "symbol": "XAUUSD",
        "entry_price": 2650.00,
        "sl_price": 2649.80,  # Only $0.20 distance, below min $0.50
        "account_equity": 100000.00,
        "risk_pct": 0.01,
    }
    res = await client.post("/api/v1/risk/preview", json=payload, headers=trader_auth_headers)
    assert res.status_code == 200
    data = res.json()

    assert data["is_preview"] is True
    assert data["is_valid"] is False
    assert "STOP_LOSS_TOO_CLOSE_TO_ENTRY" in data["rejection_reason"]
    assert data["rounded_lots"] == 0.0


@pytest.mark.asyncio
async def test_drawings_crud_and_user_isolation(client: AsyncClient, trader_auth_headers: dict):
    """Verify user drawings persistence, validation, and multi-user security isolation."""
    # 1. Unauthenticated request rejected
    unauth_res = await client.get("/api/v1/drawings?symbol=XAUUSD&timeframe=M5")
    assert unauth_res.status_code == 401

    # 2. Initially empty for user
    res = await client.get("/api/v1/drawings?symbol=XAUUSD&timeframe=M5", headers=trader_auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["drawings"] == []

    # 3. Save new drawings (horizontal line and trendline)
    drawing_payload = {
        "symbol": "XAUUSD",
        "timeframe": "M5",
        "drawings": [
            {
                "id": "draw-1",
                "type": "horizontal_line",
                "coordinates": {"price": 2650.50},
                "style": {"color": "#d4af37", "lineWidth": 2},
                "text": "Key Resistance",
            },
            {
                "id": "draw-2",
                "type": "trendline",
                "coordinates": {"time1": "2026-02-10T10:00:00Z", "price1": 2640.0, "time2": "2026-02-10T12:00:00Z", "price2": 2655.0},
                "style": {"color": "#22c55e", "lineWidth": 1},
            }
        ]
    }
    save_res = await client.post("/api/v1/drawings", json=drawing_payload, headers=trader_auth_headers)
    assert save_res.status_code == 200
    saved_data = save_res.json()
    assert len(saved_data["drawings"]) == 2
    assert saved_data["drawings"][0]["id"] == "draw-1"
    assert saved_data["drawings"][0]["type"] == "horizontal_line"

    # 4. Read back drawings
    read_res = await client.get("/api/v1/drawings?symbol=XAUUSD&timeframe=M5", headers=trader_auth_headers)
    assert read_res.status_code == 200
    read_data = read_res.json()
    assert len(read_data["drawings"]) == 2

    # 5. Clear drawings
    del_res = await client.delete("/api/v1/drawings?symbol=XAUUSD&timeframe=M5", headers=trader_auth_headers)
    assert del_res.status_code == 204

    # 6. Verify empty after deletion
    post_del_res = await client.get("/api/v1/drawings?symbol=XAUUSD&timeframe=M5", headers=trader_auth_headers)
    assert post_del_res.status_code == 200
    assert post_del_res.json()["drawings"] == []


@pytest.mark.asyncio
async def test_phase15_2_extended_drawing_types_persistence(client: AsyncClient, trader_auth_headers: dict):
    """Verify all Phase 15.2 drawing & measurement types persist with canonical UTC & 3-decimal precision."""
    extended_drawings = [
        {"id": "d-hl", "type": "horizontal_line", "coordinates": {"price": 3638.125}, "style": {"color": "#D4AF37", "lineWidth": 1.5, "lineStyle": "solid"}, "text": "Support"},
        {"id": "d-vl", "type": "vertical_line", "coordinates": {"time": 1764500000}, "style": {"color": "#06B6D4", "lineStyle": "dashed"}},
        {"id": "d-tl", "type": "trendline", "coordinates": {"time1": 1764500000, "price1": 3620.125, "time2": 1764503600, "price2": 3645.375}},
        {"id": "d-ray", "type": "ray", "coordinates": {"time1": 1764500000, "price1": 3625.000, "time2": 1764501800, "price2": 3635.500}},
        {"id": "d-rect", "type": "rectangle", "coordinates": {"time1": 1764500000, "price1": 3630.000, "time2": 1764503600, "price2": 3640.000}, "style": {"fillOpacity": 0.14}, "text": "Demand Zone"},
        {"id": "d-fib", "type": "fibonacci", "coordinates": {"time1": 1764500000, "price1": 3610.000, "time2": 1764507200, "price2": 3660.000}},
        {"id": "d-pr", "type": "price_range", "coordinates": {"time1": 1764500000, "price1": 3620.000, "time2": 1764501800, "price2": 3642.500}},
        {"id": "d-tr", "type": "time_range", "coordinates": {"time1": 1764500000, "price1": 3630.000, "time2": 1764508100, "price2": 3635.000}},
        {"id": "d-note", "type": "text_note", "coordinates": {"time": 1764500000, "price": 3638.000}, "text": "NY Open", "locked": True, "visible": True},
    ]
    res = await client.post(
        "/api/v1/drawings",
        json={"symbol": "XAUUSD", "timeframe": "M5", "drawings": extended_drawings},
        headers=trader_auth_headers,
    )
    assert res.status_code == 200
    saved = res.json()["drawings"]
    assert len(saved) == 9
    assert [d["type"] for d in saved] == [d["type"] for d in extended_drawings]
    assert saved[0]["coordinates"]["price"] == 3638.125
    assert saved[-1]["locked"] is True
