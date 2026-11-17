import os
from pathlib import Path
from typing import List, Literal, Optional, Union
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Institutional Quantitative Platform Core Configuration.
    Enforces zero-budget restrictions, security invariants, and database settings.
    Primary Trading Instrument: XAU/USD Gold against US Dollar.
    """
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore"
    )

    # Application & Environment
    APP_NAME: str = "Institutional AI Quant Platform (XAU/USD Gold)"
    APP_ENV: Literal["development", "testing", "staging", "production"] = "development"
    DEBUG: bool = True
    API_V1_STR: str = "/api/v1"

    # Security
    SECRET_KEY: str = Field(
        default="institutional_quant_super_secret_dev_key_must_override_in_prod_1234567890",
        description="JWT cryptographic signing key"
    )
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours

    # Administrative Bootstrapping
    ADMIN_EMAIL: str = "admin@institutional-quant.local"
    ADMIN_PASSWORD: str = "AdminSecurePassword123!"

    # Database Configuration (PostgreSQL 16 via asyncpg or SQLite via aiosqlite for tests)
    DATABASE_URL: str = "sqlite+aiosqlite:///./quant.db"
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    # Redis Cache & Message Broker
    REDIS_URL: str = "redis://localhost:6379/0"

    # Strict Zero-Budget Policy Controls
    ALLOW_PAID_DATA: bool = False
    ALLOW_PAID_APIS: bool = False
    ALLOW_PAID_CLOUD_SERVICES: bool = False
    AUTO_ENABLE_LIVE_TRADING: bool = False
    TRADING_MODE: Literal["paper", "simulated", "backtest"] = "paper"
    LIVE_TRADING_ENABLED: bool = False

    # Local Storage Hierarchy
    DATA_STORAGE_ROOT: str = "./data"
    PARQUET_STORAGE_PATH: str = "./data/parquet/XAUUSD"
    RAW_STORAGE_PATH: str = "./data/raw/dukascopy/XAUUSD"
    MODEL_STORAGE_PATH: str = "./data/models/XAUUSD"
    REPORTS_STORAGE_PATH: str = "./data/reports"

    # Target Market Scope: Primary Gold Instrument
    PRIMARY_SYMBOL: str = "XAUUSD"
    DEFAULT_TIMEFRAME: str = "M5"
    SUPPORTED_TIMEFRAMES: str = "M1,M5,M15,H1,H4,D1"

    # Optional Free-Account Integrations
    FRED_API_KEY: Optional[str] = None
    ALPACA_API_KEY_ID: Optional[str] = None
    ALPACA_API_SECRET_KEY: Optional[str] = None
    APCA_API_BASE_URL: str = "https://paper-api.alpaca.markets"
    ALPACA_EQUITY_FEED: str = "iex"

    OANDA_ENV: str = "practice"
    OANDA_API_TOKEN: Optional[str] = None
    OANDA_ACCOUNT_ID: Optional[str] = None
    OANDA_REST_BASE_URL: str = "https://api-fxpractice.oanda.com"

    # Exness Trader API (Read-Only Forward Market Data)
    EXN_API_KEY: Optional[str] = None
    EXN_PRIVATE_KEY: Optional[str] = None
    EXN_ACCOUNT_ID: Optional[str] = None
    EXN_DISCOVERY_BASE_URL: str = "https://api.exness-api.com"

    @property
    def supported_timeframes_list(self) -> List[str]:
        return [tf.strip() for tf in self.SUPPORTED_TIMEFRAMES.split(",") if tf.strip()]

    @field_validator("LIVE_TRADING_ENABLED")
    @classmethod
    def enforce_zero_budget_no_live(cls, v: bool, info) -> bool:
        if v:
            raise ValueError(
                "CRITICAL RISK VIOLATION: LIVE_TRADING_ENABLED is strictly prohibited under zero-budget constraints! "
                "The platform only operates in paper or simulated mode."
            )
        return False

    def ensure_storage_directories(self) -> None:
        """Create local data directories adhering to the gold project layout."""
        directories = [
            self.DATA_STORAGE_ROOT,
            f"{self.DATA_STORAGE_ROOT}/raw/dukascopy/XAUUSD/tick",
            f"{self.DATA_STORAGE_ROOT}/raw/dukascopy/XAUUSD/M1",
            f"{self.DATA_STORAGE_ROOT}/parquet/XAUUSD",
            f"{self.DATA_STORAGE_ROOT}/features/XAUUSD",
            f"{self.DATA_STORAGE_ROOT}/labels/XAUUSD",
            f"{self.DATA_STORAGE_ROOT}/manifests",
            f"{self.DATA_STORAGE_ROOT}/backtests",
            f"{self.DATA_STORAGE_ROOT}/reports",
            f"{self.DATA_STORAGE_ROOT}/forward_market/exness/XAUUSD",
            self.MODEL_STORAGE_PATH
        ]
        for path_str in directories:
            Path(path_str).mkdir(parents=True, exist_ok=True)


settings = Settings()
settings.ensure_storage_directories()
