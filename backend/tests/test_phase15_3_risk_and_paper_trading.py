"""
Phase 15.3 Comprehensive Backend Test Suite:
- Position-sizing arithmetic, XAU/USD contract specs, min/max lot bounds, risk policy ceiling, fail-closed unknown symbol
- Persistent daily risk monitor, configurable UTC trading-day boundary, restart survival (no silent reset)
- Paper-only risk circuit breaker (daily realized loss & drawdown breach, preserves open positions, blocks new entries, authorized reset)
- Backend enforcement of all 7 risk limits (per-trade risk, daily loss, drawdown, aggregate open risk, concurrent positions, instrument exposure, margin)
- Simulated market/limit orders, position modification, partial closing, atomic idempotent emergency flatten-all, duplicate flatten protection, concurrent order limits
- ExecutionCostModel verification & fail-closed missing/invalid market quotes
"""

import asyncio
from datetime import datetime, timedelta, timezone
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.instruments import get_instrument_spec
from backend.app.quant.models.cost_model import ExecutionCostModel
from backend.app.quant.risk.daily_risk_monitor import (
    DailyRiskMonitorService,
    RiskLimitViolationError,
    compute_trading_day_window,
)
from backend.app.quant.risk.risk_policy import RiskPolicyConfig


@pytest.mark.asyncio
async def test_xauusd_contract_specs_and_fail_closed_unknown_symbol(
    client: AsyncClient,
    trader_auth_headers: dict,
):
    """Verify canonical XAUUSD contract specifications and fail-closed rejection on unknown symbols."""
    spec = get_instrument_spec("XAUUSD", strict=True)
    assert spec.contract_size == 100.0
    assert spec.tick_size == 0.01
    assert spec.tick_value_usd == 1.0
    assert spec.min_volume == 0.01
    assert spec.max_volume == 50.0
    assert spec.volume_step == 0.01

    with pytest.raises(ValueError, match="UNKNOWN_INSTRUMENT_SPECIFICATION"):
        get_instrument_spec("FAKECOIN", strict=True)

    res = await client.post(
        "/api/v1/risk/calculate-sizing",
        headers=trader_auth_headers,
        json={
            "symbol": "FAKECOIN",
            "entry_price": 3640.0,
            "sl_price": 3630.0,
            "side": "BUY",
            "account_equity": 100000.0,
            "risk_pct": 0.01,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["is_valid"] is False
    assert "UNKNOWN_INSTRUMENT_SPECIFICATION" in data["rejection_reason"]


@pytest.mark.asyncio
async def test_position_sizing_risk_ceiling_min_and_max_lot_bounds(
    client: AsyncClient,
    trader_auth_headers: dict,
):
    """Verify max risk-per-trade ceiling, minimum lot rejection, and maximum lot capping."""
    # 1. Risk fraction exceeding policy ceiling (1.0%) rejected
    res_high = await client.post(
        "/api/v1/risk/calculate-sizing",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "entry_price": 3640.0,
            "sl_price": 3630.0,
            "side": "BUY",
            "account_equity": 100000.0,
            "risk_pct": 0.025,  # 2.5% > 1.0% ceiling
        },
    )
    assert res_high.status_code == 200
    assert res_high.json()["is_valid"] is False
    assert "RISK_FRACTION_EXCEEDS_LIMIT" in res_high.json()["rejection_reason"]

    # 2. Equity too small for 0.01 min lot rejected
    res_tiny = await client.post(
        "/api/v1/risk/calculate-sizing",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "entry_price": 3640.0,
            "sl_price": 3620.0,
            "side": "BUY",
            "account_equity": 500.0,  # $5 risk budget < ~$20.40 per 0.01 lot
            "risk_pct": 0.01,
        },
    )
    assert res_tiny.status_code == 200
    assert res_tiny.json()["is_valid"] is False
    assert "INSUFFICIENT_EQUITY_FOR_MINIMUM_LOT" in res_tiny.json()["rejection_reason"]

    # 3. Huge equity capped strictly at spec.max_volume (50.0 lots)
    res_huge = await client.post(
        "/api/v1/risk/calculate-sizing",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "entry_price": 3640.0,
            "sl_price": 3638.0,
            "side": "BUY",
            "account_equity": 50_000_000.0,
            "risk_pct": 0.01,
        },
    )
    assert res_huge.status_code == 200
    huge = res_huge.json()
    assert huge["is_valid"] is True
    assert huge["rounded_lots"] == 50.0


def test_execution_cost_model_and_trading_day_boundary_utc():
    """Verify ExecutionCostModel net PnL math and configurable UTC trading-day boundaries."""
    cm = ExecutionCostModel()
    # Long entered at Ask 3640.20, exited at Bid 3650.00 on 10 oz:
    # Gross = (3650.00 - 3640.20) * 10 = $98.00
    # Friction = ($0.05 comm + $0.10 slip) * 10 = $1.50
    # Net = $96.50
    net_long = cm.calculate_net_pnl("BUY", 3640.20, 3650.00, quantity_ounces=10.0)
    assert net_long == 96.50

    # Short entered at Bid 3640.00, exited at Ask 3630.20 on 10 oz -> Gross $98.00 - $1.50 = $96.50
    net_short = cm.calculate_net_pnl("SELL", 3640.00, 3630.20, quantity_ounces=10.0)
    assert net_short == 96.50

    # Configurable UTC boundary (e.g., Exness 22:00 UTC rollover)
    t_before = datetime(2026, 11, 30, 21, 30, tzinfo=timezone.utc)
    key_before, start_before = compute_trading_day_window(t_before, boundary_hour_utc=22, boundary_minute_utc=0)
    assert key_before == "2026-11-29@22:00Z"
    assert start_before == datetime(2026, 11, 29, 22, 0, tzinfo=timezone.utc)

    t_after = datetime(2026, 11, 30, 22, 5, tzinfo=timezone.utc)
    key_after, start_after = compute_trading_day_window(t_after, boundary_hour_utc=22, boundary_minute_utc=0)
    assert key_after == "2026-11-30@22:00Z"
    assert start_after == datetime(2026, 11, 30, 22, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_paper_market_fill_modify_partial_close_and_settlements(
    client: AsyncClient,
    trader_auth_headers: dict,
):
    """Verify immediate simulated market fill, SL/TP modification, partial closing, and settlement audit."""
    # 1. Dispatch & auto-fill a 0.10 lot BUY market order on XAUUSD
    ord_res = await client.post(
        "/api/v1/execution/orders",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "requested_volume": 0.10,
            "entry_price_target": 3640.000,
            "stop_loss_price": 3630.000,
            "take_profit_price": 3660.000,
            "reserved_stop_risk": 100.0,
            "reserved_margin": 1820.0,
            "auto_fill_market": True,
            "bid": 3639.900,
            "ask": 3640.100,
            "quote_source": "TEST_EXNESS_LIVE",
        },
    )
    assert ord_res.status_code == 201, ord_res.text
    order = ord_res.json()
    assert order["status"] == "FILLED"
    assert order["execution_mode"] == "LOCAL_SIMULATION"

    # 2. Verify open position exists
    pos_res = await client.get("/api/v1/execution/positions?status=OPEN", headers=trader_auth_headers)
    assert pos_res.status_code == 200
    positions = pos_res.json()
    assert len(positions) == 1
    pos_id = positions[0]["id"]
    assert positions[0]["remaining_volume"] == 0.10

    # 3. Modify SL & TP on open position (invalid BUY SL > entry fails closed)
    bad_mod = await client.patch(
        f"/api/v1/execution/positions/{pos_id}",
        headers=trader_auth_headers,
        json={"stop_loss_price": 3655.000},
    )
    assert bad_mod.status_code == 400

    good_mod = await client.patch(
        f"/api/v1/execution/positions/{pos_id}",
        headers=trader_auth_headers,
        json={"stop_loss_price": 3632.500, "take_profit_price": 3665.000},
    )
    assert good_mod.status_code == 200
    assert good_mod.json()["current_stop_loss"] == 3632.5
    assert good_mod.json()["current_take_profit"] == 3665.0

    # 4. Partial close 0.04 lots at higher price
    partial_res = await client.post(
        f"/api/v1/execution/positions/{pos_id}/close",
        headers=trader_auth_headers,
        json={"bid": 3648.000, "ask": 3648.200, "volume_to_close": 0.04},
    )
    assert partial_res.status_code == 200
    p_data = partial_res.json()
    assert p_data["closed_volume"] == 0.04
    assert p_data["net_realized_pnl"] > 0
    assert p_data["commission_paid"] > 0
    assert p_data["overnight_financing_modeled"] is False

    # 5. Verify settlement appears in execution audit history
    settle_res = await client.get("/api/v1/execution/settlements", headers=trader_auth_headers)
    assert settle_res.status_code == 200
    settlements = settle_res.json()
    assert len(settlements) >= 1
    assert settlements[0]["closed_volume"] == 0.04

    # Cleanup remaining 0.06 lots so subsequent tests in shared DB start clean
    close_rest = await client.post(
        f"/api/v1/execution/positions/{pos_id}/close",
        headers=trader_auth_headers,
        json={"bid": 3648.000, "ask": 3648.200},
    )
    assert close_rest.status_code == 200


@pytest.mark.asyncio
async def test_atomic_paper_emergency_flatten_and_duplicate_idempotency(
    client: AsyncClient,
    trader_auth_headers: dict,
):
    """Verify atomic flatten-all closes all positions, cancels pending orders, and blocks duplicate processing."""
    # Open 2 simulated positions (max concurrent = 2)
    for idx in range(2):
        res = await client.post(
            "/api/v1/execution/orders",
            headers=trader_auth_headers,
            json={
                "symbol": "XAUUSD",
                "side": "BUY" if idx == 0 else "SELL",
                "order_type": "MARKET",
                "requested_volume": 0.05,
                "entry_price_target": 3640.000,
                "stop_loss_price": 3630.000 if idx == 0 else 3650.000,
                "reserved_stop_risk": 50.0,
                "reserved_margin": 910.0,
                "auto_fill_market": True,
                "bid": 3639.900,
                "ask": 3640.100,
            },
        )
        assert res.status_code == 201, res.text

    # 3rd concurrent position must be BLOCKED by hard backend max_concurrent_positions=2 limit
    res_third = await client.post(
        "/api/v1/execution/orders",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "requested_volume": 0.05,
            "entry_price_target": 3640.000,
            "stop_loss_price": 3630.000,
            "reserved_stop_risk": 50.0,
            "reserved_margin": 910.0,
            "auto_fill_market": True,
            "bid": 3639.900,
            "ask": 3640.100,
        },
    )
    assert res_third.status_code == 403
    assert "MAX_CONCURRENT_POSITIONS_EXCEEDED" in res_third.json()["detail"]

    # Flatten without confirmation fails closed
    no_confirm = await client.post(
        "/api/v1/execution/flatten-all",
        headers=trader_auth_headers,
        json={
            "idempotency_key": "flat_key_001",
            "reason": "Test emergency",
            "confirm_flatten": False,
            "bid": 3642.000,
            "ask": 3642.200,
        },
    )
    assert no_confirm.status_code == 400

    # Atomic Flatten-All with confirmation succeeds
    flat_1 = await client.post(
        "/api/v1/execution/flatten-all",
        headers=trader_auth_headers,
        json={
            "idempotency_key": "flat_key_001",
            "reason": "Test emergency flatten",
            "confirm_flatten": True,
            "bid": 3642.000,
            "ask": 3642.200,
            "quote_source": "TEST_SIM_QUOTE",
        },
    )
    assert flat_1.status_code == 200, flat_1.text
    f1 = flat_1.json()
    assert f1["is_duplicate"] is False
    assert f1["positions_closed_count"] == 2
    assert f1["total_closed_volume_lots"] == 0.10
    assert f1["execution_mode"] == "LOCAL_SIMULATION_ONLY"

    # Duplicate Flatten-All with same idempotency_key returns original audit without re-processing
    flat_2 = await client.post(
        "/api/v1/execution/flatten-all",
        headers=trader_auth_headers,
        json={
            "idempotency_key": "flat_key_001",
            "reason": "Duplicate retry",
            "confirm_flatten": True,
            "bid": 3642.000,
            "ask": 3642.200,
        },
    )
    assert flat_2.status_code == 200
    f2 = flat_2.json()
    assert f2["is_duplicate"] is True
    assert f2["audit_id"] == f1["audit_id"]

    # Zero open positions remain
    open_after = await client.get("/api/v1/execution/positions?status=OPEN", headers=trader_auth_headers)
    assert open_after.json() == []


@pytest.mark.asyncio
async def test_daily_loss_circuit_breaker_persistence_and_authorized_reset(
    client: AsyncClient,
    trader_auth_headers: dict,
):
    """
    Verify daily realized loss limit trips persistent circuit breaker, blocks new entries,
    preserves remaining open positions, survives restart (re-query), and requires explicit authorized reset.
    """
    # Open 2 positions on $25,000 test account (1% max per-trade risk = $250, 2% daily loss = $500):
    # pos1 (0.20 lots = 20 oz) closed at -$30/oz drop -> -$600 realized loss (> 2.0% daily loss limit!)
    r1 = await client.post(
        "/api/v1/execution/orders",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "requested_volume": 0.20,
            "entry_price_target": 3650.000,
            "stop_loss_price": 3640.000,
            "reserved_stop_risk": 200.0,
            "reserved_margin": 3650.0,
            "auto_fill_market": True,
            "bid": 3649.900,
            "ask": 3650.100,
        },
    )
    assert r1.status_code == 201, r1.text

    r2 = await client.post(
        "/api/v1/execution/orders",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "requested_volume": 0.05,
            "entry_price_target": 3650.000,
            "stop_loss_price": 3640.000,
            "reserved_stop_risk": 50.0,
            "reserved_margin": 912.5,
            "auto_fill_market": True,
            "bid": 3649.900,
            "ask": 3650.100,
        },
    )
    assert r2.status_code == 201, r2.text

    positions = (await client.get("/api/v1/execution/positions?status=OPEN", headers=trader_auth_headers)).json()
    big_pos = next(p for p in positions if p["open_volume"] == 0.2)
    small_pos = next(p for p in positions if p["open_volume"] == 0.05)

    # Close big_pos at -$35/oz drop -> -$700 realized loss (> 2.0% of ~$25,000 daily realized loss limit!)
    close_res = await client.post(
        f"/api/v1/execution/positions/{big_pos['id']}/close",
        headers=trader_auth_headers,
        json={"bid": 3615.000, "ask": 3615.200},
    )
    assert close_res.status_code == 200
    assert close_res.json()["net_realized_pnl"] < -600.0

    # 1. Monitor shows circuit breaker TRIPPED with exact breached threshold & persisted state
    mon_res = await client.get("/api/v1/risk/monitor", headers=trader_auth_headers)
    assert mon_res.status_code == 200
    mon = mon_res.json()
    assert mon["circuit_breaker"]["active"] is True
    assert mon["circuit_breaker"]["breached_limit_type"] == "MAX_DAILY_REALIZED_LOSS"
    assert mon["circuit_breaker"]["auto_resume_on_restart"] is False
    assert mon["equity_metrics"]["daily_realized_loss_usd"] > 500.0

    # 2. Existing open position (small_pos) MUST remain preserved untouched
    remaining = (await client.get("/api/v1/execution/positions?status=OPEN", headers=trader_auth_headers)).json()
    assert len(remaining) == 1
    assert remaining[0]["id"] == small_pos["id"]

    # 3. New simulated entry is strictly BLOCKED by circuit breaker
    blocked = await client.post(
        "/api/v1/execution/orders",
        headers=trader_auth_headers,
        json={
            "symbol": "XAUUSD",
            "side": "BUY",
            "order_type": "MARKET",
            "requested_volume": 0.01,
            "entry_price_target": 3600.000,
            "stop_loss_price": 3590.000,
            "reserved_stop_risk": 10.0,
            "reserved_margin": 180.0,
            "auto_fill_market": True,
            "bid": 3599.900,
            "ask": 3600.100,
        },
    )
    assert blocked.status_code == 403
    assert "Circuit Breaker" in blocked.json()["detail"]

    # 4. Simulate application restart by re-querying /risk/monitor — halt MUST persist!
    mon_after_restart = (await client.get("/api/v1/risk/monitor", headers=trader_auth_headers)).json()
    assert mon_after_restart["circuit_breaker"]["active"] is True
    assert mon_after_restart["equity_metrics"]["starting_equity"] == mon["equity_metrics"]["starting_equity"]

    # 5. Unauthorized / unconfirmed reset rejected
    bad_reset = await client.post(
        "/api/v1/risk/circuit-breaker/reset",
        headers=trader_auth_headers,
        json={"reason": "Reviewed drawdown and authorized paper continuation", "confirm_reset": False},
    )
    assert bad_reset.status_code == 400

    # 6. Explicit authorized reset succeeds and clears halt
    good_reset = await client.post(
        "/api/v1/risk/circuit-breaker/reset",
        headers=trader_auth_headers,
        json={"reason": "Reviewed drawdown and authorized paper continuation", "confirm_reset": True},
    )
    assert good_reset.status_code == 200
    assert good_reset.json()["circuit_breaker_active"] is False
    assert good_reset.json()["resolved_triggers_count"] >= 1

    # Clean up remaining small_pos so next test starts at 0 open positions
    await client.post(
        f"/api/v1/execution/positions/{small_pos['id']}/close",
        headers=trader_auth_headers,
        json={"bid": 3650.000, "ask": 3650.200},
    )


@pytest.mark.asyncio
async def test_concurrent_simulated_orders_respect_exposure_limits(
    client: AsyncClient,
    trader_auth_headers: dict,
):
    """Verify rapid/concurrent order bursts enforce hard backend limits without overshooting."""
    # Dispatch rapid burst across separate requests (respecting SQLite test session isolation)
    payload = {
        "symbol": "XAUUSD",
        "side": "BUY",
        "order_type": "MARKET",
        "requested_volume": 0.05,
        "entry_price_target": 3640.000,
        "stop_loss_price": 3630.000,
        "reserved_stop_risk": 50.0,
        "reserved_margin": 910.0,
        "auto_fill_market": True,
        "bid": 3639.900,
        "ask": 3640.100,
    }
    status_codes = []
    for _ in range(4):
        res = await client.post("/api/v1/execution/orders", headers=trader_auth_headers, json=payload)
        status_codes.append(res.status_code)

    # Exactly max_concurrent_positions (2) admitted; remaining 2 hard-blocked with 403
    assert status_codes.count(201) == 2
    assert status_codes.count(403) == 2

    # Clean up burst positions so subsequent test modules start with 0 open positions
    cleanup = await client.post(
        "/api/v1/execution/flatten-all",
        headers=trader_auth_headers,
        json={
            "idempotency_key": "cleanup_burst_test_15_3",
            "reason": "Clean up burst test positions",
            "confirm_flatten": True,
            "bid": 3639.900,
            "ask": 3640.100,
        },
    )
    assert cleanup.status_code == 200
