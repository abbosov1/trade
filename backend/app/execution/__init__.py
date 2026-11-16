"""
Phase 8: Execution Engine Package.
Realistic local paper execution, conservative Bid/Ask fill simulation,
configurable latency and slippage modeling, and authoritative multi-way reconciliation.
"""

from backend.app.execution.policy import PaperExecutionPolicy
from backend.app.execution.latency_model import LatencyModel
from backend.app.execution.slippage_model import SlippageModel
from backend.app.execution.fill_model import FillModel, FillCalculationResult
from backend.app.execution.paper_broker import LocalPaperBroker
from backend.app.execution.reconciliation import (
    AuthoritativeReconciliationEngine,
    ReconciliationReport,
    DiscrepancyItem,
)
from backend.app.execution.service import PaperExecutionService

__all__ = [
    "PaperExecutionPolicy",
    "LatencyModel",
    "SlippageModel",
    "FillModel",
    "FillCalculationResult",
    "LocalPaperBroker",
    "AuthoritativeReconciliationEngine",
    "ReconciliationReport",
    "DiscrepancyItem",
    "PaperExecutionService",
]
