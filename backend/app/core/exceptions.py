from typing import Any, Dict, Optional


class InstitutionalQuantException(Exception):
    """Base exception for all domain-specific quant platform errors."""
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class AuthenticationError(InstitutionalQuantException):
    """Raised when authentication fails or token is invalid."""
    pass


class PermissionDeniedError(InstitutionalQuantException):
    """Raised when a user attempts an action outside their role permissions."""
    pass


class RiskViolationError(InstitutionalQuantException):
    """Raised when an order or action violates quantitative risk limits."""
    pass


class DataIntegrityError(InstitutionalQuantException):
    """Raised when market data contains anomalies, lookahead leakage, or corrupt observations."""
    pass


class ModelNotApprovedError(InstitutionalQuantException):
    """Raised when an unapproved candidate model is requested for production inference."""
    pass
