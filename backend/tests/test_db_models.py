from datetime import datetime, timezone
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.models.candle import Candle
from backend.app.models.drawing import UserDrawing
from backend.app.models.model_registry import ModelRegistry
from backend.app.models.risk_event import RiskEvent
from backend.app.models.signal import Signal
from backend.app.models.trade import Trade
from backend.app.models.user import User


@pytest.mark.asyncio
async def test_create_and_query_user(db_session: AsyncSession):
    """Verify user persistence and retrieval."""
    user = User(
        email="test_model@example.com",
        hashed_password="fakehashstring",
        role="trader",
        default_balance=15000.0,
        default_risk_pct=0.015
    )
    db_session.add(user)
    await db_session.flush()

    stmt = select(User).where(User.email == "test_model@example.com")
    res = await db_session.execute(stmt)
    saved = res.scalar_one()
    assert saved.id is not None
    assert saved.default_balance == 15000.0
    assert saved.role == "trader"


@pytest.mark.asyncio
async def test_create_and_query_candle(db_session: AsyncSession):
    """Verify XAU/USD gold candle persistence and point-in-time constraints."""
    now_utc = datetime.now(timezone.utc)
    candle = Candle(
        symbol="XAUUSD",
        timeframe="M5",
        timestamp=now_utc,
        open=2650.10,
        high=2655.40,
        low=2648.80,
        close=2653.20,
        volume=340.0,
        bid=2653.05,
        ask=2653.35,
        spread=0.30,
        data_source="dukascopy"
    )
    db_session.add(candle)
    await db_session.flush()

    stmt = select(Candle).where(Candle.symbol == "XAUUSD", Candle.timeframe == "M5")
    res = await db_session.execute(stmt)
    saved = res.scalar_one()
    assert saved.close == 2653.20
    assert saved.spread == 0.30


@pytest.mark.asyncio
async def test_create_and_query_signal(db_session: AsyncSession):
    """Verify AI signal model and calibrated probability storage for Gold."""
    now_utc = datetime.now(timezone.utc)
    signal = Signal(
        symbol="XAUUSD",
        timeframe="M5",
        timestamp=now_utc,
        signal_type="BUY",
        reason="STRONG_TREND_ALIGNMENT",
        p_buy=0.7250,
        p_sell=0.1250,
        p_wait=0.1500,
        confidence=0.7250,
        entry_price=2650.00,
        sl_price=2644.00,
        tp_price=2663.20,
        sl_pips=60.0,
        tp_pips=132.0,
        rr_ratio=2.2,
        estimated_costs=0.40,
        expected_value=8.5,
        market_regime="STRONG_TREND_UP",
        model_version="lgbm_champion_v1",
        status="ACTIVE"
    )
    db_session.add(signal)
    await db_session.flush()

    stmt = select(Signal).where(Signal.symbol == "XAUUSD")
    res = await db_session.execute(stmt)
    saved = res.scalar_one()
    assert saved.p_buy == 0.7250
    assert saved.signal_type == "BUY"


@pytest.mark.asyncio
async def test_create_and_query_trade(db_session: AsyncSession, test_trader: User):
    """Verify trade execution model linkage to user."""
    now_utc = datetime.now(timezone.utc)
    trade = Trade(
        user_id=test_trader.id,
        symbol="XAUUSD",
        side="BUY",
        quantity_lots=0.20,
        entry_price=2650.00,
        sl_price=2645.00,
        tp_price=2661.00,
        execution_status="OPEN",
        execution_mode="SIMULATED",
        opened_at=now_utc
    )
    db_session.add(trade)
    await db_session.flush()

    stmt = select(Trade).where(Trade.user_id == test_trader.id)
    res = await db_session.execute(stmt)
    saved = res.scalar_one()
    assert saved.quantity_lots == 0.20
    assert saved.execution_status == "OPEN"
