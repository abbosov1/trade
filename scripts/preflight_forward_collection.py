#!/usr/bin/env python3
"""
Phase 16.2.4.1: Standalone Read-Only Preflight Verification CLI for Forward Collection.

Enforces fail-closed pre-session readiness gates using strictly read-only Exness
endpoints and ephemeral in-memory WebSocket observation (<= 30s):
  1. SAFETY_AND_HOST_ENVIRONMENT (LIVE_TRADING_ENABLED=false, TRADING_MODE=paper, creds, lock/dir clear)
  2. READ_ONLY_AUTH_AND_ACCOUNT (Ed25519 signed GET /account)
  3. DYNAMIC_ACCESS_POINT_DISCOVERY (fresh Access Point URL)
  4. INSTRUMENT_CONDITIONS_AND_TRADE_MODE (XAUUSD conditions with explicit trade_mode=enabled)
  5. WEBSOCKET_SUBSCRIPTION (bounded <= 30s ephemeral subscription confirmation)
  6. QUOTE_STREAM_AND_TIMESTAMPS (multiple valid ticks, monotonic advancing provider timestamps)
  7. SPREAD_VALIDATION (positive uncrossed bid/ask spreads within bounds)

Strictly read-only: NEVER creates session directories, writes quote files, generates manifests,
starts collection, or retries into another window.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import errno
try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

# Ensure project root is importable when invoked as a script
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from backend.app.core.config import settings
from backend.app.market_data.forward.base_connector import BaseMarketDataConnector
from backend.app.market_data.forward.exness_auth import ExnessAuthenticationError, ExnessSigner
from backend.app.market_data.forward.exness_connector import ExnessWebSocketConnector
from backend.app.market_data.forward.exness_rest_client import ExnessReadOnlyRestClient
from backend.app.market_data.forward.models import ForwardQuote
from backend.app.market_data.forward.validator import QuoteValidator


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _mask_secret(value: str, visible_prefix: int = 4) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        return "<unset>"
    if len(cleaned) <= visible_prefix:
        return "***"
    return f"{cleaned[:visible_prefix]}***"


@dataclass
class PreflightGateResult:
    """Explicit outcome record for a single fail-closed preflight gate."""

    name: str
    passed: bool
    detail: str
    checked_at_utc: str
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PreflightReport:
    """Complete sanitized preflight verification report."""

    symbol: str
    account_environment: str
    started_at_utc: str
    completed_at_utc: str
    observation_seconds: float
    min_quotes: int
    max_spread_usd: float
    gates: List[PreflightGateResult]
    overall_passed: bool
    failed_gate: Optional[str] = None
    observed_quotes_summary: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "account_environment": self.account_environment,
            "started_at_utc": self.started_at_utc,
            "completed_at_utc": self.completed_at_utc,
            "observation_seconds": self.observation_seconds,
            "min_quotes": self.min_quotes,
            "max_spread_usd": self.max_spread_usd,
            "overall_passed": self.overall_passed,
            "failed_gate": self.failed_gate,
            "observed_quotes_summary": self.observed_quotes_summary,
            "gates": [g.to_dict() for g in self.gates],
        }

    def to_text(self) -> str:
        status = "PASS" if self.overall_passed else f"FAIL ({self.failed_gate})"
        lines = [
            "======================================================================",
            f"FORWARD COLLECTION PREFLIGHT [{self.symbol} / {self.account_environment}] -> {status}",
            "======================================================================",
            f"Started (UTC):     {self.started_at_utc}",
            f"Completed (UTC):   {self.completed_at_utc}",
            f"Observation Cap:   {self.observation_seconds:.1f}s (min_quotes={self.min_quotes}, max_spread=${self.max_spread_usd:.3f})",
            "",
        ]
        for gate in self.gates:
            tag = "PASS" if gate.passed else "FAIL"
            lines.append(f"[{tag}] {gate.name} @ {gate.checked_at_utc} :: {gate.detail}")
        if self.observed_quotes_summary:
            lines.append("")
            lines.append(f"Quotes Summary: {json.dumps(self.observed_quotes_summary)}")
        return "\n".join(lines)


class ForwardCollectionPreflight:
    """
    Stateless, strictly read-only preflight gate runner verifying broker connectivity,
    symbol tradability, and live quote health before authorizing collection launch.
    """

    GATE_NAMES = (
        "SAFETY_AND_HOST_ENVIRONMENT",
        "READ_ONLY_AUTH_AND_ACCOUNT",
        "DYNAMIC_ACCESS_POINT_DISCOVERY",
        "INSTRUMENT_CONDITIONS_AND_TRADE_MODE",
        "WEBSOCKET_SUBSCRIPTION",
        "QUOTE_STREAM_AND_TIMESTAMPS",
        "SPREAD_VALIDATION",
    )

    def __init__(
        self,
        *,
        symbol: str = "XAUUSD",
        storage_root: str = "data/forward_market/exness/XAUUSD",
        session_id: Optional[str] = None,
        account_environment: str = "demo",
        observation_seconds: float = 30.0,
        min_quotes: int = 3,
        min_spread_usd: float = 0.001,
        max_spread_usd: float = 2.50,
        max_staleness_seconds: float = 10.0,
        api_key: Optional[str] = None,
        private_key: Optional[str] = None,
        account_id: Optional[str] = None,
        discovery_base_url: Optional[str] = None,
        rest_client: Optional[Any] = None,
        connector: Optional[BaseMarketDataConnector] = None,
        validator: Optional[QuoteValidator] = None,
    ):
        obs = float(observation_seconds)
        if obs <= 0.0 or obs > 30.0:
            raise ValueError(f"observation_seconds must be within (0.0, 30.0], got {observation_seconds}")
        if int(min_quotes) < 2:
            raise ValueError(f"min_quotes must be >= 2 for monotonic timestamp verification, got {min_quotes}")

        self.symbol = symbol.upper()
        self.storage_root = Path(storage_root)
        self.session_id = session_id
        self.account_environment = account_environment.lower()
        self.observation_seconds = obs
        self.min_quotes = int(min_quotes)
        self.min_spread_usd = float(min_spread_usd)
        self.max_spread_usd = float(max_spread_usd)
        self.max_staleness_seconds = float(max_staleness_seconds)

        self._api_key = (api_key if api_key is not None else getattr(settings, "EXN_API_KEY", None) or "").strip()
        self._private_key = (private_key if private_key is not None else getattr(settings, "EXN_PRIVATE_KEY", None) or "").strip()
        self._account_id = str(account_id if account_id is not None else getattr(settings, "EXN_ACCOUNT_ID", None) or "").strip().lstrip("#")
        self._discovery_base_url = (
            discovery_base_url
            if discovery_base_url is not None
            else getattr(settings, "EXN_DISCOVERY_BASE_URL", "https://api.exness-api.com")
        ).rstrip("/")

        self._rest_client = rest_client
        self._connector = connector
        self._validator = validator or QuoteValidator(
            max_staleness_seconds=self.max_staleness_seconds,
            enforce_monotonic_timestamp=True,
        )

    def _check_existing_lock_readonly(self) -> Optional[str]:
        lock_path = self.storage_root / f".collector_{self.symbol.lower()}.lock"
        if not lock_path.exists():
            return None
        if fcntl is None:
            return None
        with open(lock_path, "r", encoding="utf-8") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                return None
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN):
                    return f"Active collector process holds lock '{lock_path.name}'."
                return f"Unable to inspect lock '{lock_path.name}': {type(exc).__name__}"

    def _build_remaining_failures(
        self,
        gates: List[PreflightGateResult],
        start_idx: int,
        failed_gate_name: str,
    ) -> None:
        now_iso = _utc_now_iso()
        for gname in self.GATE_NAMES[start_idx:]:
            gates.append(
                PreflightGateResult(
                    name=gname,
                    passed=False,
                    detail=f"Blocked by upstream failure at gate '{failed_gate_name}'.",
                    checked_at_utc=now_iso,
                )
            )

    def _finish_report(
        self,
        *,
        started_at_utc: str,
        gates: List[PreflightGateResult],
        quotes_summary: Optional[Dict[str, Any]] = None,
    ) -> PreflightReport:
        failed_gate = next((g.name for g in gates if not g.passed), None)
        return PreflightReport(
            symbol=self.symbol,
            account_environment=self.account_environment,
            started_at_utc=started_at_utc,
            completed_at_utc=_utc_now_iso(),
            observation_seconds=self.observation_seconds,
            min_quotes=self.min_quotes,
            max_spread_usd=self.max_spread_usd,
            gates=gates,
            overall_passed=(failed_gate is None),
            failed_gate=failed_gate,
            observed_quotes_summary=quotes_summary or {},
        )

    async def run_async(self) -> PreflightReport:
        """Execute all preflight verification gates sequentially and fail-closed."""
        started_at_utc = _utc_now_iso()
        gates: List[PreflightGateResult] = []
        quotes_summary: Dict[str, Any] = {}

        # ------------------------------------------------------------------
        # Gate 1: SAFETY_AND_HOST_ENVIRONMENT
        # ------------------------------------------------------------------
        safety_errors: List[str] = []
        if bool(getattr(settings, "LIVE_TRADING_ENABLED", True)):
            safety_errors.append("LIVE_TRADING_ENABLED must be False")
        trading_mode = str(getattr(settings, "TRADING_MODE", "")).strip().lower()
        if trading_mode != "paper":
            safety_errors.append(f"TRADING_MODE must be 'paper' (got '{trading_mode}')")
        if not self._api_key or not self._private_key or not self._account_id:
            safety_errors.append("Missing required Exness credentials (EXN_API_KEY/EXN_PRIVATE_KEY/EXN_ACCOUNT_ID)")
        else:
            try:
                ExnessSigner(api_key=self._api_key, private_key=self._private_key)
            except ExnessAuthenticationError as exc:
                safety_errors.append(f"Invalid Ed25519 credential configuration ({type(exc).__name__})")

        if self.session_id:
            target_session_dir = self.storage_root / "sessions" / self.session_id
            if target_session_dir.exists():
                safety_errors.append(f"Target session_id '{self.session_id}' already exists")

        lock_err = self._check_existing_lock_readonly()
        if lock_err:
            safety_errors.append(lock_err)

        if safety_errors:
            gates.append(
                PreflightGateResult(
                    name=self.GATE_NAMES[0],
                    passed=False,
                    detail="; ".join(safety_errors),
                    checked_at_utc=_utc_now_iso(),
                )
            )
            self._build_remaining_failures(gates, 1, self.GATE_NAMES[0])
            return self._finish_report(started_at_utc=started_at_utc, gates=gates)

        gates.append(
            PreflightGateResult(
                name=self.GATE_NAMES[0],
                passed=True,
                detail="Safety invariants confirmed (LIVE_TRADING_ENABLED=false, TRADING_MODE=paper, Ed25519 signer valid, zero lock/session collisions).",
                checked_at_utc=_utc_now_iso(),
                metadata={
                    "account_masked": _mask_secret(self._account_id, 4),
                    "api_key_masked": _mask_secret(self._api_key, 4),
                },
            )
        )

        # Prepare read-only REST client
        rest_client = self._rest_client or ExnessReadOnlyRestClient(
            api_key=self._api_key,
            private_key=self._private_key,
            account_id=self._account_id,
            discovery_base_url=self._discovery_base_url,
        )

        # ------------------------------------------------------------------
        # Gate 2: DYNAMIC_ACCESS_POINT_DISCOVERY & READ_ONLY_AUTH_AND_ACCOUNT
        # ------------------------------------------------------------------
        try:
            ap_url = rest_client.discover_access_point(force_refresh=True)
            parsed_ap = urlparse(str(ap_url))
            if parsed_ap.scheme != "https" or not parsed_ap.netloc:
                raise ValueError(f"Invalid Access Point URL '{ap_url}'")
            ap_host = parsed_ap.netloc
        except Exception as exc:
            gates.append(
                PreflightGateResult(
                    name=self.GATE_NAMES[1],
                    passed=False,
                    detail=f"Unable to verify read-only auth prior to AP discovery: {type(exc).__name__}",
                    checked_at_utc=_utc_now_iso(),
                )
            )
            self._build_remaining_failures(gates, 2, self.GATE_NAMES[1])
            return self._finish_report(started_at_utc=started_at_utc, gates=gates)

        try:
            account_info = rest_client.get_account_details()
            returned_id = str(account_info.get("account_id", self._account_id)).strip().lstrip("#")
            if returned_id and returned_id != self._account_id:
                raise ValueError("Returned account_id does not match configured account")
            is_demo = account_info.get("is_demo")
            if self.account_environment == "demo" and is_demo is False:
                raise ValueError("Configured --account-env=demo but broker reported non-demo account")
            if self.account_environment == "real" and is_demo is True:
                raise ValueError("Configured --account-env=real but broker reported demo account")
            gates.append(
                PreflightGateResult(
                    name=self.GATE_NAMES[1],
                    passed=True,
                    detail=f"Read-only signed Ed25519 authentication succeeded for account {_mask_secret(self._account_id, 4)}.",
                    checked_at_utc=_utc_now_iso(),
                    metadata={"is_demo": is_demo},
                )
            )
        except Exception as exc:
            gates.append(
                PreflightGateResult(
                    name=self.GATE_NAMES[1],
                    passed=False,
                    detail=f"Read-only authentication failed ({type(exc).__name__}): {str(exc)[:120]}",
                    checked_at_utc=_utc_now_iso(),
                )
            )
            self._build_remaining_failures(gates, 2, self.GATE_NAMES[1])
            return self._finish_report(started_at_utc=started_at_utc, gates=gates)

        gates.append(
            PreflightGateResult(
                name=self.GATE_NAMES[2],
                passed=True,
                detail=f"Dynamic Access Point resolved cleanly ({ap_host}).",
                checked_at_utc=_utc_now_iso(),
                metadata={"access_point_host": ap_host},
            )
        )

        # ------------------------------------------------------------------
        # Gate 4: INSTRUMENT_CONDITIONS_AND_TRADE_MODE
        # ------------------------------------------------------------------
        try:
            conditions = rest_client.get_instrument_conditions(self.symbol)
            if not isinstance(conditions, dict):
                raise ValueError("Instrument conditions response is not a mapping")
            raw_trade_mode = conditions.get("trade_mode")
            normalized_mode = str(raw_trade_mode).strip().lower() if raw_trade_mode is not None else ""
            if normalized_mode != "enabled":
                raise ValueError(
                    f"Required trade_mode='enabled' for {self.symbol}, observed trade_mode={raw_trade_mode!r}"
                )
            gates.append(
                PreflightGateResult(
                    name=self.GATE_NAMES[3],
                    passed=True,
                    detail=f"{self.symbol} instrument conditions verified (trade_mode=enabled).",
                    checked_at_utc=_utc_now_iso(),
                    metadata={
                        "trade_mode": raw_trade_mode,
                        "contract_size": conditions.get("contract_size"),
                    },
                )
            )
        except Exception as exc:
            gates.append(
                PreflightGateResult(
                    name=self.GATE_NAMES[3],
                    passed=False,
                    detail=f"{self.symbol} condition/trade_mode gate failed: {exc}",
                    checked_at_utc=_utc_now_iso(),
                )
            )
            self._build_remaining_failures(gates, 4, self.GATE_NAMES[3])
            return self._finish_report(started_at_utc=started_at_utc, gates=gates)

        # ------------------------------------------------------------------
        # Gate 5: WEBSOCKET_SUBSCRIPTION (ephemeral bounded <= 30s in memory)
        # ------------------------------------------------------------------
        connector = self._connector or ExnessWebSocketConnector(
            api_key=self._api_key,
            private_key=self._private_key,
            account_id=self._account_id,
            discovery_base_url=self._discovery_base_url,
            symbol=self.symbol,
            auto_reconnect=False,
        )
        if hasattr(connector, "_cached_access_point"):
            connector._cached_access_point = ap_url

        received_quotes: List[ForwardQuote] = []
        conn_events: List[Dict[str, Any]] = []
        ws_state: Dict[str, Any] = {"connected": False, "disconnect_reason": None}

        def _on_quote(q: ForwardQuote) -> None:
            received_quotes.append(q)

        def _on_conn_event(event_name: str, payload: Dict[str, Any]) -> None:
            conn_events.append({"event": event_name, **payload})
            if event_name in ("CONNECTED", "RECONNECTED"):
                ws_state["connected"] = True
            elif event_name == "DISCONNECTED":
                ws_state["disconnect_reason"] = payload.get("reason") or payload.get("disconnect_reason") or "DISCONNECTED"

        connector.subscribe(_on_quote)
        connector.subscribe_connection_event(_on_conn_event)

        ws_started_ok = False
        try:
            if hasattr(connector, "start_async"):
                ws_started_ok = await connector.start_async()
            else:
                ws_started_ok = connector.start()

            if ws_started_ok:
                obs_start = time.monotonic()
                while (time.monotonic() - obs_start) < self.observation_seconds:
                    if ws_state["connected"] and len(received_quotes) >= self.min_quotes:
                        break
                    if ws_state["disconnect_reason"] and not ws_state["connected"]:
                        break
                    await asyncio.sleep(0.05)
        finally:
            try:
                if hasattr(connector, "stop_async"):
                    await connector.stop_async()
                else:
                    connector.stop()
            except Exception:
                pass

        if not ws_started_ok or not ws_state["connected"]:
            reason = ws_state["disconnect_reason"] or "WebSocket handshake/subscription failed inside observation window"
            gates.append(
                PreflightGateResult(
                    name=self.GATE_NAMES[4],
                    passed=False,
                    detail=f"WebSocket subscription failed ({reason}).",
                    checked_at_utc=_utc_now_iso(),
                )
            )
            self._build_remaining_failures(gates, 5, self.GATE_NAMES[4])
            return self._finish_report(started_at_utc=started_at_utc, gates=gates)

        gates.append(
            PreflightGateResult(
                name=self.GATE_NAMES[4],
                passed=True,
                detail=f"Ephemeral WebSocket subscription verified on {ap_host}; observed {len(received_quotes)} ticks in memory.",
                checked_at_utc=_utc_now_iso(),
                metadata={"observed_quotes": len(received_quotes), "events": [e["event"] for e in conn_events]},
            )
        )

        # ------------------------------------------------------------------
        # Gate 6: QUOTE_STREAM_AND_TIMESTAMPS
        # ------------------------------------------------------------------
        ts_errors: List[str] = []
        if len(received_quotes) < self.min_quotes:
            ts_errors.append(
                f"Received only {len(received_quotes)} quotes within {self.observation_seconds:.1f}s (required >= {self.min_quotes})"
            )

        provider_times: List[datetime] = []
        for idx, quote in enumerate(received_quotes):
            pt = quote.provider_timestamp if quote.provider_timestamp.tzinfo else quote.provider_timestamp.replace(tzinfo=timezone.utc)
            rt = quote.receipt_timestamp if quote.receipt_timestamp.tzinfo else quote.receipt_timestamp.replace(tzinfo=timezone.utc)
            provider_times.append(pt)
            if idx > 0 and pt < provider_times[idx - 1]:
                ts_errors.append(
                    f"Non-monotonic provider timestamp at quote #{idx + 1}: {pt.isoformat()} < {provider_times[idx - 1].isoformat()}"
                )
            staleness = abs((rt - pt).total_seconds())
            if staleness > self.max_staleness_seconds:
                ts_errors.append(
                    f"Quote #{idx + 1} timestamp skew/staleness {staleness:.2f}s exceeds {self.max_staleness_seconds:.1f}s"
                )

        if len(provider_times) >= 2 and provider_times[-1] <= provider_times[0]:
            ts_errors.append(
                f"Provider timestamps did not advance across window ({provider_times[0].isoformat()} -> {provider_times[-1].isoformat()})"
            )

        quotes_summary = {
            "count": len(received_quotes),
            "first_provider_utc": provider_times[0].isoformat() if provider_times else None,
            "last_provider_utc": provider_times[-1].isoformat() if provider_times else None,
        }

        if ts_errors:
            gates.append(
                PreflightGateResult(
                    name=self.GATE_NAMES[5],
                    passed=False,
                    detail="; ".join(ts_errors),
                    checked_at_utc=_utc_now_iso(),
                )
            )
            self._build_remaining_failures(gates, 6, self.GATE_NAMES[5])
            return self._finish_report(started_at_utc=started_at_utc, gates=gates, quotes_summary=quotes_summary)

        gates.append(
            PreflightGateResult(
                name=self.GATE_NAMES[5],
                passed=True,
                detail=f"{len(received_quotes)} quotes with strictly non-decreasing & advancing UTC provider timestamps.",
                checked_at_utc=_utc_now_iso(),
            )
        )

        # ------------------------------------------------------------------
        # Gate 7: SPREAD_VALIDATION
        # ------------------------------------------------------------------
        spread_errors: List[str] = []
        spreads: List[float] = []
        for idx, quote in enumerate(received_quotes):
            if not (math.isfinite(quote.bid) and math.isfinite(quote.ask)) or quote.bid <= 0 or quote.ask <= 0:
                spread_errors.append(f"Invalid bid/ask on quote #{idx + 1}")
                continue
            if quote.bid > quote.ask:
                spread_errors.append(f"Crossed quote on quote #{idx + 1} (bid={quote.bid} > ask={quote.ask})")
                continue
            sp = round(quote.ask - quote.bid, 5)
            spreads.append(sp)
            if sp < self.min_spread_usd or sp > self.max_spread_usd:
                spread_errors.append(
                    f"Spread ${sp:.3f} on quote #{idx + 1} outside allowed [${self.min_spread_usd:.3f}, ${self.max_spread_usd:.3f}]"
                )
                continue
            val = self._validator.validate_quote(quote)
            if not val.is_valid:
                spread_errors.append(
                    f"QuoteValidator rejected quote #{idx + 1}: {', '.join(val.rejection_reasons) or val.status.value}"
                )

        if spreads:
            quotes_summary["spread_min_usd"] = round(min(spreads), 4)
            quotes_summary["spread_max_usd"] = round(max(spreads), 4)

        if spread_errors:
            gates.append(
                PreflightGateResult(
                    name=self.GATE_NAMES[6],
                    passed=False,
                    detail="; ".join(spread_errors),
                    checked_at_utc=_utc_now_iso(),
                )
            )
            return self._finish_report(started_at_utc=started_at_utc, gates=gates, quotes_summary=quotes_summary)

        gates.append(
            PreflightGateResult(
                name=self.GATE_NAMES[6],
                passed=True,
                detail=(
                    f"All {len(received_quotes)} quotes passed QuoteValidator and spread bounds "
                    f"(${min(spreads):.3f}..${max(spreads):.3f})."
                ),
                checked_at_utc=_utc_now_iso(),
            )
        )
        return self._finish_report(started_at_utc=started_at_utc, gates=gates, quotes_summary=quotes_summary)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-Only Pre-Collection Preflight Gate for XAU/USD Forward Collection",
    )
    parser.add_argument("--symbol", type=str, default="XAUUSD", help="Instrument symbol (default: XAUUSD)")
    parser.add_argument(
        "--storage-dir",
        type=str,
        default="data/forward_market/exness/XAUUSD",
        help="Storage root inspected read-only for lock/session collisions",
    )
    parser.add_argument("--session-id", type=str, default=None, help="Target session ID checked for non-collision")
    parser.add_argument("--account-env", type=str, default="demo", help="Expected account env ('demo' or 'real')")
    parser.add_argument(
        "--observation-seconds",
        type=float,
        default=30.0,
        help="Bounded WebSocket observation window in seconds (0 < s <= 30.0; default: 30.0)",
    )
    parser.add_argument(
        "--min-quotes",
        type=int,
        default=3,
        help="Minimum valid bid/ask quotes required within observation window (default: 3)",
    )
    parser.add_argument(
        "--max-spread-usd",
        type=float,
        default=2.50,
        help="Maximum allowable spread in USD (default: 2.50)",
    )
    parser.add_argument("--json", action="store_true", help="Emit sanitized JSON report instead of plain text")
    return parser.parse_args()


async def main() -> int:
    args = parse_args()
    runner = ForwardCollectionPreflight(
        symbol=args.symbol,
        storage_root=args.storage_dir,
        session_id=args.session_id,
        account_environment=args.account_env,
        observation_seconds=args.observation_seconds,
        min_quotes=args.min_quotes,
        max_spread_usd=args.max_spread_usd,
    )
    report = await runner.run_async()
    print(json.dumps(report.to_dict(), indent=2) if args.json else report.to_text())
    return 0 if report.overall_passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
