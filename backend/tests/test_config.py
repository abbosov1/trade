import pytest
from pydantic import ValidationError
from backend.app.core.config import Settings


def test_settings_zero_budget_defaults():
    """Verify that zero-budget defaults and XAUUSD primary market are enforced."""
    cfg = Settings()
    assert cfg.ALLOW_PAID_DATA is False
    assert cfg.ALLOW_PAID_APIS is False
    assert cfg.ALLOW_PAID_CLOUD_SERVICES is False
    assert cfg.TRADING_MODE == "paper"
    assert cfg.LIVE_TRADING_ENABLED is False
    assert cfg.PRIMARY_SYMBOL == "XAUUSD"
    assert "XAUUSD" in cfg.PARQUET_STORAGE_PATH
    assert "M5" in cfg.supported_timeframes_list


def test_settings_live_trading_prohibition():
    """Verify that attempting to enable live trading raises a critical risk violation."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(LIVE_TRADING_ENABLED=True)
    assert "CRITICAL RISK VIOLATION" in str(exc_info.value)
