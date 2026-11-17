"""
Phase 9.4: Strictly Read-Only Exness REST Client with Path Allowlisting.
Guarantees zero mutating methods or broker execution capability.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx

from backend.app.market_data.forward.base_connector import ReadOnlySecurityError
from backend.app.market_data.forward.exness_auth import ExnessSigner

logger = logging.getLogger(__name__)

# Strict allowlist of permitted read-only endpoint patterns
PERMITTED_PATH_PATTERNS = [
    re.compile(r"^/v1/trading/access-point(\?.*)?$"),
    re.compile(r"^/v1/configuration/accounts/[^/]+/account$"),
    re.compile(r"^/v1/configuration/accounts/[^/]+/instruments$"),
    re.compile(r"^/v1/configuration/accounts/[^/]+/limits$"),
    re.compile(r"^/v1/configuration/accounts/[^/]+/instruments/[^/]+/conditions$"),
    re.compile(r"^/v1/market-data/accounts/[^/]+/candles(\?.*)?$"),
]


class ExnessReadOnlyRestClient:
    """
    Dedicated read-only HTTP client for Exness Trader API.
    Strictly forbids any POST, PUT, PATCH, DELETE operations.
    Enforces a cryptographic request-signing allowlist over read-only endpoints.
    """

    def __init__(
        self,
        api_key: str,
        private_key: str,
        account_id: str,
        discovery_base_url: str = "https://api.exness-api.com",
        timeout_seconds: float = 10.0,
    ):
        self.account_id = str(account_id).strip().lstrip("#")
        self.discovery_base_url = discovery_base_url.rstrip("/")
        self.timeout = timeout_seconds
        self.signer = ExnessSigner(api_key=api_key, private_key=private_key)
        self._cached_access_point: Optional[str] = None

    # STRICT READ-ONLY SECURITY GUARDS: Broker execution is impossible
    def post(self, *args: Any, **kwargs: Any) -> None:
        raise ReadOnlySecurityError("HTTP POST is strictly prohibited on ExnessReadOnlyRestClient.")

    def put(self, *args: Any, **kwargs: Any) -> None:
        raise ReadOnlySecurityError("HTTP PUT is strictly prohibited on ExnessReadOnlyRestClient.")

    def patch(self, *args: Any, **kwargs: Any) -> None:
        raise ReadOnlySecurityError("HTTP PATCH is strictly prohibited on ExnessReadOnlyRestClient.")

    def delete(self, *args: Any, **kwargs: Any) -> None:
        raise ReadOnlySecurityError("HTTP DELETE is strictly prohibited on ExnessReadOnlyRestClient.")

    def _validate_path_security(self, path: str) -> None:
        """Validate that requested path strictly matches an explicitly permitted read-only endpoint."""
        # Normalize and strip host if present
        clean_path = path.strip()
        if "://" in clean_path:
            clean_path = "/" + clean_path.split("://", 1)[1].split("/", 1)[1] if "/" in clean_path.split("://", 1)[1] else "/"

        # Check explicitly forbidden execution words
        forbidden_segments = ["/orders", "/positions", "/transfers", "/account-settings", "/open", "/close", "/modify", "/cancel"]
        if any(f in clean_path.lower() for f in forbidden_segments):
            raise ReadOnlySecurityError(
                f"CRITICAL SECURITY VIOLATION: Execution or mutation path '{clean_path}' is strictly forbidden on read-only client."
            )

        if not any(pattern.match(clean_path) for pattern in PERMITTED_PATH_PATTERNS):
            raise ReadOnlySecurityError(
                f"Path '{clean_path}' is not in the explicit Exness read-only allowlist."
            )

    def execute_signed_get(self, base_url: str, path_with_query: str) -> Dict[str, Any]:
        """Execute a validated, signed HTTP GET request."""
        self._validate_path_security(path_with_query)

        headers = self.signer.sign_request(method="GET", path_with_query=path_with_query)
        url = f"{base_url.rstrip('/')}{path_with_query}"

        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.get(url, headers=headers)
                
                if res.status_code == 200:
                    return res.json()
                elif res.status_code == 429:
                    logger.warning("Exness API rate limit encountered (429)")
                    raise RuntimeError("Exness API rate limit encountered (HTTP 429).")
                elif res.status_code in (401, 403):
                    logger.error(f"Exness API authentication/permission rejected: HTTP {res.status_code}")
                    raise PermissionError(f"Exness API authorization failed: HTTP {res.status_code}")
                else:
                    logger.error(f"Exness API request failed: HTTP {res.status_code}")
                    raise RuntimeError(f"Exness API returned HTTP {res.status_code}: {res.text[:200]}")

        except httpx.RequestError as e:
            logger.error(f"Exness API network error: {type(e).__name__}")
            raise ConnectionError(f"Network error connecting to Exness API at {base_url}: {e}") from e

    def discover_access_point(self, force_refresh: bool = False) -> str:
        """
        Dynamically discover and cache the account's assigned Access Point.
        Uses GET /v1/trading/access-point?account_id={account_id} on the configured Gateway.
        """
        if self._cached_access_point and not force_refresh:
            return self._cached_access_point

        path = f"/v1/trading/access-point?account_id={self.account_id}"
        data = self.execute_signed_get(self.discovery_base_url, path)

        access_point = data.get("access_point")
        if not access_point or not isinstance(access_point, str):
            raise ValueError(f"Exness discovery did not return a valid 'access_point': {data}")

        parsed = urlparse(access_point)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError(f"Discovered Access Point is not a valid HTTPS URL: '{access_point}'")

        self._cached_access_point = access_point.rstrip("/")
        logger.info(f"Exness Access Point successfully discovered and cached: {self._cached_access_point}")
        return self._cached_access_point

    def get_account_details(self) -> Dict[str, Any]:
        """Fetch account configuration and demo status."""
        ap = self.discover_access_point()
        path = f"/v1/configuration/accounts/{self.account_id}/account"
        return self.execute_signed_get(ap, path)

    def get_instruments(self) -> List[Dict[str, Any]]:
        """Fetch the full list of tradeable instruments."""
        ap = self.discover_access_point()
        path = f"/v1/configuration/accounts/{self.account_id}/instruments"
        res = self.execute_signed_get(ap, path)
        return res if isinstance(res, list) else res.get("instruments", [])

    def get_limits(self) -> Dict[str, Any]:
        """Fetch active account REST and WebSocket rate and quantity limits."""
        ap = self.discover_access_point()
        path = f"/v1/configuration/accounts/{self.account_id}/limits"
        return self.execute_signed_get(ap, path)

    def get_instrument_conditions(self, symbol: str = "XAUUSD") -> Dict[str, Any]:
        """Fetch detailed contract conditions, lot size, precision, and trading sessions."""
        ap = self.discover_access_point()
        path = f"/v1/configuration/accounts/{self.account_id}/instruments/{symbol.upper()}/conditions"
        return self.execute_signed_get(ap, path)

    def get_candles(
        self,
        symbol: str = "XAUUSD",
        timeframe: str = "M1",
        from_time: Optional[datetime] = None,
        to_time: Optional[datetime] = None,
        price_type: str = "both",
    ) -> List[Dict[str, Any]]:
        """
        Fetch historical candles within documented account limits.
        Timestamps must be formatted in ISO-8601 UTC.
        """
        ap = self.discover_access_point()
        params = [f"instrument={symbol.upper()}", f"timeframe={timeframe.upper()}", f"price_type={price_type}"]
        
        if from_time:
            f_ts = from_time if from_time.tzinfo else from_time.replace(tzinfo=timezone.utc)
            params.append(f"from={f_ts.strftime('%Y-%m-%dT%H:%M:%SZ')}")
        if to_time:
            t_ts = to_time if to_time.tzinfo else to_time.replace(tzinfo=timezone.utc)
            params.append(f"to={t_ts.strftime('%Y-%m-%dT%H:%M:%SZ')}")

        path = f"/v1/market-data/accounts/{self.account_id}/candles?{'&'.join(params)}"
        res = self.execute_signed_get(ap, path)
        return res if isinstance(res, list) else res.get("candles", [])

    def __repr__(self) -> str:
        masked_id = self.account_id[:4] + "***" if len(self.account_id) > 4 else "***"
        return f"<ExnessReadOnlyRestClient account_id='{masked_id}' access_point='{self._cached_access_point}'>"
