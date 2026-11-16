"""
Phase 5 Intelligent Signal & Risk Management Engine - Risk Package.
Provides volatility-adjusted position sizing, margin requirement budgeting,
immutable financial ledger, valuation snapshot proof bundles, multi-dimensional
portfolio risk gates, persistent recovery state machines, and simulated derisking.
"""

from backend.app.quant.risk.position_sizer import (
    CurrencyConversionRate,
    PositionSizer,
    PositionSizerConfig,
    PositionSizerRejectionReason,
    PositionSizingOutput,
    VolumeLatticeConvention,
)
from backend.app.quant.risk.ledger_service import (
    AccountLedgerService,
    LedgerIntegrityError,
    LedgerReversalError,
    compute_genesis_hash,
    compute_event_hash,
    serialize_canonical_ledger_payload,
)
from backend.app.quant.risk.valuation_service import (
    ValuationSnapshotService,
    ValuationFeedError,
    validate_quote,
    validate_fx_rate,
    compute_bundle_id,
)
from backend.app.quant.risk.risk_policy import (
    RiskPolicyConfig,
    RiskPolicyConfigError,
    ParameterGovernanceClass,
)
from backend.app.quant.risk.recovery_manager import (
    PlatformRecoveryManager,
    RiskStateEnum,
    TriggerFaultDomain,
    RecoveryAuthorizationError,
)
from backend.app.quant.risk.risk_engine import (
    MultiDimensionalRiskEngine,
    RiskGateEvaluationResult,
    RiskRejectionCode,
)
from backend.app.quant.risk.order_lifecycle import (
    OrderLifecycleService,
    OrderExecutionError,
)
from backend.app.quant.risk.derisking_engine import (
    SimulatedDeriskingEngine,
    DeriskOrderPlan,
    calculate_derisk_order_volume,
    plan_chunked_derisking_volumes,
    handle_ambiguous_derisking_acknowledgement,
    DeriskingError,
)

__all__ = [
    "CurrencyConversionRate",
    "PositionSizerConfig",
    "PositionSizerRejectionReason",
    "PositionSizingOutput",
    "PositionSizer",
    "VolumeLatticeConvention",
    "AccountLedgerService",
    "LedgerIntegrityError",
    "LedgerReversalError",
    "compute_genesis_hash",
    "compute_event_hash",
    "serialize_canonical_ledger_payload",
    "ValuationSnapshotService",
    "ValuationFeedError",
    "validate_quote",
    "validate_fx_rate",
    "compute_bundle_id",
    "RiskPolicyConfig",
    "RiskPolicyConfigError",
    "ParameterGovernanceClass",
    "PlatformRecoveryManager",
    "RiskStateEnum",
    "TriggerFaultDomain",
    "RecoveryAuthorizationError",
    "MultiDimensionalRiskEngine",
    "RiskGateEvaluationResult",
    "RiskRejectionCode",
    "OrderLifecycleService",
    "OrderExecutionError",
    "SimulatedDeriskingEngine",
    "DeriskOrderPlan",
    "calculate_derisk_order_volume",
    "plan_chunked_derisking_volumes",
    "handle_ambiguous_derisking_acknowledgement",
    "DeriskingError",
]
