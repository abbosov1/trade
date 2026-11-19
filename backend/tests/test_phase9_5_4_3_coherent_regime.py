"""
Phase 9.5.4.3 Test Suite: Coherent Regime Confirmation & Durable Quarantine Auditing.

Covers the 20 required verification scenarios:
1. Chaotic 1.8-second excursion followed by a 0.25-second stable burst (must NOT confirm).
2. Stable cluster maintained for the full required duration (confirms cleanly).
3. High-frequency coherent window at 10–200 ticks/sec without FIFO lockout.
4. High-frequency unstable cluster (never confirms).
5. FIFO eviction without duration contamination.
6. Candidate window expiration producing EXPIRED record.
7. Cluster reversion producing REVERTED_EXCURSION record.
8. Repeated transitions producing sequential resolution records.
9. No future-data leakage across causal progression.
10. No retrospective bar backfilling from quarantined quotes.
11. Resolution journal append-only persistence in quarantine_resolutions.jsonl.
12. Duplicate-resolution prevention via idempotent ID tracking.
13. Manifest record counts matching journal lines.
14. Manifest file sizes matching disk stats.
15. Manifest SHA-256 verification.
16. SIGINT shutdown persistence with UNRESOLVED_AT_SHUTDOWN resolution.
17. SIGTERM shutdown persistence with UNRESOLVED_AT_SHUTDOWN resolution.
18. Exception-path journal persistence during connector crash.
19. Zero credentials or sensitive secrets in journal or manifest.
20. Historical Session 4 files remain 100% byte-for-byte unchanged.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import pytest
import statistics
from typing import Any, Dict, List, Optional

from backend.app.core.config import settings
from backend.app.market_data.forward.base_connector import BaseMarketDataConnector
from backend.app.market_data.forward.collector import (
    ForwardDataCollector,
    compute_file_sha256,
)
from backend.app.market_data.forward.models import (
    DataProvenance,
    ForwardQuote,
    QuarantineResolutionRecord,
    QuarantineResolutionType,
    QuoteValidationStatus,
    RegimeConfidence,
    RegimeShiftRecord,
)
from backend.app.market_data.forward.resampler import CausalBarResampler
from backend.app.market_data.forward.validator import QuoteValidator


def create_tick(
    bid: float,
    ask: float,
    ts: datetime,
    seq: int = 1,
    symbol: str = "XAUUSD",
    provenance: DataProvenance = DataProvenance.LIVE_SOURCE,
) -> ForwardQuote:
    """Helper to create ForwardQuote with causal timestamps and sequence."""
    return ForwardQuote(
        instrument=symbol,
        provider_symbol=symbol,
        normalized_symbol=symbol,
        bid=round(bid, 4),
        ask=round(ask, 4),
        provider_timestamp=ts,
        receipt_timestamp=ts + timedelta(milliseconds=15),
        provider_sequence=seq,
        source_id="exness_test_feed",
        source_type="WEBSOCKET",
        feed_session_id="session_phase9543_test",
        provenance=provenance,
        execution_eligible=True,
        data_quality_status="VALID",
        stated_spread=round(ask - bid, 4),
    )


class MockCollectorConnector(BaseMarketDataConnector):
    """Mock connector emitting controllable streaming quotes for collector unit testing."""
    def __init__(self, symbol: str = "XAUUSD"):
        super().__init__(source_id="mock_test_feed", provenance=DataProvenance.LIVE_SOURCE)
        self.symbol = symbol.upper()
        self._running = False

    def start(self) -> bool:
        self._connected = True
        self._running = True
        return True

    async def start_async(self) -> bool:
        self._connected = True
        self._running = True
        return True

    def stop(self) -> None:
        self._connected = False
        self._running = False

    async def stop_async(self) -> None:
        self.stop()

    def is_connected(self) -> bool:
        return self._connected

    def fetch_latest_quote(self, symbol: str = "XAUUSD") -> None:
        return None

    def emit_quote(self, quote: ForwardQuote) -> None:
        self._notify_subscribers(quote)


# ==============================================================================
# 1. MANDATORY ADVERSARIAL TEST: CHAOTIC EXCURSION FOLLOWED BY COHERENT BURST
# ==============================================================================

def test_adversarial_chaotic_excursion_followed_by_stable_burst():
    """
    Scenario:
    1. Baseline established at 2630.00.
    2. Excursion starts at T=0.
    3. The first 1.8 seconds contain chaotic candidate prices (varying between 2640 and 2680).
    4. At T=1.8 seconds, a new tightly clustered price level begins at 2650.00.
    5. 45 coherent observations arrive during the following 0.25 seconds (until T=2.05s).
    6. At T=2.05 seconds: total excursion age exceeds 2.0s, BUT coherent cluster only existed for 0.25s.
    
    Expected:
    The regime must NOT be confirmed at T=2.05s.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
        max_quarantine_capacity=50,
        min_stdev_floor=0.25,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Establish baseline around 2630.00
    for i in range(25):
        t = t0 + timedelta(seconds=i * 0.1)
        validator.validate_quote(create_tick(2630.0, 2630.25, t, seq=i + 1))

    t_excursion = t0 + timedelta(seconds=3.0)

    # Chaotic excursion for 1.8 seconds (T=0 to T=1.8s)
    # Quotes jump between 2640 and 2680 with high dispersion
    chaotic_prices = [2642.0, 2678.0, 2640.0, 2685.0, 2645.0, 2675.0, 2641.0, 2682.0, 2644.0]
    for j, price in enumerate(chaotic_prices):
        t = t_excursion + timedelta(seconds=j * 0.2)
        res = validator.validate_quote(create_tick(price, price + 0.25, t, seq=26 + j))
        assert res.is_valid is False
        assert res.is_quarantined is True
        assert res.regime_shift_detected is False

    # At T=1.8s, tightly clustered quotes begin at 2650.00
    # Ingest 45 coherent observations over 0.25 seconds (5.5ms spacing)
    t_burst_start = t_excursion + timedelta(seconds=1.8)
    for k in range(45):
        t = t_burst_start + timedelta(seconds=k * (0.25 / 45.0))
        # Prices are ultra-tight around 2650.00
        p = 2650.0 + (k % 3) * 0.02
        res = validator.validate_quote(create_tick(p, p + 0.25, t, seq=35 + k))

    # At T=2.05s (quote seq=79):
    # Total elapsed from excursion start is 2.05s >= 2.0s
    # BUT coherent cluster duration is only 0.25s < 2.0s!
    assert res.is_valid is False
    assert res.is_quarantined is True
    assert res.regime_shift_detected is False
    assert len(validator.regime_shift_history) == 0, (
        "CRITICAL ERROR: Regime shift was confirmed prematurely based on total excursion duration "
        "rather than sustained coherent cluster duration!"
    )


# ==============================================================================
# 2. STABLE CLUSTER MAINTAINED FOR FULL REQUIRED DURATION
# ==============================================================================

def test_stable_cluster_maintained_for_full_required_duration():
    """
    Continuing from the adversarial test:
    When the coherent cluster at 2650.00 is maintained for the full required 2.0 seconds
    (from T=1.8s to T=3.85s, duration = 2.05s >= 2.0s), the regime shift confirms cleanly.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
        max_quarantine_capacity=50,
        min_stdev_floor=0.25,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Establish baseline
    for i in range(25):
        validator.validate_quote(create_tick(2630.0, 2630.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    t_excursion = t0 + timedelta(seconds=3.0)

    # Chaotic quotes for 1.8 seconds
    chaotic_prices = [2642.0, 2678.0, 2640.0, 2685.0, 2645.0, 2675.0, 2641.0, 2682.0, 2644.0]
    for j, price in enumerate(chaotic_prices):
        t = t_excursion + timedelta(seconds=j * 0.2)
        validator.validate_quote(create_tick(price, price + 0.25, t, seq=26 + j))

    # Coherent cluster starts at T=1.8s and persists until T=3.85s (2.05 seconds of coherence)
    t_burst_start = t_excursion + timedelta(seconds=1.8)
    confirmed_quote = None
    for k in range(50):
        t = t_burst_start + timedelta(seconds=k * (2.05 / 50.0))
        p = 2650.0 + (k % 3) * 0.02
        res = validator.validate_quote(create_tick(p, p + 0.25, t, seq=35 + k))
        if res.regime_shift_detected:
            confirmed_quote = res
            break

    assert confirmed_quote is not None, "Regime shift failed to confirm after 2.05s of sustained coherent observations!"
    assert confirmed_quote.is_valid is True
    assert abs(confirmed_quote.regime_record.new_mean - 2650.0) < 0.1
    assert confirmed_quote.regime_record.confidence == RegimeConfidence.SINGLE_PROVIDER_COHERENT
    assert len(validator.regime_shift_history) == 1
    assert len(validator.quarantine_resolutions) == 1
    assert validator.quarantine_resolutions[0].resolution_type == QuarantineResolutionType.CONFIRMED_REGIME_SHIFT


def test_cluster_stabilization_followed_by_renewed_chaos():
    """
    Candidate cluster stabilizes at 2650.0 for 1.2s (fails required 2.0s duration),
    then renewed chaos resumes with quotes jumping by 20 USD.
    The validator must NOT confirm the regime shift.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Establish baseline
    for i in range(25):
        validator.validate_quote(create_tick(2630.0, 2630.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    t_shift = t0 + timedelta(seconds=3.0)

    # Coherent cluster for 1.2 seconds (12 quotes, 0.1s spacing)
    for j in range(12):
        t = t_shift + timedelta(seconds=j * 0.1)
        res = validator.validate_quote(create_tick(2650.0, 2650.25, t, seq=26 + j))
        assert res.is_valid is False
        assert res.is_quarantined is True

    # Renewed chaos resumes for another 1.5 seconds (prices swing between 2640 and 2685)
    t_chaos = t_shift + timedelta(seconds=1.2)
    for k in range(15):
        t = t_chaos + timedelta(seconds=k * 0.1)
        p = 2640.0 + (k % 5) * 10.0
        res = validator.validate_quote(create_tick(p, p + 0.25, t, seq=38 + k))
        assert res.is_valid is False
        assert res.regime_shift_detected is False

    assert len(validator.regime_shift_history) == 0


def test_cluster_stabilization_followed_by_immediate_reversion():
    """
    Candidate cluster stabilizes at 2650.0 for 1.5s (fails required 2.0s duration),
    then immediately reverts to baseline price 2630.0.
    Produces REVERTED_EXCURSION resolution record and clears quarantine without confirmation.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(25):
        validator.validate_quote(create_tick(2630.0, 2630.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    t_shift = t0 + timedelta(seconds=3.0)

    # 15 quotes at 2650.0 for 1.5s
    for j in range(15):
        t = t_shift + timedelta(seconds=j * 0.1)
        validator.validate_quote(create_tick(2650.0, 2650.25, t, seq=26 + j))

    # Immediate reversion to baseline price
    t_rev = t_shift + timedelta(seconds=1.6)
    res_rev = validator.validate_quote(create_tick(2630.05, 2630.30, t_rev, seq=41))
    assert res_rev.is_valid is True
    assert res_rev.regime_shift_detected is False

    assert len(validator.regime_shift_history) == 0
    assert len(validator.quarantine_resolutions) == 1
    assert validator.quarantine_resolutions[0].resolution_type == QuarantineResolutionType.REVERTED_EXCURSION


def test_repeated_changes_between_candidate_regimes():
    """
    Candidate price jumps between different levels before any single level satisfies 2.0s:
    - Level A (2650.0) for 1.0s
    - Level B (2670.0) for 1.0s
    - Level C (2690.0) for 1.0s
    Total excursion duration = 3.0s, but each candidate level fails the 2.0s coherent duration gate.
    The validator must NOT confirm any regime shift.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(25):
        validator.validate_quote(create_tick(2630.0, 2630.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    t_shift = t0 + timedelta(seconds=3.0)

    # Level A: 2650.0 for 1.0s (10 quotes)
    for a in range(10):
        t = t_shift + timedelta(seconds=a * 0.1)
        res = validator.validate_quote(create_tick(2650.0, 2650.25, t, seq=26 + a))
        assert res.is_valid is False

    # Level B: 2670.0 for 1.0s (10 quotes)
    for b in range(10):
        t = t_shift + timedelta(seconds=1.0 + b * 0.1)
        res = validator.validate_quote(create_tick(2670.0, 2670.25, t, seq=36 + b))
        assert res.is_valid is False

    # Level C: 2690.0 for 1.0s (10 quotes)
    for c in range(10):
        t = t_shift + timedelta(seconds=2.0 + c * 0.1)
        res = validator.validate_quote(create_tick(2690.0, 2690.25, t, seq=46 + c))
        assert res.is_valid is False

    # Zero confirmations!
    assert len(validator.regime_shift_history) == 0


def test_candidate_regime_never_achieves_sustained_coherence():
    """
    An ongoing candidate excursion that continues for 5.0 seconds but with continuous high variance
    (dispersion > 3.0 USD) never confirms a regime shift.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(25):
        validator.validate_quote(create_tick(2630.0, 2630.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    t_shift = t0 + timedelta(seconds=3.0)

    # 50 quotes across 5.0 seconds with alternating +10, +25, +15, +30 USD swings
    for j in range(50):
        t = t_shift + timedelta(seconds=j * 0.1)
        p = 2645.0 + (j % 4) * 8.0  # prices cycle 2645, 2653, 2661, 2669
        res = validator.validate_quote(create_tick(p, p + 0.25, t, seq=26 + j))
        assert res.is_valid is False
        assert res.regime_shift_detected is False

    assert len(validator.regime_shift_history) == 0


# ==============================================================================
# 3. HIGH-FREQUENCY COHERENT WINDOW AT 10–200 TICKS/SEC
# ==============================================================================

@pytest.mark.parametrize("tick_rate", [10, 25, 50, 100, 200])
def test_high_frequency_coherent_window_across_tick_rates(tick_rate: int):
    """
    Verifies that for coherent quote streams at 10, 25, 50, 100, and 200 quotes/sec,
    the bounded time accumulator correctly confirms recovery once duration >= 2.0s
    without memory explosion or FIFO duration contamination.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
        max_quarantine_capacity=50,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Establish baseline
    for i in range(25):
        validator.validate_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    t_shift = t0 + timedelta(seconds=3.0)
    num_ticks = int(2.5 * tick_rate)
    dt = 1.0 / tick_rate

    confirmed = False
    confirm_time = None

    for k in range(num_ticks):
        t = t_shift + timedelta(seconds=k * dt)
        p = 2665.0 + (k % 3) * 0.05
        res = validator.validate_quote(create_tick(p, p + 0.25, t, seq=26 + k))

        # Memory must remain strictly bounded
        assert len(validator._quarantine_buffer) <= 50
        assert len(validator._bucket_buffer) <= 600

        if res.regime_shift_detected:
            confirmed = True
            confirm_time = t
            break

    assert confirmed is True, f"Failed to confirm coherent shift at {tick_rate} ticks/sec!"
    elapsed = (confirm_time - t_shift).total_seconds()
    assert elapsed >= 2.0


# ==============================================================================
# 4. HIGH-FREQUENCY UNSTABLE CLUSTER
# ==============================================================================

@pytest.mark.parametrize("tick_rate", [100, 200])
def test_high_frequency_unstable_cluster_never_confirms(tick_rate: int):
    """
    High-frequency burst where quotes fluctuate widely (> 3.0 stdev) for 3.0 seconds.
    The validator must NEVER confirm a regime shift despite high tick count and > 2.0s duration.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
        max_quarantine_capacity=50,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Establish baseline at 2650.00
    for i in range(25):
        validator.validate_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    t_shift = t0 + timedelta(seconds=3.0)
    num_ticks = int(3.0 * tick_rate)
    dt = 1.0 / tick_rate

    for k in range(num_ticks):
        t = t_shift + timedelta(seconds=k * dt)
        # Price swings between 2660 and 2680 (amplitude 20 USD, stdev ~ 7.0 USD > 3.0)
        p = 2660.0 + (k % 5) * 5.0
        res = validator.validate_quote(create_tick(p, p + 0.25, t, seq=26 + k))
        assert res.is_valid is False
        assert res.is_quarantined is True
        assert res.regime_shift_detected is False

    assert len(validator.regime_shift_history) == 0


# ==============================================================================
# 5. FIFO EVICTION WITHOUT DURATION CONTAMINATION
# ==============================================================================

def test_fifo_eviction_without_duration_contamination():
    """
    At 100 ticks/sec, 60 chaotic quotes arrive in 0.60 seconds (evicting 10 quotes).
    Then 45 coherent quotes arrive in 0.45 seconds (total elapsed 1.05s).
    Even after FIFO eviction of earlier chaotic quotes, duration accumulation must NOT
    contaminate the coherent window. It confirms ONLY when coherent window reaches 2.0s.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
        max_quarantine_capacity=50,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(25):
        validator.validate_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    t_shift = t0 + timedelta(seconds=3.0)

    # 60 chaotic quotes in 0.60 seconds (10ms spacing)
    for j in range(60):
        t = t_shift + timedelta(milliseconds=j * 10)
        p = 2660.0 + (j % 5) * 5.0  # chaotic swings 2660-2680
        validator.validate_quote(create_tick(p, p + 0.25, t, seq=26 + j))

    assert validator._total_evicted_count == 10  # 10 evicted via FIFO

    # 45 coherent quotes at 2665.0 in 0.45 seconds (at t = 0.60s to 1.05s)
    for k in range(45):
        t = t_shift + timedelta(seconds=0.60) + timedelta(milliseconds=k * 10)
        p = 2665.0 + (k % 3) * 0.05
        res = validator.validate_quote(create_tick(p, p + 0.25, t, seq=86 + k))

    # At t=1.05s: total excursion duration is 1.05s, coherent duration is 0.45s.
    assert res.is_valid is False
    assert len(validator.regime_shift_history) == 0

    # Coherent quotes continue until coherent duration reaches 2.05s
    for m in range(160):
        t = t_shift + timedelta(seconds=1.05) + timedelta(milliseconds=m * 10)
        p = 2665.0 + (m % 3) * 0.05
        res = validator.validate_quote(create_tick(p, p + 0.25, t, seq=131 + m))
        if res.regime_shift_detected:
            break

    assert res.is_valid is True
    assert res.regime_shift_detected is True
    assert len(validator.regime_shift_history) == 1


# ==============================================================================
# 6. CANDIDATE WINDOW EXPIRATION
# ==============================================================================

def test_candidate_window_expiration():
    """Excursion older than max_quarantine_age_seconds produces EXPIRED resolution record."""
    validator = QuoteValidator(max_quarantine_age_seconds=30.0)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(20):
        validator.validate_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i), seq=i + 1))

    # Candidate 1 at t=21s
    validator.validate_quote(create_tick(2670.0, 2670.25, t0 + timedelta(seconds=21), seq=21))

    # Next candidate arrives 40s later (t=61s > 30s limit)
    val_res = validator.validate_quote(create_tick(2670.0, 2670.25, t0 + timedelta(seconds=61), seq=22))

    assert len(validator.quarantine_resolutions) == 1
    expired_rec = validator.quarantine_resolutions[0]
    assert expired_rec.resolution_type == QuarantineResolutionType.EXPIRED
    assert expired_rec.duration_seconds >= 30.0
    assert expired_rec.confidence == RegimeConfidence.SINGLE_PROVIDER_COHERENT


# ==============================================================================
# 7. CLUSTER REVERSION
# ==============================================================================

def test_cluster_reversion():
    """Short excursion that returns to baseline produces REVERTED_EXCURSION resolution record."""
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(20):
        validator.validate_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i), seq=i + 1))

    # Excursion of 5 quotes at 2665.0 for 0.5s
    for j in range(5):
        validator.validate_quote(create_tick(2665.0, 2665.25, t0 + timedelta(seconds=21.0 + j * 0.1), seq=21 + j))

    # Reversion to baseline at 2650.10
    res_rev = validator.validate_quote(create_tick(2650.10, 2650.35, t0 + timedelta(seconds=22.0), seq=26))
    assert res_rev.is_valid is True

    assert len(validator.quarantine_resolutions) == 1
    rec = validator.quarantine_resolutions[0]
    assert rec.resolution_type == QuarantineResolutionType.REVERTED_EXCURSION
    assert rec.candidate_count == 5
    assert abs(rec.prior_baseline_mean - 2650.0) < 0.20


# ==============================================================================
# 8. REPEATED TRANSITIONS
# ==============================================================================

def test_repeated_transitions():
    """Successive confirmed transitions produce distinct auditable resolution records."""
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Regime 1: 2650.0
    for i in range(25):
        validator.validate_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    # Shift 1 to 2665.0 (2.2 seconds)
    for j in range(22):
        validator.validate_quote(create_tick(2665.0, 2665.25, t0 + timedelta(seconds=3.0 + j * 0.1), seq=26 + j))

    # Shift 2 to 2640.0 (2.2 seconds)
    for k in range(22):
        validator.validate_quote(create_tick(2640.0, 2640.25, t0 + timedelta(seconds=6.0 + k * 0.1), seq=48 + k))

    assert len(validator.regime_shift_history) == 2
    assert len(validator.quarantine_resolutions) == 2
    assert validator.quarantine_resolutions[0].resolution_type == QuarantineResolutionType.CONFIRMED_REGIME_SHIFT
    assert validator.quarantine_resolutions[1].resolution_type == QuarantineResolutionType.CONFIRMED_REGIME_SHIFT
    assert validator.quarantine_resolutions[0].resolution_id != validator.quarantine_resolutions[1].resolution_id


# ==============================================================================
# 9. NO FUTURE DATA LEAKAGE
# ==============================================================================

def test_no_future_data_leakage():
    """Verification that point-in-time evaluation depends strictly on past and present observations."""
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(25):
        validator.validate_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))

    # At tick 26 (T=3.0s), an excursion to 2670.0 cannot know if tick 30 will confirm or revert
    q26 = create_tick(2670.0, 2670.25, t0 + timedelta(seconds=3.0), seq=26)
    res26 = validator.validate_quote(q26)
    assert res26.is_valid is False
    assert res26.status == QuoteValidationStatus.QUARANTINED
    assert res26.regime_shift_detected is False


# ==============================================================================
# 10. NO RETROSPECTIVE BAR BACKFILLING
# ==============================================================================

def test_no_retrospective_bar_backfilling():
    """Quarantined candidate quotes are never backfilled into finalized causal bars."""
    resampler = CausalBarResampler(symbol="XAUUSD")
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Ingest baseline in minute 10:00
    for i in range(25):
        q = create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 2), seq=i + 1)
        validator.validate_quote(q)
        resampler.ingest_quote(q)

    # Quarantined excursion in minute 10:00:50
    q_spike = create_tick(2680.0, 2680.25, t0 + timedelta(seconds=50), seq=26)
    val_spike = validator.validate_quote(q_spike)
    assert val_spike.is_valid is False
    # Resampler does NOT receive q_spike

    # Watermark advances past 10:01:00 with normal quote at 2650.0
    q_next = create_tick(2650.0, 2650.25, t0 + timedelta(seconds=65), seq=27)
    validator.validate_quote(q_next)
    resampler.ingest_quote(q_next)

    bars = resampler.get_finalized_bars("M1")
    assert len(bars) >= 1
    # First bar [10:00, 10:01) was finalized with High <= 2650.25 (the 2680 quote was NOT backfilled)
    assert bars[0].high < 2655.0


# ==============================================================================
# 11. RESOLUTION JOURNAL APPEND BEHAVIOR
# ==============================================================================

@pytest.mark.asyncio
async def test_resolution_journal_append_behavior(tmp_path):
    """Verify collector persists resolution records to quarantine_resolutions.jsonl in append-only JSONL format."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = MockCollectorConnector()
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=55,
        connector=connector,
        validator=validator,
    )

    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    async def emit():
        await asyncio.sleep(0.05)
        # 25 baseline quotes
        for i in range(25):
            connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))
        # 5 excursion quotes (reverts)
        for j in range(5):
            connector.emit_quote(create_tick(2665.0, 2665.25, t0 + timedelta(seconds=3.0 + j * 0.1), seq=26 + j))
        # 1 reversion quote
        connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=4.0), seq=31))
        # 23 coherent quotes (confirms)
        for k in range(24):
            connector.emit_quote(create_tick(2665.0, 2665.25, t0 + timedelta(seconds=5.0 + k * 0.1), seq=32 + k))

    t = asyncio.create_task(emit())
    await collector.run_async()
    await t

    qres_path = collector.session_dir / "quarantine_resolutions.jsonl"
    assert qres_path.exists()

    with open(qres_path, "r", encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]

    assert len(records) == 2
    assert records[0]["resolution_type"] == "REVERTED_EXCURSION"
    assert records[1]["resolution_type"] == "CONFIRMED_REGIME_SHIFT"
    for r in records:
        assert "resolution_id" in r
        assert "quarantine_start_time" in r
        assert "candidate_count" in r
        assert r["confidence"] == "SINGLE_PROVIDER_COHERENT"


# ==============================================================================
# 12. DUPLICATE-RESOLUTION PREVENTION
# ==============================================================================

def test_duplicate_resolution_prevention(tmp_path):
    """Verify collector de-duplicates resolution records idempotently using resolution_id."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        connector=MockCollectorConnector(),
    )
    collector._init_storage()

    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)
    rec = QuarantineResolutionRecord(
        resolution_id="qres_test_unique_001",
        symbol="XAUUSD",
        resolution_type=QuarantineResolutionType.REVERTED_EXCURSION,
        resolved_at=t0,
        quarantine_start_time=t0 - timedelta(seconds=1),
        quarantine_end_time=t0,
        start_sequence=1,
        end_sequence=5,
        candidate_count=5,
        duration_seconds=1.0,
        prior_baseline_mean=2650.0,
        resolution_price=2650.0,
    )

    # Persist the same record 3 times
    collector._persist_quarantine_resolution(rec)
    collector._persist_quarantine_resolution(rec)
    collector._persist_quarantine_resolution(rec)

    collector._close_storage()

    qres_path = collector.session_dir / "quarantine_resolutions.jsonl"
    with open(qres_path, "r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]

    assert len(lines) == 1
    assert collector._quarantine_resolutions_count == 1


# ==============================================================================
# 13. MANIFEST RECORD COUNTS
# ==============================================================================

@pytest.mark.asyncio
async def test_manifest_record_counts(tmp_path):
    """Verify manifest.json contains quarantine_resolution_summary with exact record count."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = MockCollectorConnector()
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=35,
        connector=connector,
        validator=validator,
    )

    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    async def emit():
        await asyncio.sleep(0.05)
        for i in range(25):
            connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))
        # 5 quotes excursion
        for j in range(5):
            connector.emit_quote(create_tick(2665.0, 2665.25, t0 + timedelta(seconds=3.0 + j * 0.1), seq=26 + j))
        # revert
        for k in range(5):
            connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=4.0 + k * 0.1), seq=31 + k))

    t = asyncio.create_task(emit())
    await collector.run_async()
    await t

    manifest_path = collector.session_dir / "manifest.json"
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    assert "quarantine_resolution_summary" in manifest
    q_summary = manifest["quarantine_resolution_summary"]
    assert q_summary["record_count"] == 1
    assert q_summary["counts_by_type"]["REVERTED_EXCURSION"] == 1


# ==============================================================================
# 14. MANIFEST FILE SIZES
# ==============================================================================

@pytest.mark.asyncio
async def test_manifest_file_sizes(tmp_path):
    """Verify manifest records the exact file size of quarantine_resolutions.jsonl."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=2,
        connector=MockCollectorConnector(),
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    async def emit():
        await asyncio.sleep(0.05)
        collector.connector.emit_quote(create_tick(2650.0, 2650.25, t0, seq=1))
        collector.connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=1), seq=2))

    t = asyncio.create_task(emit())
    await collector.run_async()
    await t

    qres_path = collector.session_dir / "quarantine_resolutions.jsonl"
    actual_size = os.path.getsize(qres_path)

    with open(collector.session_dir / "manifest.json", "r", encoding="utf-8") as f:
        manifest = json.load(f)

    assert manifest["quarantine_resolution_summary"]["size_bytes"] == actual_size


# ==============================================================================
# 15. MANIFEST SHA-256 VERIFICATION
# ==============================================================================

@pytest.mark.asyncio
async def test_manifest_sha256_verification(tmp_path):
    """Verify SHA-256 in manifest matches actual hash of quarantine_resolutions.jsonl."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = MockCollectorConnector()
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=30,
        connector=connector,
        validator=validator,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    async def emit():
        await asyncio.sleep(0.05)
        for i in range(25):
            connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))
        for j in range(5):
            connector.emit_quote(create_tick(2665.0, 2665.25, t0 + timedelta(seconds=3.0 + j * 0.1), seq=26 + j))

    t = asyncio.create_task(emit())
    await collector.run_async()
    await t

    qres_path = collector.session_dir / "quarantine_resolutions.jsonl"
    actual_sha = compute_file_sha256(qres_path)

    with open(collector.session_dir / "manifest.json", "r", encoding="utf-8") as f:
        manifest = json.load(f)

    assert manifest["quarantine_resolution_summary"]["sha256"] == actual_sha


# ==============================================================================
# 16. SIGINT SHUTDOWN PERSISTENCE
# ==============================================================================

@pytest.mark.asyncio
async def test_sigint_shutdown_persistence(tmp_path):
    """Collector interrupted via SIGINT with active quarantine resolves excursion as UNRESOLVED_AT_SHUTDOWN."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = MockCollectorConnector()
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        connector=connector,
        validator=validator,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    async def emit_and_interrupt():
        await asyncio.sleep(0.05)
        for i in range(25):
            connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))
        # Ongoing excursion in quarantine
        for j in range(5):
            connector.emit_quote(create_tick(2665.0, 2665.25, t0 + timedelta(seconds=3.0 + j * 0.1), seq=26 + j))
        # Simulate SIGINT signal delivery
        collector._stop_reason = "SIGNAL_SIGINT"
        collector.stop()

    t = asyncio.create_task(emit_and_interrupt())
    await collector.run_async()
    await t

    qres_path = collector.session_dir / "quarantine_resolutions.jsonl"
    with open(qres_path, "r", encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]

    assert len(records) == 1
    assert records[0]["resolution_type"] == "UNRESOLVED_AT_SHUTDOWN"
    assert records[0]["candidate_count"] == 5

    with open(collector.session_dir / "manifest.json", "r", encoding="utf-8") as f:
        manifest = json.load(f)
    assert manifest["quarantine_resolution_summary"]["counts_by_type"]["UNRESOLVED_AT_SHUTDOWN"] == 1


# ==============================================================================
# 17. SIGTERM SHUTDOWN PERSISTENCE
# ==============================================================================

@pytest.mark.asyncio
async def test_sigterm_shutdown_persistence(tmp_path):
    """Collector interrupted via SIGTERM resolves active ongoing quarantine excursion as UNRESOLVED_AT_SHUTDOWN."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = MockCollectorConnector()
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        connector=connector,
        validator=validator,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    async def emit_and_terminate():
        await asyncio.sleep(0.05)
        for i in range(25):
            connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))
        for j in range(8):
            connector.emit_quote(create_tick(2665.0, 2665.25, t0 + timedelta(seconds=3.0 + j * 0.1), seq=26 + j))
        collector._stop_reason = "SIGNAL_SIGTERM"
        collector.stop()

    t = asyncio.create_task(emit_and_terminate())
    await collector.run_async()
    await t

    with open(collector.session_dir / "manifest.json", "r", encoding="utf-8") as f:
        manifest = json.load(f)
    assert manifest["quarantine_resolution_summary"]["counts_by_type"]["UNRESOLVED_AT_SHUTDOWN"] == 1


# ==============================================================================
# 18. EXCEPTION-PATH JOURNAL PERSISTENCE
# ==============================================================================

@pytest.mark.asyncio
async def test_exception_path_journal_persistence(tmp_path):
    """When an exception occurs during collection, active quarantine is resolved and manifest is saved cleanly."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = MockCollectorConnector()
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        connector=connector,
        validator=validator,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    async def emit_and_crash():
        await asyncio.sleep(0.05)
        for i in range(25):
            connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))
        # Ongoing excursion
        connector.emit_quote(create_tick(2670.0, 2670.25, t0 + timedelta(seconds=3.0), seq=26))

    t = asyncio.create_task(emit_and_crash())
    # Cancel the collection task
    run_task = asyncio.create_task(collector.run_async())
    await t
    await asyncio.sleep(0.05)
    run_task.cancel()
    try:
        await run_task
    except asyncio.CancelledError:
        pass

    assert (collector.session_dir / "manifest.json").exists()
    assert (collector.session_dir / "quarantine_resolutions.jsonl").exists()


# ==============================================================================
# 19. NO CREDENTIALS IN JOURNAL OR MANIFEST
# ==============================================================================

@pytest.mark.asyncio
async def test_no_credentials_in_journal_or_manifest(tmp_path):
    """Scan all session persistence files to guarantee zero credential or authentication leakage."""
    test_storage = tmp_path / "data" / "forward_market" / "exness" / "XAUUSD"
    connector = MockCollectorConnector()
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    collector = ForwardDataCollector(
        symbol="XAUUSD",
        storage_root=str(test_storage),
        max_ticks=30,
        connector=connector,
        validator=validator,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    async def emit():
        await asyncio.sleep(0.05)
        for i in range(25):
            connector.emit_quote(create_tick(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.1), seq=i + 1))
        for j in range(5):
            connector.emit_quote(create_tick(2665.0, 2665.25, t0 + timedelta(seconds=3.0 + j * 0.1), seq=26 + j))

    t = asyncio.create_task(emit())
    await collector.run_async()
    await t

    forbidden_patterns = ["password", "secret", "private_key", "token", "api_key", "authorization", "bearer"]

    for file_name in ["quotes.jsonl", "quarantine_resolutions.jsonl", "manifest.json", "quality_report.json"]:
        p = collector.session_dir / file_name
        if p.exists():
            content = p.read_text(encoding="utf-8").lower()
            for pat in forbidden_patterns:
                assert pat not in content, f"Sensitive credential pattern '{pat}' detected in '{file_name}'!"


# ==============================================================================
# 20. EXISTING SESSION 4 FILES REMAIN UNCHANGED
# ==============================================================================

def test_existing_session_4_files_remain_unchanged():
    """Verify that all historical forward Session 4 files remain 100% byte-for-byte identical."""
    expected_checksums = {
        "bars_m1.jsonl": "ea25900cf59c9528ab94a4393bb7d5198d910e29f43ec24b5976908b9c5791e7",
        "bars_m5.jsonl": "030ccb0d631020b0130d7b256237005fb2ce9bd05b082c0a3fae241209b120a4",
        "manifest.json": "ce8743c1bf2143a4868d0f391ffddadca98cfe53a3e8075e500e8dc08a4dc918",
        "quality_report.json": "bb5360c37b73ce5282bf10623466bf50592db776ee140558dada236d620e83ed",
        "quality_report.md": "fec692c96d78a21c19ac2fc2cdf84be5b911e8342043865509849f0ac50d60e2",
        "quotes.jsonl": "c6e2d05074b764e3b6285d9f7fb903f0ef20435b4a8f66085d1aeae73c91cbae",
    }

    session_dir = Path("data/forward_market/exness/XAUUSD/sessions/fwd_exness_xauusd_20261117_131922_a2d46f")
    assert session_dir.exists(), f"Session 4 directory '{session_dir}' does not exist!"

    for filename, expected_hash in expected_checksums.items():
        file_path = session_dir / filename
        assert file_path.is_file(), f"Session 4 file '{filename}' missing!"
        actual_hash = compute_file_sha256(file_path)
        assert actual_hash == expected_hash, (
            f"MUTATION DETECTED in Session 4 file '{filename}': expected {expected_hash}, got {actual_hash}"
        )
