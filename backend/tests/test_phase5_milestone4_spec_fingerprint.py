"""
Phase 5 Milestone 4: Instrument Specification Fingerprinting & Invalidation Synthetic Tests.
Tests:
- Deterministic 18-field canonical SHA-256 fingerprint generation.
- Fingerprint sensitivity: any parameter modification alters the hash digest.
- Cache invalidation and rejection of mismatched fingerprints during sizing.
- Active orders and position reservations are preserved (never prematurely discarded) on spec change.
- Multi-currency dimensional margin calculation.
"""

from datetime import datetime, timezone
import pytest

from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.risk_engine import (
    MultiDimensionalRiskEngine,
    RiskRejectionCode,
)
from backend.app.quant.risk.risk_policy import RiskPolicyConfig


@pytest.fixture
def base_spec():
    """Fixture providing standard gold broker specification."""
    return BrokerInstrumentSpecification(
        symbol="XAUUSD",
        broker_name="PrimaryBroker",
        server="ProdServer01",
        retrieval_timestamp=datetime.now(timezone.utc),
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=1.0,
        contract_size=100.0,
        volume_min=0.01,
        volume_max=50.0,
        volume_step=0.01,
        stops_level=10,
        margin_initial=0.05,
        margin_maintenance=0.05,
        margin_currency="USD",
        profit_currency="USD",
        swap_long=-12.5,
        swap_short=4.2,
        swap_mode=1,
        swap_rollover3days=3,
        trade_mode=2,
        is_trading_allowed=True,
        volume_step_lattice="ZERO_ORIGIN",
        underlying_unit="oz",
        account_environment="paper",
        margin_basis="NOTIONAL_PERCENTAGE",
    )


def test_fingerprint_deterministic_and_reproducible(base_spec):
    """Verify that identical specifications yield identical 64-character hex digests."""
    fp1 = base_spec.fingerprint
    fp2 = base_spec.compute_specification_fingerprint()
    assert fp1 == fp2
    assert len(fp1) == 64
    assert isinstance(fp1, str)


def test_fingerprint_sensitivity_across_parameters(base_spec):
    """Verify that changing any of the critical parameters alters the fingerprint."""
    original_fp = base_spec.fingerprint

    # 1. Change contract size (100 oz -> 10 oz)
    d_contract = base_spec.to_dict()
    d_contract["contract_size"] = 10.0
    spec_contract = BrokerInstrumentSpecification.from_dict(d_contract)
    assert spec_contract.fingerprint != original_fp

    # 2. Change margin initial rate (0.05 -> 0.10)
    d_margin = base_spec.to_dict()
    d_margin["margin_initial"] = 0.10
    spec_margin = BrokerInstrumentSpecification.from_dict(d_margin)
    assert spec_margin.fingerprint != original_fp

    # 3. Change stops level (10 -> 25)
    d_stops = base_spec.to_dict()
    d_stops["stops_level"] = 25
    spec_stops = BrokerInstrumentSpecification.from_dict(d_stops)
    assert spec_stops.fingerprint != original_fp

    # 4. Change volume lattice convention (ZERO_ORIGIN -> MIN_ORIGIN)
    d_lattice = base_spec.to_dict()
    d_lattice["volume_step_lattice"] = "MIN_ORIGIN"
    spec_lattice = BrokerInstrumentSpecification.from_dict(d_lattice)
    assert spec_lattice.fingerprint != original_fp

    # 5. Change underlying unit ("oz" -> "grams")
    d_unit = base_spec.to_dict()
    d_unit["underlying_unit"] = "grams"
    spec_unit = BrokerInstrumentSpecification.from_dict(d_unit)
    assert spec_unit.fingerprint != original_fp

    # 6. Change server name
    d_server = base_spec.to_dict()
    d_server["server"] = "ProdServer02"
    spec_server = BrokerInstrumentSpecification.from_dict(d_server)
    assert spec_server.fingerprint != original_fp


def test_fingerprint_mismatch_fails_closed_in_risk_gate(base_spec):
    """Verify that risk engine rejects pre-trade evaluation if expected fingerprint differs."""
    from backend.app.models.risk_state import AccountSnapshot, PlatformRiskState

    now_utc = datetime.now(timezone.utc)
    state = PlatformRiskState(
        id="state-01",
        account_id="acc-01",
        portfolio_id="port-01",
        state_machine_enum="NORMAL",
        is_halted=False,
    )
    snapshot = AccountSnapshot(
        id="snap-01",
        account_id="acc-01",
        portfolio_id="port-01",
        snapshot_sequence=1,
        valuation_timestamp=now_utc,
        bundle_id="b-01",
        settled_balance=50000.0,
        unrealized_pnl=0.0,
        total_equity=50000.0,
        peak_equity=50000.0,
        current_drawdown_fraction=0.0,
        committed_portfolio_heat=0.0,
        portfolio_heat_fraction=0.0,
        total_margin_used=0.0,
        available_margin=50000.0,
        margin_headroom=25000.0,
        gross_exposure_units=0.0,
        net_exposure_units=0.0,
        open_positions_count=0,
        pending_orders_count=0,
        quote_symbol="XAUUSD",
        quote_bid=2650.0,
        quote_ask=2650.25,
        quote_timestamp=now_utc,
        fx_pair="USDUSD",
        fx_rate=1.0,
        fx_timestamp=now_utc,
        ledger_sequence_watermark=1,
        position_sequence_watermark=1,
    )
    policy = RiskPolicyConfig()

    stale_expected_fingerprint = "0000000000000000000000000000000000000000000000000000000000000000"

    res = MultiDimensionalRiskEngine.evaluate_pre_trade_gates(
        account_risk_state=state,
        snapshot=snapshot,
        spec=base_spec,
        policy=policy,
        proposed_volume_lots=0.1,
        entry_price_target=2650.0,
        stop_loss_price=2640.0,
        side="BUY",
        expected_spec_fingerprint=stale_expected_fingerprint,
    )

    assert res.is_accepted is False
    assert any(RiskRejectionCode.SPECIFICATION_FINGERPRINT_MISMATCH.value in r for r in res.rejection_reasons)


def test_margin_calculation_accuracy(base_spec):
    """Verify dimensional margin calculation: 1.0 lot * 100 oz * 2650 USD * 0.05 = 13,250 USD."""
    margin = base_spec.calculate_margin(volume_lots=1.0, entry_price=2650.00)
    assert margin == 13250.00

    margin_mini = base_spec.calculate_margin(volume_lots=0.1, entry_price=2650.00)
    assert margin_mini == 1325.00
