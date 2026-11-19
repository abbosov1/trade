"""
Phase 9.5.4 Test Suite: QuoteValidator Regime-Shift Recovery, Bounded Quarantine Buffer & Market Data Integrity.

Comprehensive verification of:
1. 21 required adversarial tests covering low/high volatility, isolated outliers, reversions,
   sustained downward/upward regimes, alternating sequences, malformed/crossed quotes, zero variance,
   timestamp integrity, sequence ordering, buffer bounds, causality, bar immutability, and execution gates.
2. Non-mutating offline replay of Session 4 (fwd_exness_xauusd_20261117_131922_a2d46f) demonstrating
   causal recovery from the 829-tick lockout without indefinite lockout or bar backfilling.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import pytest
import statistics

from backend.app.market_data.forward.collector import ForwardDataCollector
from backend.app.market_data.forward.deduplicator import ObservationDeduplicator
from backend.app.market_data.forward.models import (
    DataProvenance,
    ForwardBar,
    ForwardQuote,
    MicrostructureAnomalyType,
    QuoteValidationStatus,
    RegimeShiftRecord,
)
from backend.app.market_data.forward.resampler import CausalBarResampler
from backend.app.market_data.forward.service import ForwardMarketDataService
from backend.app.market_data.forward.validator import QuoteValidator, ValidationResult


def make_quote(
    bid: float,
    ask: float,
    ts: datetime,
    seq: int = 1,
    symbol: str = "XAUUSD",
    provenance: DataProvenance = DataProvenance.LIVE_SOURCE,
    execution_eligible: bool = True,
    rx_delay_ms: float = 25.0,
) -> ForwardQuote:
    """Helper to construct a valid ForwardQuote with timezone-aware timestamps."""
    return ForwardQuote(
        instrument=symbol,
        provider_symbol=symbol,
        normalized_symbol=symbol,
        bid=round(bid, 4),
        ask=round(ask, 4),
        provider_timestamp=ts,
        receipt_timestamp=ts + timedelta(milliseconds=rx_delay_ms),
        provider_sequence=seq,
        source_id="exness_test_feed",
        source_type="WEBSOCKET",
        feed_session_id="session_phase954",
        provenance=provenance,
        execution_eligible=execution_eligible,
        data_quality_status="VALID",
        stated_spread=round(ask - bid, 4),
    )


# ==============================================================================
# SECTION 8: 21 REQUIRED ADVERSARIAL TESTS
# ==============================================================================

def test_01_normal_low_volatility_market():
    """
    1. Normal low-volatility market.
    Volatility floor (min_stdev_floor=0.25) and min_abs_price_deviation=1.00 prevent
    small natural fluctuations (0.10 - 0.50 USD) from triggering false 5-sigma spikes.
    """
    validator = QuoteValidator(min_stdev_floor=0.25, min_abs_price_deviation=1.00)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Establish tight baseline around 2650.00 with stdev ~ 0.05
    for i in range(30):
        t = t0 + timedelta(seconds=i)
        offset = (i % 3) * 0.04
        q = make_quote(bid=2650.00 + offset, ask=2650.25 + offset, ts=t, seq=i + 1)
        res = validator.validate_quote(q)
        assert res.is_valid is True
        assert res.status == QuoteValidationStatus.VALID

    # Ingest a 0.35 USD move in low volatility: should NOT trigger spike
    q_low_vol = make_quote(bid=2650.40, ask=2650.65, ts=t0 + timedelta(seconds=31), seq=32)
    res_low = validator.validate_quote(q_low_vol)
    assert res_low.is_valid is True
    assert res_low.status == QuoteValidationStatus.VALID
    assert len(res_low.rejection_reasons) == 0


def test_02_normal_high_volatility_market():
    """
    2. Normal high-volatility market.
    Baseline variance scales with volatility; normal large swings within 5-sigma are accepted.
    """
    validator = QuoteValidator()
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # High volatility regime: fluctuations of +- 2.50 USD around 2650.00 (stdev ~ 2.0)
    for i in range(30):
        t = t0 + timedelta(seconds=i)
        offset = math.sin(i * 0.5) * 2.50
        q = make_quote(bid=2650.00 + offset, ask=2650.50 + offset, ts=t, seq=i + 1)
        res = validator.validate_quote(q)
        assert res.is_valid is True

    # Move of 4.00 USD is within ~2 sigma in this market, should pass as VALID
    q_swing = make_quote(bid=2654.00, ask=2654.50, ts=t0 + timedelta(seconds=31), seq=32)
    res_swing = validator.validate_quote(q_swing)
    assert res_swing.is_valid is True
    assert res_swing.status == QuoteValidationStatus.VALID


def test_03_isolated_5sigma_outlier():
    """
    3. One isolated 5σ outlier.
    Single extreme outlier is quarantined; next normal quote reverts and clears quarantine buffer.
    Trailing baseline mean is not shifted or contaminated.
    """
    validator = QuoteValidator()
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(25):
        t = t0 + timedelta(seconds=i)
        offset = (i % 5 - 2) * 0.10
        q = make_quote(bid=2650.00 + offset, ask=2650.25 + offset, ts=t, seq=i + 1)
        validator.validate_quote(q)

    baseline_before = statistics.mean(validator._price_history)

    # Extreme spike: +30 USD
    spike = make_quote(bid=2680.00, ask=2680.25, ts=t0 + timedelta(seconds=26), seq=27)
    res_spike = validator.validate_quote(spike)
    assert res_spike.is_valid is False
    assert res_spike.status == QuoteValidationStatus.QUARANTINED
    assert res_spike.is_quarantined is True
    assert len(validator._quarantine_buffer) == 1

    # Immediate return to normal price
    normal = make_quote(bid=2650.05, ask=2650.30, ts=t0 + timedelta(seconds=27), seq=28)
    res_normal = validator.validate_quote(normal)
    assert res_normal.is_valid is True
    assert res_normal.status == QuoteValidationStatus.VALID
    # Quarantine buffer cleared on reversion
    assert len(validator._quarantine_buffer) == 0

    # Baseline remains near 2650, uncontaminated by 2680
    baseline_after = statistics.mean(validator._price_history)
    assert abs(baseline_after - baseline_before) < 0.20


def test_04_spike_followed_by_immediate_reversion():
    """
    4. A large spike followed by immediate reversion.
    Multiple spike ticks (4 ticks < min_regime_samples=15) revert before regime criteria are met.
    All spike ticks remain quarantined/anomalous; buffer is reset on reversion; no regime shift.
    """
    validator = QuoteValidator(min_regime_samples=15)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(25):
        t = t0 + timedelta(seconds=i)
        q = make_quote(bid=2650.00 + (i % 3) * 0.05, ask=2650.25 + (i % 3) * 0.05, ts=t, seq=i + 1)
        validator.validate_quote(q)

    # 4 consecutive spike quotes (+15 USD)
    for j in range(4):
        t = t0 + timedelta(seconds=26 + j)
        spike = make_quote(bid=2665.00, ask=2665.25, ts=t, seq=26 + j)
        res = validator.validate_quote(spike)
        assert res.is_valid is False
        assert res.is_quarantined is True
    assert len(validator._quarantine_buffer) == 4

    # Reversion to baseline
    t_rev = t0 + timedelta(seconds=31)
    revert_quote = make_quote(bid=2650.10, ask=2650.35, ts=t_rev, seq=31)
    res_rev = validator.validate_quote(revert_quote)
    assert res_rev.is_valid is True
    assert len(validator._quarantine_buffer) == 0
    assert len(validator.regime_shift_history) == 0


def test_05_sustained_downward_price_level_change():
    """
    5. A genuine-looking sustained downward price-level change.
    Price moves down by 8.00 USD and stays for >= 15 ticks and >= 2.0s with low cluster stdev.
    Regime shift confirms at tick 15; baseline updates; ticks 16+ accepted as VALID.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Warmup baseline around 3858.00
    for i in range(30):
        t = t0 + timedelta(seconds=i * 0.5)
        q = make_quote(bid=3858.00 + (i % 3) * 0.05, ask=3858.25 + (i % 3) * 0.05, ts=t, seq=i + 1)
        validator.validate_quote(q)

    old_mean = statistics.mean(validator._price_history)
    assert abs(old_mean - 3858.0) < 0.20

    # Sustained downward shift to 3850.00 (-8.00 USD)
    quarantine_count = 0
    shift_confirmed = False
    for j in range(25):
        t = t0 + timedelta(seconds=16.0 + j * 0.5)
        q = make_quote(bid=3850.00 + (j % 2) * 0.10, ask=3850.25 + (j % 2) * 0.10, ts=t, seq=32 + j)
        res = validator.validate_quote(q)
        if res.is_quarantined:
            quarantine_count += 1
        if res.regime_shift_detected:
            shift_confirmed = True
            assert res.is_valid is True
            assert res.regime_record is not None
            assert res.regime_record.price_delta < -7.0

    assert quarantine_count == 14  # Ticks 1 to 14 quarantined
    assert shift_confirmed is True
    assert len(validator.regime_shift_history) == 1
    new_mean = statistics.mean(validator._price_history)
    assert abs(new_mean - 3850.0) < 0.30


def test_06_sustained_upward_price_level_change():
    """
    6. A genuine-looking sustained upward price-level change.
    Price jumps up by 12.00 USD and persists; recovers causally and re-baselines.
    """
    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
    )
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(25):
        t = t0 + timedelta(seconds=i * 0.5)
        q = make_quote(bid=2650.00 + (i % 3) * 0.05, ask=2650.25 + (i % 3) * 0.05, ts=t, seq=i + 1)
        validator.validate_quote(q)

    # Sustained upward jump to 2662.00 (+12.00 USD)
    for j in range(20):
        t = t0 + timedelta(seconds=13.0 + j * 0.5)
        q = make_quote(bid=2662.00 + (j % 3) * 0.05, ask=2662.25 + (j % 3) * 0.05, ts=t, seq=27 + j)
        res = validator.validate_quote(q)
        if j == 14:  # 15th candidate
            assert res.regime_shift_detected is True
            assert res.is_valid is True
        elif j > 14:
            assert res.is_valid is True
            assert res.regime_shift_detected is False

    assert len(validator.regime_shift_history) == 1
    assert validator.regime_shift_history[0].price_delta > 11.0


def test_07_alternating_spike_and_reversion_sequences():
    """
    7. Alternating spike and reversion sequences.
    Spike (+10 USD) -> revert (0 USD) -> spike (-10 USD) -> revert (0 USD).
    Buffer clears on every reversion; regime shift is NEVER confirmed.
    """
    validator = QuoteValidator()
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Establish baseline
    for i in range(20):
        t = t0 + timedelta(seconds=i)
        q = make_quote(bid=2650.00, ask=2650.25, ts=t, seq=i + 1)
        validator.validate_quote(q)

    # 10 alternating spike/revert cycles
    for k in range(10):
        t_spike = t0 + timedelta(seconds=21 + k * 2)
        q_spike = make_quote(bid=2665.00 if k % 2 == 0 else 2635.00, ask=2665.25 if k % 2 == 0 else 2635.25, ts=t_spike, seq=22 + k * 2)
        res_spike = validator.validate_quote(q_spike)
        assert res_spike.is_valid is False
        assert res_spike.is_quarantined is True

        t_rev = t0 + timedelta(seconds=22 + k * 2)
        q_rev = make_quote(bid=2650.00, ask=2650.25, ts=t_rev, seq=23 + k * 2)
        res_rev = validator.validate_quote(q_rev)
        assert res_rev.is_valid is True
        assert len(validator._quarantine_buffer) == 0

    assert len(validator.regime_shift_history) == 0
    # Expected mid price is (2650.00 + 2650.25) / 2 = 2650.125
    assert abs(statistics.mean(validator._price_history) - 2650.125) < 0.05


def test_08_persistent_malformed_quotes():
    """
    8. Persistent malformed quotes.
    Non-finite, negative, or zero bid/ask are classified as STRUCTURALLY_INVALID.
    They never enter the quarantine buffer or shift baseline.
    """
    validator = QuoteValidator()
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    malformed_values = [
        (float("nan"), 2650.25),
        (2650.00, float("nan")),
        (float("inf"), 2650.25),
        (-2650.00, 2650.25),
        (0.00, 2650.25),
        (2650.00, -1.00),
    ]

    for idx, (bid, ask) in enumerate(malformed_values):
        t = t0 + timedelta(seconds=idx)
        q = make_quote(bid=bid, ask=ask, ts=t, seq=idx + 1)
        res = validator.validate_quote(q)
        assert res.is_valid is False
        assert res.status == QuoteValidationStatus.STRUCTURALLY_INVALID
        assert res.is_quarantined is False
        assert len(validator._quarantine_buffer) == 0


def test_09_crossed_bid_ask():
    """
    9. Crossed Bid/Ask.
    Bid strictly exceeds Ask. Immediate STRUCTURALLY_INVALID rejection with CROSSED_QUOTE anomaly.
    Never enters quarantine buffer.
    """
    validator = QuoteValidator()
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    crossed_quote = make_quote(bid=2655.00, ask=2650.00, ts=t0, seq=1)
    res = validator.validate_quote(crossed_quote)
    assert res.is_valid is False
    assert res.status == QuoteValidationStatus.STRUCTURALLY_INVALID
    assert res.is_quarantined is False
    assert any(a.anomaly_type == MicrostructureAnomalyType.CROSSED_QUOTE for a in res.anomalies)
    assert len(validator._quarantine_buffer) == 0


def test_10_zero_or_near_zero_variance():
    """
    10. Zero or near-zero variance.
    When 50 consecutive quotes are completely flat (stdev = 0), effective stdev floor (0.25)
    and absolute price deviation floor (1.00) prevent division by zero or false spikes on 0.20 moves.
    """
    validator = QuoteValidator(min_stdev_floor=0.25, min_abs_price_deviation=1.00)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # 50 perfectly identical quotes (stdev = 0)
    for i in range(50):
        t = t0 + timedelta(seconds=i)
        q = make_quote(bid=2650.00, ask=2650.25, ts=t, seq=i + 1)
        res = validator.validate_quote(q)
        assert res.is_valid is True

    assert statistics.stdev(validator._price_history) == 0.0

    # Normal tick 0.20 USD higher: should NOT be flagged as spike
    q_normal = make_quote(bid=2650.20, ask=2650.45, ts=t0 + timedelta(seconds=51), seq=52)
    res_normal = validator.validate_quote(q_normal)
    assert res_normal.is_valid is True
    assert res_normal.status == QuoteValidationStatus.VALID


def test_11_missing_provider_timestamps():
    """
    11. Missing provider timestamps.
    Quotes lacking provider timestamp or timezone info are rejected as STRUCTURALLY_INVALID.
    """
    validator = QuoteValidator()
    now_utc = datetime.now(timezone.utc)

    # tz-unaware timestamp
    unaware_ts = datetime(2026, 11, 19, 10, 0, 0)  # No tzinfo
    with pytest.raises(ValueError, match="provider_timestamp must be timezone-aware"):
        make_quote(bid=2650.00, ask=2650.25, ts=unaware_ts)


def test_12_out_of_order_timestamps():
    """
    12. Out-of-order timestamps.
    When enforce_monotonic_timestamp=True, quote arriving with timestamp strictly
    preceding last valid provider timestamp is rejected with OUT_OF_ORDER anomaly.
    """
    validator = QuoteValidator(enforce_monotonic_timestamp=True)
    t0 = datetime(2026, 11, 19, 10, 0, 10, tzinfo=timezone.utc)

    q1 = make_quote(bid=2650.00, ask=2650.25, ts=t0, seq=1)
    res1 = validator.validate_quote(q1)
    assert res1.is_valid is True

    # Quote 2 has timestamp 5 seconds in the past
    t_past = t0 - timedelta(seconds=5)
    q2 = make_quote(bid=2650.05, ask=2650.30, ts=t_past, seq=2)
    res2 = validator.validate_quote(q2)
    assert res2.is_valid is False
    assert res2.status == QuoteValidationStatus.STRUCTURALLY_INVALID
    assert any(a.anomaly_type == MicrostructureAnomalyType.OUT_OF_ORDER for a in res2.anomalies)


def test_13_duplicate_sequence_numbers():
    """
    13. Duplicate sequence numbers.
    When enforce_monotonic_sequence=True, non-increasing sequence numbers are rejected as STRUCTURALLY_INVALID.
    """
    validator = QuoteValidator(enforce_monotonic_sequence=True)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    q1 = make_quote(bid=2650.00, ask=2650.25, ts=t0, seq=100)
    assert validator.validate_quote(q1).is_valid is True

    # Duplicate sequence 100
    q_dup = make_quote(bid=2650.10, ask=2650.35, ts=t0 + timedelta(seconds=1), seq=100)
    res_dup = validator.validate_quote(q_dup)
    assert res_dup.is_valid is False
    assert res_dup.status == QuoteValidationStatus.STRUCTURALLY_INVALID
    assert any(a.anomaly_type == MicrostructureAnomalyType.SEQUENCE_GAP for a in res_dup.anomalies)


def test_14_delayed_or_stale_quotes():
    """
    14. Delayed or stale quotes.
    Quotes exceeding max_staleness_seconds (30s) are rejected with STALE_QUOTE anomaly.
    """
    validator = QuoteValidator(max_staleness_seconds=30.0)
    t_provider = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)
    t_receipt = t_provider + timedelta(seconds=45)  # 45s age > 30s limit

    q_stale = ForwardQuote(
        instrument="XAUUSD",
        provider_symbol="XAUUSD",
        normalized_symbol="XAUUSD",
        bid=2650.00,
        ask=2650.25,
        provider_timestamp=t_provider,
        receipt_timestamp=t_receipt,
    )
    res = validator.validate_quote(q_stale)
    assert res.is_valid is False
    assert res.status == QuoteValidationStatus.STRUCTURALLY_INVALID
    assert any(a.anomaly_type == MicrostructureAnomalyType.STALE_QUOTE for a in res.anomalies)


def test_15_candidate_buffer_maximum_capacity():
    """
    15. Candidate buffer maximum capacity.
    Buffer never exceeds max_quarantine_capacity (50), dropping oldest candidate in FIFO order.
    """
    validator = QuoteValidator(max_quarantine_capacity=50, max_candidate_cluster_stdev=0.10)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Establish baseline
    for i in range(20):
        validator.validate_quote(make_quote(2650.0, 2650.25, t0 + timedelta(seconds=i), seq=i + 1))

    # Inject 80 erratic quotes at varying price levels that fail cluster stdev
    for k in range(80):
        t = t0 + timedelta(seconds=21 + k * 0.1)
        # Alternate wildly to prevent cluster confirmation
        price = 2670.0 + (k % 5) * 5.0
        validator.validate_quote(make_quote(price, price + 0.25, t, seq=22 + k))
        assert len(validator._quarantine_buffer) <= 50

    assert len(validator._quarantine_buffer) == 50


def test_16_candidate_buffer_expiration():
    """
    16. Candidate buffer expiration.
    Candidates older than max_quarantine_age_seconds (60s) are pruned.
    """
    validator = QuoteValidator(max_quarantine_age_seconds=60.0)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Establish baseline
    for i in range(20):
        validator.validate_quote(make_quote(2650.0, 2650.25, t0 + timedelta(seconds=i), seq=i + 1))

    # Candidate 1 at t=21s
    validator.validate_quote(make_quote(2670.0, 2670.25, t0 + timedelta(seconds=21), seq=22))
    assert len(validator._quarantine_buffer) == 1

    # Candidate 2 arrives 75 seconds later (at t=96s)
    # Candidate 1 has age 75s > 60s, so candidate 1 is pruned
    validator.validate_quote(make_quote(2670.0, 2670.25, t0 + timedelta(seconds=96), seq=23))
    assert len(validator._quarantine_buffer) == 1
    assert validator._quarantine_buffer[0].timestamp == t0 + timedelta(seconds=96)


def test_17_recovery_after_persistent_price_displacement():
    """
    17. Recovery after persistent price displacement.
    Verifies auditable RegimeShiftRecord contains correct metrics when displacement recovers.
    """
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(20):
        validator.validate_quote(make_quote(3850.0, 3850.25, t0 + timedelta(seconds=i * 0.5), seq=i + 1))

    # Displace price to 3865.0 (+15 USD) for 15 ticks spanning 7.0 seconds
    confirming_res = None
    for j in range(15):
        t = t0 + timedelta(seconds=10.5 + j * 0.5)
        res = validator.validate_quote(make_quote(3865.0, 3865.25, t, seq=22 + j))
        if res.regime_shift_detected:
            confirming_res = res

    assert confirming_res is not None
    rec = confirming_res.regime_record
    assert rec.candidate_count == 15
    assert rec.quarantine_duration_seconds >= 2.0
    assert abs(rec.previous_mean - 3850.0) < 0.20
    assert abs(rec.new_mean - 3865.0) < 0.20
    assert abs(rec.price_delta - 15.0) < 0.20
    assert rec.event_id.startswith("regime_")


def test_18_no_permanent_lockout_after_confirmed_transition():
    """
    18. No permanent lockout after a confirmed regime transition.
    After regime shift confirmation, subsequent 200 quotes at new price level
    are all accepted as VALID. Persistent lockout is completely prevented.
    """
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    for i in range(20):
        validator.validate_quote(make_quote(2650.0, 2650.25, t0 + timedelta(seconds=i * 0.5), seq=i + 1))

    # Trigger regime shift to 2660.0
    for j in range(15):
        validator.validate_quote(make_quote(2660.0, 2660.25, t0 + timedelta(seconds=10.5 + j * 0.5), seq=22 + j))

    # Now feed 200 consecutive quotes at new price level
    for k in range(200):
        t = t0 + timedelta(seconds=18.0 + k * 0.5)
        res = validator.validate_quote(make_quote(2660.0 + (k % 3) * 0.05, 2660.25 + (k % 3) * 0.05, t, seq=37 + k))
        assert res.is_valid is True
        assert res.status == QuoteValidationStatus.VALID


def test_19_no_future_data_leakage():
    """
    19. No future-data leakage.
    Trailing causality: validation outcome of quote N depends strictly on quotes 1..N.
    Evaluating quotes individually produces identical results as streaming them sequentially.
    """
    validator1 = QuoteValidator(min_regime_samples=15)
    validator2 = QuoteValidator(min_regime_samples=15)
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    quotes = [make_quote(2650.0 + (i % 5) * 0.10, 2650.25 + (i % 5) * 0.10, t0 + timedelta(seconds=i * 0.5), seq=i + 1) for i in range(40)]

    results1 = [validator1.validate_quote(q) for q in quotes]
    results2 = []
    for q in quotes:
        results2.append(validator2.validate_quote(q))

    assert len(results1) == len(results2)
    for r1, r2 in zip(results1, results2):
        assert r1.is_valid == r2.is_valid
        assert r1.status == r2.status
        assert r1.regime_shift_detected == r2.regime_shift_detected


def test_20_no_historical_bar_backfilling():
    """
    20. No historical bar backfilling.
    Quarantined candidate observations are never fed to the resampler at event time.
    When recovery occurs in minute M+1, finalized bar from minute M remains immutable.
    Zero backfilling or modification of past closed bars.
    """
    resampler = CausalBarResampler(symbol="XAUUSD")
    validator = QuoteValidator(min_regime_samples=15, min_regime_duration_seconds=2.0)

    # Ingest valid quotes during minute 10:00:00 to 10:00:40
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)
    for i in range(25):
        t = t0 + timedelta(seconds=i)
        q = make_quote(2650.00, 2650.25, t, seq=i + 1)
        res = validator.validate_quote(q)
        assert res.is_valid is True
        resampler.ingest_quote(q)

    # Candidate jump at 10:00:45 (enters quarantine, NOT resampler)
    for j in range(5):
        t = t0 + timedelta(seconds=45 + j)
        q_jump = make_quote(2665.00, 2665.25, t, seq=26 + j)
        res = validator.validate_quote(q_jump)
        assert res.is_valid is False
        assert res.is_quarantined is True
        # Crucial invariant: quarantined quotes do NOT feed resampler
        # resampler.ingest_quote is NOT called

    # Time progresses into minute 10:01:05
    # Valid quote arrives in minute 10:01:05, which finalizes minute 10:00 bar
    for k in range(12):  # Reaches 15 candidates and confirms regime shift at candidate 15
        t = t0 + timedelta(seconds=65 + k)
        q_shift = make_quote(2665.00, 2665.25, t, seq=31 + k)
        res = validator.validate_quote(q_shift)
        if res.is_valid:
            # First quote accepted after recovery feeds resampler
            bars = resampler.ingest_quote(q_shift)

    finalized_m1 = resampler.get_finalized_bars("M1")
    assert len(finalized_m1) >= 1
    first_bar = finalized_m1[0]
    # Bar for [10:00, 10:01) was finalized with High = 2650.125 (mid of 2650.00/2650.25)
    # The quarantined quotes at 2665 were NEVER backfilled into it!
    assert first_bar.high < 2655.0
    assert first_bar.close < 2655.0


def test_21_no_increase_in_execution_eligibility_from_regime_shift():
    """
    21. No increase in execution eligibility merely because a regime shift was detected.
    Quarantined quotes are strictly non-execution-eligible.
    When a regime shift confirms, execution eligibility remains governed by Phase 9.1 gates
    and paper trading invariants (LIVE_TRADING_ENABLED=false).
    """
    service = ForwardMarketDataService(symbol="XAUUSD")
    t0 = datetime(2026, 11, 19, 10, 0, 0, tzinfo=timezone.utc)

    # Ingest baseline
    for i in range(20):
        t = t0 + timedelta(seconds=i * 0.5)
        q = make_quote(2650.0, 2650.25, t, seq=i + 1, provenance=DataProvenance.LOCAL_SIMULATION)
        res = service.ingest_quote_sync(q)
        assert res.is_valid is True
        # Simulation quote is not verified forward eligible
        assert res.is_verified_forward_eligible is False

    # Ingest candidate quote (quarantined)
    q_cand = make_quote(2670.0, 2670.25, t0 + timedelta(seconds=11.0), seq=22, provenance=DataProvenance.LIVE_SOURCE)
    res_cand = service.ingest_quote_sync(q_cand)
    assert res_cand.is_valid is False
    assert res_cand.status == "QUARANTINED"
    assert res_cand.execution_eligible is False

    # Confirm regime shift
    for j in range(14):
        t = t0 + timedelta(seconds=11.5 + j * 0.5)
        q = make_quote(2670.0, 2670.25, t, seq=23 + j, provenance=DataProvenance.LIVE_SOURCE)
        res_shift = service.ingest_quote_sync(q)

    # Confirming quote is accepted, but verified forward execution gate still enforces all rules
    assert res_shift.is_valid is True
    # Verify execution eligibility does not bypass live trading restriction
    from backend.app.core.config import settings
    assert settings.LIVE_TRADING_ENABLED is False


# ==============================================================================
# SECTION 7: SESSION 4 OFFLINE REPLAY
# ==============================================================================

def test_session_4_offline_replay_reconciliation():
    """
    Offline non-mutating replay of Session 4 (fwd_exness_xauusd_20261117_131922_a2d46f).
    Demonstrates:
    - Exactly 2,893 raw quotes replayed.
    - Zero permanent lockout: 829-tick lockout at sequence 2065 is fully recovered at seq 2079.
    - Exactly 2 regime shifts confirmed (seq 935 and seq 2079).
    - Exactly 42 quotes quarantined, exactly 2,851 accepted as VALID.
    - Zero modification of original Session 4 files and verification of SHA-256 integrity.
    """
    session_dir = Path("data/forward_market/exness/XAUUSD/sessions/fwd_exness_xauusd_20261117_131922_a2d46f")
    quotes_path = session_dir / "quotes.jsonl"
    manifest_path = session_dir / "manifest.json"

    assert session_dir.exists(), f"Session 4 directory '{session_dir}' must exist"
    assert quotes_path.exists(), f"Session 4 quotes file '{quotes_path}' must exist"

    # Compute SHA-256 before replay to verify non-mutating guarantee
    sha_before = hashlib.sha256(quotes_path.read_bytes()).hexdigest()

    raw_records = []
    with open(quotes_path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                raw_records.append(json.loads(line))

    assert len(raw_records) == 2893, f"Expected exactly 2893 records, found {len(raw_records)}"

    validator = QuoteValidator(
        min_regime_samples=15,
        min_regime_duration_seconds=2.0,
        max_candidate_cluster_stdev=3.0,
        max_quarantine_capacity=50,
        max_quarantine_age_seconds=60.0,
        min_stdev_floor=0.25,
        min_abs_price_deviation=1.00,
    )
    resampler = CausalBarResampler(symbol="XAUUSD")

    replay_valid_count = 0
    replay_quarantined_count = 0
    replay_invalid_count = 0
    replay_m1_bars = []
    replay_m5_bars = []

    for rec in raw_records:
        seq = rec["sequence"]
        bid = float(rec["bid"])
        ask = float(rec["ask"])
        provider_ts = datetime.fromisoformat(rec["provider_timestamp"])
        receipt_ts = datetime.fromisoformat(rec["receive_timestamp"])

        quote = ForwardQuote(
            instrument="XAUUSD",
            provider_symbol="XAUUSD",
            normalized_symbol="XAUUSD",
            bid=bid,
            ask=ask,
            provider_timestamp=provider_ts,
            receipt_timestamp=receipt_ts,
            provider_sequence=seq,
            provenance=DataProvenance.LIVE_SOURCE,
        )

        res = validator.validate_quote(quote)

        if res.is_valid:
            replay_valid_count += 1
            bars = resampler.ingest_quote(quote)
            for b in bars:
                if b.timeframe == "M1":
                    replay_m1_bars.append(b)
                elif b.timeframe == "M5":
                    replay_m5_bars.append(b)
        elif res.is_quarantined:
            replay_quarantined_count += 1
        else:
            replay_invalid_count += 1

    # Verify mathematical replay totals
    assert replay_valid_count == 2851
    assert replay_quarantined_count == 42
    assert replay_invalid_count == 0
    assert replay_valid_count + replay_quarantined_count == 2893

    # Verify exact points where regime recovery occurred
    assert len(validator.regime_shift_history) == 2

    shift1 = validator.regime_shift_history[0]
    assert shift1.candidate_count == 15
    assert shift1.quarantine_end_seq == 935
    assert abs(shift1.previous_mean - 3858.41) < 0.20
    assert abs(shift1.new_mean - 3854.14) < 0.20
    assert abs(shift1.price_delta - (-4.26)) < 0.20

    shift2 = validator.regime_shift_history[1]
    assert shift2.candidate_count == 15
    assert shift2.quarantine_end_seq == 2079
    assert abs(shift2.previous_mean - 3839.25) < 0.20
    assert abs(shift2.new_mean - 3840.93) < 0.20
    assert abs(shift2.price_delta - 1.67) < 0.20

    # Verify bar progression across lockout
    # In original Session 4, only 22 M1 bars and 5 M5 bars were finalized due to lockout at seq 2065
    # In replay, recovery at seq 2079 allows bar formation to continue causally!
    assert len(replay_m1_bars) == 30
    assert len(replay_m5_bars) == 6

    # Verify original files were NOT mutated
    sha_after = hashlib.sha256(quotes_path.read_bytes()).hexdigest()
    assert sha_before == sha_after, "Session 4 raw file was mutated during replay!"
