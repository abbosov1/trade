"""
Phase 9: Forward Market Data Ingestion Package.
"""

from backend.app.market_data.forward.models import (
    DataProvenance,
    FeedHealthState,
    MicrostructureAnomalyType,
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

__all__ = [
    "DataProvenance",
    "FeedHealthState",
    "MicrostructureAnomalyType",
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
]
