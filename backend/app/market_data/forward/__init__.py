"""
Phase 9: Forward Market Data Ingestion Package.
"""

from backend.app.market_data.forward.models import (
    DataProvenance,
    FeedHealthState,
    MicrostructureAnomalyType,
    QuoteValidationStatus,
    RegimeShiftRecord,
    RegimeConfidence,
    QuarantineResolutionType,
    QuarantineResolutionRecord,
    ForwardQuote,
    ForwardBar,
    FeedHealthSnapshot,
    AnomalyRecord,
)
from backend.app.market_data.forward.base_connector import (
    BaseMarketDataConnector,
    MT5BridgeConnector,
    SyntheticForwardConnector,
    ReadOnlySecurityError,
)
from backend.app.market_data.forward.exness_auth import (
    ExnessSigner,
    ExnessAuthenticationError,
)
from backend.app.market_data.forward.exness_rest_client import (
    ExnessReadOnlyRestClient,
)
from backend.app.market_data.forward.exness_connector import (
    ExnessWebSocketConnector,
)
from backend.app.market_data.forward.validator import QuoteValidator, ValidationResult
from backend.app.market_data.forward.deduplicator import ObservationDeduplicator, DeduplicationResult
from backend.app.market_data.forward.resampler import CausalBarResampler
from backend.app.market_data.forward.features import IncrementalMicrostructurePipeline, FeatureObservation
from backend.app.market_data.forward.feed_monitor import FeedHealthMonitor
from backend.app.market_data.forward.service import ForwardMarketDataService, IngestionResult
from backend.app.market_data.forward.quality_analyzer import (
    DataQualityAnalyzer,
    SessionQualityReport,
    FeedReliabilityMetrics,
    TickArrivalMetrics,
    TimestampQualityMetrics,
    QuoteQualityMetrics,
)
from backend.app.market_data.forward.collector import (
    ForwardDataCollector,
    compute_file_sha256,
)

__all__ = [
    "DataProvenance",
    "FeedHealthState",
    "MicrostructureAnomalyType",
    "QuoteValidationStatus",
    "RegimeShiftRecord",
    "RegimeConfidence",
    "QuarantineResolutionType",
    "QuarantineResolutionRecord",
    "ForwardQuote",
    "ForwardBar",
    "FeedHealthSnapshot",
    "AnomalyRecord",
    "BaseMarketDataConnector",
    "MT5BridgeConnector",
    "SyntheticForwardConnector",
    "ExnessSigner",
    "ExnessAuthenticationError",
    "ExnessReadOnlyRestClient",
    "ExnessWebSocketConnector",
    "ReadOnlySecurityError",
    "QuoteValidator",
    "ValidationResult",
    "ObservationDeduplicator",
    "DeduplicationResult",
    "CausalBarResampler",
    "IncrementalMicrostructurePipeline",
    "FeatureObservation",
    "FeedHealthMonitor",
    "ForwardMarketDataService",
    "IngestionResult",
    "DataQualityAnalyzer",
    "SessionQualityReport",
    "FeedReliabilityMetrics",
    "TickArrivalMetrics",
    "TimestampQualityMetrics",
    "QuoteQualityMetrics",
    "ForwardDataCollector",
    "compute_file_sha256",
]
