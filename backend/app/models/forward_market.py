"""
Phase 9 Database Models: Forward Market Quotes, Streaming Bars, and Feed Health Logs.
Persists normalized forward quotes, causal M1/M5 streaming bars, and feed health state transitions.
Preserves explicit data provenance, separate Bid/Ask OHLC, and timestamps.
"""

from datetime import datetime, timezone
import uuid
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    BigInteger,
    String,
    Text,
)
from backend.app.db.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ForwardMarketQuote(Base):
    """Persisted record of an incoming forward market quote."""
    __tablename__ = "forward_market_quotes"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    symbol = Column(String(20), nullable=False, index=True)
    bid = Column(Float, nullable=False)
    ask = Column(Float, nullable=False)
    spread = Column(Float, nullable=False)
    provider_timestamp = Column(DateTime(timezone=True), nullable=False, index=True)
    receipt_timestamp = Column(DateTime(timezone=True), nullable=False)
    provider_sequence = Column(BigInteger, nullable=True)
    source_id = Column(String(64), nullable=False)
    source_type = Column(String(64), nullable=False)
    feed_session_id = Column(String(64), nullable=False, index=True)
    provenance = Column(String(30), nullable=False, default="LOCAL_SIMULATION")
    execution_eligible = Column(Boolean, nullable=False, default=True)
    quality_status = Column(String(30), nullable=False, default="VALID")
    fingerprint = Column(String(64), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        Index("idx_fwd_quotes_sym_prov_ts", "symbol", "provider_timestamp"),
        Index("idx_fwd_quotes_session_seq", "feed_session_id", "provider_sequence"),
    )


class ForwardMarketBar(Base):
    """Persisted record of a causal forward streaming bar (M1 or M5)."""
    __tablename__ = "forward_market_bars"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    symbol = Column(String(20), nullable=False, index=True)
    timeframe = Column(String(10), nullable=False, index=True)  # M1, M5
    interval_start = Column(DateTime(timezone=True), nullable=False, index=True)
    interval_end = Column(DateTime(timezone=True), nullable=False)
    first_observation_timestamp = Column(DateTime(timezone=True), nullable=False)
    last_observation_timestamp = Column(DateTime(timezone=True), nullable=False)
    bid_open = Column(Float, nullable=False)
    bid_high = Column(Float, nullable=False)
    bid_low = Column(Float, nullable=False)
    bid_close = Column(Float, nullable=False)
    ask_open = Column(Float, nullable=False)
    ask_high = Column(Float, nullable=False)
    ask_low = Column(Float, nullable=False)
    ask_close = Column(Float, nullable=False)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    tick_count = Column(Integer, nullable=False, default=0)
    tick_volume = Column(Float, nullable=False, default=0.0)
    provenance = Column(String(30), nullable=False, default="LOCAL_SIMULATION")
    feed_session_id = Column(String(64), nullable=False)
    is_finalized = Column(Boolean, nullable=False, default=False, index=True)
    finalized_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        Index("idx_fwd_bars_sym_tf_start", "symbol", "timeframe", "interval_start"),
    )


class FeedHealthLog(Base):
    """Audit log of feed health transitions, latency tracking, and anomaly occurrences."""
    __tablename__ = "feed_health_logs"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    source_id = Column(String(64), nullable=False)
    feed_session_id = Column(String(64), nullable=False, index=True)
    previous_state = Column(String(30), nullable=True)
    current_state = Column(String(30), nullable=False, index=True)
    reason = Column(String(255), nullable=True)
    latency_ms = Column(Float, nullable=False, default=0.0)
    clock_skew_ms = Column(Float, nullable=False, default=0.0)
    sequence_gaps = Column(Integer, nullable=False, default=0)
    invalid_quotes = Column(Integer, nullable=False, default=0)
    dropped_duplicates = Column(Integer, nullable=False, default=0)
    details = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)
