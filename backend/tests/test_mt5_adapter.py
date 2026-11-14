from datetime import datetime, timedelta, timezone
import pytest
import pandas as pd
from backend.app.quant.adapters.mt5_mock import MT5MockAdapter
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.data.comparator import ProviderComparator


def test_mt5_instrument_discovery():
    """Verify discovery of broker gold symbols (XAUUSD, GOLD, XAUUSDm)."""
    adapter = MT5MockAdapter()
    adapter.initialize()
    symbols = adapter.discover_gold_symbols()
    assert "XAUUSD" in symbols
    assert "GOLD" in symbols
    assert "XAUUSDm" in symbols


def test_mt5_specification_parsing():
    """Verify parsing of broker specification parameters."""
    adapter = MT5MockAdapter()
    adapter.initialize()
    spec = adapter.get_symbol_info("XAUUSD")
    assert spec is not None
    assert spec.symbol == "XAUUSD"
    assert spec.contract_size == 100.0
    assert spec.digits == 2
    assert spec.point == 0.01
    assert spec.stops_level == 30
    assert spec.min_broker_stop_distance_usd == 0.30  # 30 * 0.01
    assert spec.volume_min == 0.01
    assert spec.volume_step == 0.01
    assert spec.margin_initial == 0.05


def test_mt5_mini_contract_specification():
    """Verify handling of broker non-standard mini contract sizes (10 oz)."""
    adapter = MT5MockAdapter()
    adapter.initialize()
    spec_mini = adapter.get_symbol_info("XAUUSDm")
    assert spec_mini is not None
    assert spec_mini.contract_size == 10.0  # Mini lot
    assert spec_mini.volume_min == 0.1
    # 0.1 lot of 10 oz = 1 oz exposure
    margin = spec_mini.calculate_margin(volume_lots=1.0, entry_price=2650.00)
    # 1.0 lot * 10 oz * $2650 * 0.02 (1:50 leverage) = $530.00
    assert margin == 530.00


def test_mt5_profit_calculation():
    """Verify gross profit calculation for long and short orders."""
    adapter = MT5MockAdapter()
    adapter.initialize()
    spec = adapter.get_symbol_info("XAUUSD")
    
    # 1.0 standard lot (100 oz), Long entry 2650.00, Exit 2660.00 (+$10.00/oz move)
    profit_long = spec.calculate_profit("BUY", volume_lots=1.0, open_price=2650.00, close_price=2660.00)
    assert profit_long == 1000.00  # $10/oz * 100 oz = $1000

    # 0.5 lot (50 oz), Short entry 2650.00, Exit 2640.00 (+$10.00/oz profit)
    profit_short = spec.calculate_profit("SELL", volume_lots=0.5, open_price=2650.00, close_price=2640.00)
    assert profit_short == 500.00  # $10/oz * 50 oz = $500


def test_mt5_read_only_safety_guards():
    """Verify that order placement methods strictly raise PermissionError."""
    adapter = MT5MockAdapter()
    adapter.initialize()
    
    with pytest.raises(PermissionError) as exc_send:
        adapter.order_send()
    assert "READ-ONLY SAFETY GUARD" in str(exc_send.value) or "strictly forbidden" in str(exc_send.value)

    with pytest.raises(PermissionError):
        adapter.order_modify()

    with pytest.raises(PermissionError):
        adapter.order_close()


def test_mt5_historical_candles_retrieval():
    """Verify retrieval of normalized MT5 historical candles with UTC timestamps."""
    adapter = MT5MockAdapter()
    adapter.initialize()
    
    start_time = datetime(2024, 5, 1, 10, 0, tzinfo=timezone.utc)
    end_time = datetime(2024, 5, 1, 15, 0, tzinfo=timezone.utc)
    
    df = adapter.get_historical_candles("XAUUSD", "M5", start_time=start_time, end_time=end_time, limit=50)
    assert not df.empty
    assert len(df) <= 50
    assert df["data_source"].iloc[0] == "mt5_mock"
    assert "open" in df.columns
    assert "close" in df.columns
    assert "spread" in df.columns
    assert df["timestamp"].dt.tz is not None


def test_mt5_historical_ticks_retrieval():
    """Verify retrieval of MT5 historical ticks with bid/ask separation."""
    adapter = MT5MockAdapter()
    adapter.initialize()
    
    start_time = datetime(2024, 5, 1, 12, 0, tzinfo=timezone.utc)
    end_time = datetime(2024, 5, 1, 12, 5, tzinfo=timezone.utc)
    
    df_ticks = adapter.get_historical_ticks("XAUUSD", start_time=start_time, end_time=end_time, limit=20)
    assert not df_ticks.empty
    assert "bid" in df_ticks.columns
    assert "ask" in df_ticks.columns
    assert (df_ticks["ask"] >= df_ticks["bid"]).all()
    assert (df_ticks["spread"] >= 0).all()


def test_provider_separation_and_comparator():
    """Verify provider isolation and comparative audit."""
    adapter = MT5MockAdapter()
    adapter.initialize()
    start_time = datetime(2024, 5, 1, 10, 0, tzinfo=timezone.utc)
    end_time = datetime(2024, 5, 1, 10, 30, tzinfo=timezone.utc)
    
    df_mt5 = adapter.get_historical_candles("XAUUSD", "M5", start_time=start_time, end_time=end_time, limit=6)
    
    # Mock matching Dukascopy slice
    df_duka = df_mt5.copy()
    df_duka["close"] = df_duka["close"] - 0.50 # Simulated 50 cent spread difference
    df_duka["data_source"] = "dukascopy"

    comparator = ProviderComparator()
    stats = comparator.compare_feeds(df_duka, df_mt5, symbol="XAUUSD")
    
    assert stats["overlapping_observations"] == 6
    assert stats["price_difference_usd"]["mean"] == 0.50
    assert "dukascopy" in stats["methodology_notes"][0].lower()
