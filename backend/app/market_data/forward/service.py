"""
Phase 9: Forward Market Data Service & Phase 8 Execution Gate.
Orchestrates connector ingestion, deduplication, validation, streaming causal resampling,
incremental feature computation, feed health monitoring, Phase 8 paper execution dispatch,
transactional outbox publishing, and database persistence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.market_data.forward.base_connector import BaseMarketDataConnector, SyntheticForwardConnector
from backend.app.market_data.forward.deduplicator import ObservationDeduplicator
from backend.app.market_data.forward.features import IncrementalMicrostructurePipeline, FeatureObservation
from backend.app.market_data.forward.feed_monitor import FeedHealthMonitor
from backend.app.market_data.forward.models import (
    AnomalyRecord,
    DataProvenance,
    FeedHealthSnapshot,
    FeedHealthState,
    ForwardBar,
    ForwardQuote,
    MicrostructureAnomalyType,
)
from backend.app.market_data.forward.resampler import CausalBarResampler
from backend.app.market_data.forward.validator import QuoteValidator
from backend.app.models.forward_market import (
    FeedHealthLog,
    ForwardMarketBar,
    ForwardMarketQuote,
)
from backend.app.realtime.outbox_service import OutboxService

logger = logging.getLogger(__name__)


@dataclass
class IngestionResult:
    """Detailed summary of the outcome of ingesting a forward market quote."""
    status: str  # "ACCEPTED", "DROPPED_DUPLICATE", "DROPPED_OUT_OF_ORDER", "REJECTED_INVALID", "BLOCKED_STALE"
    quote: Optional[ForwardQuote] = None
    is_valid: bool = False
    rejection_reasons: List[str] = field(default_factory=list)
    anomalies: List[AnomalyRecord] = field(default_factory=list)
    finalized_bars: List[ForwardBar] = field(default_factory=list)
    features: Dict[str, FeatureObservation] = field(default_factory=dict)
    execution_eligible: bool = False
    is_verified_forward_eligible: bool = False
    is_simulation_eligible: bool = False
    forward_rejection_reason: Optional[str] = None


class ForwardMarketDataService:
    """
    Authoritative forward market data service for XAU/USD.
    Maintains clean boundaries between live feeds, synthetic local simulation, and display-only fallback.
    """

    def __init__(
        self,
        symbol: str = "XAUUSD",
        connector: Optional[BaseMarketDataConnector] = None,
        validator: Optional[QuoteValidator] = None,
        deduplicator: Optional[ObservationDeduplicator] = None,
        resampler: Optional[CausalBarResampler] = None,
        feature_pipeline: Optional[IncrementalMicrostructurePipeline] = None,
        feed_monitor: Optional[FeedHealthMonitor] = None,
    ):
        self.symbol = symbol.upper()
        if connector is not None:
            self.connector = connector
        else:
            from backend.app.core.config import settings
            exn_key = getattr(settings, "EXN_API_KEY", None)
            exn_priv = getattr(settings, "EXN_PRIVATE_KEY", None)
            exn_acc = getattr(settings, "EXN_ACCOUNT_ID", None)
            if exn_key and exn_priv and exn_acc:
                from backend.app.market_data.forward.exness_connector import ExnessWebSocketConnector
                self.connector = ExnessWebSocketConnector(symbol=self.symbol)
            else:
                self.connector = SyntheticForwardConnector()

        self.validator = validator or QuoteValidator()
        self.deduplicator = deduplicator or ObservationDeduplicator()
        self.resampler = resampler or CausalBarResampler(symbol=self.symbol)
        self.feature_pipeline = feature_pipeline or IncrementalMicrostructurePipeline(symbol=self.symbol)
        self.feed_monitor = feed_monitor or FeedHealthMonitor(
            source_id=self.connector.source_id,
            feed_session_id=self.connector.feed_session_id,
            provenance=self.connector.provenance,
        )

        self._latest_quote: Optional[ForwardQuote] = None
        self._latest_features: Dict[str, FeatureObservation] = {}

        # Subscribe service to connector observations
        self.connector.subscribe(self._on_connector_quote)

    def _on_connector_quote(self, quote: ForwardQuote) -> None:
        """Callback invoked when connector dispatches a streaming quote."""
        self.ingest_quote_sync(quote)

    def get_latest_quote(self) -> Optional[ForwardQuote]:
        return self._latest_quote

    def get_latest_features(self) -> Dict[str, FeatureObservation]:
        return self._latest_features

    def get_feed_health(self) -> FeedHealthSnapshot:
        self.feed_monitor.check_staleness()
        return self.feed_monitor.get_snapshot()

    def get_bars(self, timeframe: str = "M1") -> List[ForwardBar]:
        return self.resampler.get_finalized_bars(timeframe=timeframe)

    def verify_forward_execution_gate(self, quote: ForwardQuote) -> tuple[bool, Optional[str]]:
        """
        Authoritative Phase 9.1 Verification Gate for Genuine Forward Market Execution.
        STRICT REQUIREMENT: provenance must be LIVE_SOURCE.
        Explicitly rejects LOCAL_SIMULATION, HISTORICAL, and DISPLAY_ONLY observations
        from entering verified forward execution.
        """
        # 1. Strict Provenance Invariant: LIVE_SOURCE only
        if quote.provenance != DataProvenance.LIVE_SOURCE:
            return False, f"Non-live provenance '{quote.provenance.value}' rejected from verified forward execution gate"

        # 2. Execution eligibility flag
        if not quote.execution_eligible:
            return False, "Quote marked not execution eligible"

        # 3. Data Quality Status
        if quote.data_quality_status != "VALID":
            return False, f"Data quality status '{quote.data_quality_status}' is not VALID"

        # 4. Verified Provider and Session Identity
        if not quote.source_id or quote.source_id in ("unknown_source", "default_source"):
            return False, f"Unverified or default provider source_id '{quote.source_id}'"

        if not quote.feed_session_id or quote.feed_session_id in ("session_0", "session_default"):
            return False, f"Unverified or default feed_session_id '{quote.feed_session_id}'"

        # 5. Feed Health State Machine Check
        health = self.feed_monitor.get_snapshot()
        if health.state in (FeedHealthState.STALE, FeedHealthState.DISCONNECTED, FeedHealthState.UNAVAILABLE, FeedHealthState.INVALID):
            return False, f"Feed health state '{health.state.value}' blocks execution"

        # 6. Freshness Check
        now = datetime.now(timezone.utc)
        age = (now - quote.provider_timestamp).total_seconds()
        if age > self.validator.max_staleness_seconds:
            return False, f"Quote age {age:.2f}s exceeds freshness limit {self.validator.max_staleness_seconds}s"

        return True, None

    def verify_simulation_execution_gate(self, quote: ForwardQuote) -> tuple[bool, Optional[str]]:
        """
        Explicit separate simulation-only gate for local paper simulation.
        Never represents its observations as genuine forward market data.
        """
        if quote.provenance != DataProvenance.LOCAL_SIMULATION:
            return False, f"Provenance '{quote.provenance.value}' is not LOCAL_SIMULATION"
        if not quote.execution_eligible:
            return False, "Quote marked not execution eligible"
        health = self.feed_monitor.get_snapshot()
        if health.state in (FeedHealthState.STALE, FeedHealthState.DISCONNECTED, FeedHealthState.UNAVAILABLE, FeedHealthState.INVALID):
            return False, f"Feed health state '{health.state.value}' blocks simulation execution"
        return True, None

    def ingest_quote_sync(self, quote: ForwardQuote) -> IngestionResult:
        """
        Synchronously processes an incoming forward market quote through deduplication,
        validation, resampling, feature calculation, feed monitoring, and Phase 8 gating.
        """
        # 1. Deduplication and sequence gap checking
        dedup_res = self.deduplicator.process_observation(quote)
        if dedup_res.is_duplicate:
            self.feed_monitor.record_duplicate()
            return IngestionResult(
                status="DROPPED_DUPLICATE",
                quote=quote,
                is_valid=False,
                rejection_reasons=[dedup_res.reason or "Duplicate observation dropped"],
            )

        if dedup_res.is_out_of_order:
            self.feed_monitor.record_out_of_order()
            return IngestionResult(
                status="DROPPED_OUT_OF_ORDER",
                quote=quote,
                is_valid=False,
                rejection_reasons=[dedup_res.reason or "Out-of-order observation dropped"],
            )

        if dedup_res.is_sequence_gap:
            self.feed_monitor.record_sequence_gap(
                expected=dedup_res.expected_sequence,
                observed=dedup_res.observed_sequence,
            )

        # 2. Quote Validation & Microstructure Anomaly Detection
        val_res = self.validator.validate_quote(quote)

        # If crossed quote, fatal validation error, or quarantined observation
        if not val_res.is_valid:
            reason_str = "; ".join(val_res.rejection_reasons)
            self.feed_monitor.record_invalid_quote(reason_str)
            status_str = "QUARANTINED" if getattr(val_res, "is_quarantined", False) else "REJECTED_INVALID"
            return IngestionResult(
                status=status_str,
                quote=quote,
                is_valid=False,
                rejection_reasons=val_res.rejection_reasons,
                anomalies=val_res.anomalies,
                execution_eligible=False,
            )

        # 3. Update Feed Health Monitor with verified valid quote
        self.feed_monitor.record_valid_quote(quote)

        # Check for non-fatal flagged anomalies (e.g. zero spread or spread surge)
        for anom in val_res.anomalies:
            if anom.anomaly_type == MicrostructureAnomalyType.SPREAD_SURGE:
                self.feed_monitor.set_surge_active(True)
            elif anom.anomaly_type == MicrostructureAnomalyType.PRICE_SPIKE:
                self.feed_monitor.set_spike_active(True)

        if not any(a.anomaly_type == MicrostructureAnomalyType.SPREAD_SURGE for a in val_res.anomalies):
            self.feed_monitor.set_surge_active(False)

        # 4. Update Causal Streaming Resampler
        finalized_bars = self.resampler.ingest_quote(quote)

        # 5. Compute Incremental Features
        quote_features = self.feature_pipeline.update_quote(quote)
        self._latest_features.update(quote_features)

        for bar in finalized_bars:
            bar_features = self.feature_pipeline.update_finalized_bar(bar)
            self._latest_features.update(bar_features)

        self._latest_quote = quote

        # 6. Evaluate Phase 8 Execution Eligibility Gate (Strict Provenance Gating)
        is_fwd_eligible, fwd_reason = self.verify_forward_execution_gate(quote)
        is_sim_eligible, sim_reason = self.verify_simulation_execution_gate(quote)
        is_exec_eligible = is_fwd_eligible or is_sim_eligible

        return IngestionResult(
            status="ACCEPTED",
            quote=quote,
            is_valid=True,
            anomalies=val_res.anomalies,
            finalized_bars=finalized_bars,
            features=self._latest_features,
            execution_eligible=is_exec_eligible,
            is_verified_forward_eligible=is_fwd_eligible,
            is_simulation_eligible=is_sim_eligible,
            forward_rejection_reason=fwd_reason,
        )

    async def ingest_quote(
        self,
        quote: ForwardQuote,
        session: Optional[AsyncSession] = None,
    ) -> IngestionResult:
        """
        Processes an incoming forward market quote through synchronous validation/resampling,
        and optionally persists to database and transactional outbox if session is provided.
        """
        now = datetime.now(timezone.utc)
        result = self.ingest_quote_sync(quote)

        if not session:
            return result

        # If invalid quote with anomalies, persist anomalies to outbox
        if not result.is_valid and result.anomalies:
            for anom in result.anomalies:
                await OutboxService.record_event(
                    session=session,
                    event_type="market.anomaly",
                    stream_id=f"market:{self.symbol}",
                    payload=anom.to_dict(),
                    source=quote.provenance.value,
                    source_type="MARKET_VALIDATOR",
                )
            return result

        if result.is_valid:
            # Check for non-fatal flagged anomalies (e.g. spread surge)
            for anom in result.anomalies:
                await OutboxService.record_event(
                    session=session,
                    event_type="market.anomaly",
                    stream_id=f"market:{self.symbol}",
                    payload=anom.to_dict(),
                    source=quote.provenance.value,
                    source_type="MARKET_VALIDATOR",
                )

            # Persist quote record
            quote_row = ForwardMarketQuote(
                id=str(uuid.uuid4()),
                symbol=quote.normalized_symbol,
                bid=quote.bid,
                ask=quote.ask,
                spread=quote.spread,
                provider_timestamp=quote.provider_timestamp,
                receipt_timestamp=quote.receipt_timestamp,
                provider_sequence=quote.provider_sequence,
                source_id=quote.source_id,
                source_type=quote.source_type,
                feed_session_id=quote.feed_session_id,
                provenance=quote.provenance.value,
                execution_eligible=result.execution_eligible,
                quality_status=quote.data_quality_status,
                fingerprint=quote.fingerprint(),
                created_at=now,
            )
            session.add(quote_row)

            # Persist finalized bars and emit bar outbox events
            for bar in result.finalized_bars:
                bar_row = ForwardMarketBar(
                    id=str(uuid.uuid4()),
                    symbol=bar.symbol,
                    timeframe=bar.timeframe,
                    interval_start=bar.interval_start,
                    interval_end=bar.interval_end,
                    first_observation_timestamp=bar.first_observation_timestamp,
                    last_observation_timestamp=bar.last_observation_timestamp,
                    bid_open=bar.bid_open,
                    bid_high=bar.bid_high,
                    bid_low=bar.bid_low,
                    bid_close=bar.bid_close,
                    ask_open=bar.ask_open,
                    ask_high=bar.ask_high,
                    ask_low=bar.ask_low,
                    ask_close=bar.ask_close,
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    tick_count=bar.tick_count,
                    tick_volume=bar.tick_volume,
                    provenance=bar.provenance.value,
                    feed_session_id=bar.feed_session_id,
                    is_finalized=bar.is_finalized,
                    finalized_at=bar.finalized_at,
                    created_at=now,
                )
                session.add(bar_row)

                await OutboxService.record_event(
                    session=session,
                    event_type=f"market.bar.{bar.timeframe.lower()}",
                    stream_id=f"market:{self.symbol}",
                    payload=bar.to_dict(),
                    source=quote.provenance.value,
                    source_type="STREAMING_RESAMPLER",
                )

            # Emit market.quote event
            await OutboxService.record_event(
                session=session,
                event_type="market.quote",
                stream_id=f"market:{self.symbol}",
                payload=quote.to_dict(),
                source=quote.provenance.value,
                source_type=quote.source_type,
            )

        return result
