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
    """Verify candle persistence and point-in-time constraints."""
    now_utc = datetime.now(timezone.utc)
    candle = Candle(
        symbol="EURUSD",
        timeframe="M5",
        timestamp=now_utc,
        open=1.0850,
        high=1.0865,
        low=1.0845,
        close=1.0860,
        volume=1250.0,
        bid=1.08595,
        ask=1.08605,
        spread=0.00010,
        data_source="histdata"
    )
    db_session.add(candle)
    await db_session.flush()

    stmt = select(Candle).where(Candle.symbol == "EURUSD", Candle.timeframe == "M5")
    res = await db_session.execute(stmt)
    saved = res.scalar_one()
    assert saved.close == 1.0860
    assert saved.spread == 0.00010


@pytest.mark.asyncio
async def test_create_and_query_signal(db_session: AsyncSession):
    """Verify AI signal model and calibrated probability storage."""
    now_utc = datetime.now(timezone.utc)
    signal = Signal(
        symbol="EURUSD",
        timeframe="M5",
        timestamp=now_utc,
        signal_type="BUY",
        reason="STRONG_TREND_ALIGNMENT",
        p_buy=0.7250,
        p_sell=0.1250,
        p_wait=0.1500,
        confidence=0.7250,
        entry_price=1.0860,
        sl_price=1.0845,
        tp_price=1.0893,
        sl_pips=15.0,
        tp_pips=33.0,
        rr_ratio=2.2,
        estimated_costs=1.2,
        expected_value=12.5,
        market_regime="STRONG_TREND_UP",
        model_version="lgbm_champion_v1",
        status="ACTIVE"
    )
    db_session.add(signal)
    await db_session.flush()

    stmt = select(Signal).where(Signal.symbol == "EURUSD")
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
        symbol="EURUSD",
        side="BUY",
        quantity_lots=0.50,
        entry_price=1.0850,
        sl_price=1.0835,
        tp_price=1.0883,
        execution_status="OPEN",
        execution_mode="SIMULATED",
        opened_at=now_utc
    )
    db_session.add(trade)
    await db_session.flush()

    stmt = select(Trade).where(Trade.user_id == test_trader.id)
    res = await db_session.execute(stmt)
    saved = res.scalar_one()
    assert saved.quantity_lots == 0.50
    assert saved.execution_status == "OPEN"
