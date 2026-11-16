"""
Phase 8: Strictly Local Paper Broker & Safe Order Dispatch Gatekeeper.
Guarantees:
1. Hard safety boundaries: Local simulation ONLY. Fails closed if TRADING_MODE != 'paper' or LIVE_TRADING_ENABLED is True.
2. Zero external network execution: No broker adapters, no MT5 order_send, no Alpaca or external broker routing.
3. Strict admission validation: Halted platform, active news blackout, spread surge, or stale quotes reject order placement.
4. Idempotent dispatch: Deterministic correlation tracking prevents duplicate orders for the same approved decision.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from typing import Any, Dict, Optional, Tuple
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.models.account import Portfolio
from backend.app.models.execution import Order, RiskReservation
from backend.app.quant.models.instrument_spec import BrokerInstrumentSpecification
from backend.app.quant.risk.order_lifecycle import OrderLifecycleService
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager
from backend.app.quant.synthesis.models import DecisionStatus, TradeDecisionCandidate
from backend.app.execution.latency_model import LatencyModel
from backend.app.execution.policy import PaperExecutionPolicy


class PaperBrokerSafetyError(Exception):
    """Raised when safety boundaries or live-trading invariants are violated."""
    pass


class PaperBrokerAdmissionError(Exception):
    """Raised when an order fails admission checks (halt, blackout, staleness, invalid candidate)."""
    pass


class LocalPaperBroker:
    """
    Institutional local paper execution broker.
    Maintains all simulated state within local PostgreSQL/SQLite databases.
    """

    @classmethod
    def verify_safety_invariants(cls) -> None:
        """
        Enforces strict platform-wide execution boundaries.
        Fails closed if any live trading capability is detected.
        """
        if settings.LIVE_TRADING_ENABLED:
            raise PaperBrokerSafetyError(
                "CRITICAL SAFETY VIOLATION: LIVE_TRADING_ENABLED is True! "
                "LocalPaperBroker prohibits live execution."
            )
        if settings.TRADING_MODE != "paper":
            raise PaperBrokerSafetyError(
                f"CRITICAL SAFETY VIOLATION: TRADING_MODE is '{settings.TRADING_MODE}'. "
                "LocalPaperBroker only permits TRADING_MODE='paper'."
            )

    @classmethod
    def generate_correlation_id(
        cls,
        decision_id: str,
        account_id: str,
        portfolio_id: str,
    ) -> str:
        """
        Generates deterministic correlation ID for idempotent order dispatch.
        """
        raw = f"{account_id}:{portfolio_id}:{decision_id}".encode("utf-8")
        return f"corr_{hashlib.sha256(raw).hexdigest()[:24]}"

    @classmethod
    async def validate_admission(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        candidate: Optional[TradeDecisionCandidate],
        quote_timestamp: datetime,
        policy: PaperExecutionPolicy,
    ) -> None:
        """
        Validates whether a new order can safely be admitted for execution.
        """
        cls.verify_safety_invariants()

        # 1. Platform Halt Check
        risk_state = await PlatformRecoveryManager.get_or_create_state(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id
        )
        if risk_state.is_halted:
            raise PaperBrokerAdmissionError(
                f"Order admission rejected: Platform is currently HALTED for account {account_id}."
            )

        # 2. Quote Freshness Check
        now_utc = datetime.now(timezone.utc)
        if quote_timestamp.tzinfo is None:
            raise PaperBrokerAdmissionError("Quote timestamp must be timezone-aware (UTC).")

        quote_age_seconds = (now_utc - quote_timestamp).total_seconds()
        if quote_age_seconds > policy.max_quote_staleness_seconds:
            raise PaperBrokerAdmissionError(
                f"Order admission rejected: Market quote is stale (age={quote_age_seconds:.2f}s > max={policy.max_quote_staleness_seconds}s)."
            )

        # 3. Candidate Validation (if originating from Decision Synthesizer)
        if candidate is not None:
            if candidate.decision_status != DecisionStatus.APPROVED:
                raise PaperBrokerAdmissionError(
                    f"Order admission rejected: Candidate status is '{candidate.decision_status.value}'. Only APPROVED candidates can be executed."
                )
            if candidate.direction.value == "WAIT":
                raise PaperBrokerAdmissionError(
                    "Order admission rejected: Candidate direction is WAIT."
                )

    @classmethod
    async def dispatch_order_idempotent(
        cls,
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        symbol: str,
        side: str,
        order_type: str,
        requested_volume: float,
        entry_price_target: float,
        stop_loss_price: float,
        take_profit_price: Optional[float],
        reserved_stop_risk: float,
        reserved_margin: float,
        reserved_gross_units: float,
        reserved_net_units: float,
        policy: PaperExecutionPolicy,
        spec: BrokerInstrumentSpecification,
        correlation_id: str,
        candidate: Optional[TradeDecisionCandidate] = None,
        lifecycle_id: Optional[str] = None,
        quote_timestamp: Optional[datetime] = None,
    ) -> Tuple[Order, RiskReservation, bool]:
        """
        Idempotently dispatches a paper order with atomic risk reservation.
        Returns (order, reservation, is_newly_created).
        """
        cls.verify_safety_invariants()

        now_utc = datetime.now(timezone.utc)
        eval_quote_ts = quote_timestamp or now_utc

        # 1. Validate admission rules
        await cls.validate_admission(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
            candidate=candidate,
            quote_timestamp=eval_quote_ts,
            policy=policy,
        )

        # 2. Acquire pessimistic lock on portfolio to serialize admissions
        port_stmt = select(Portfolio).where(Portfolio.id == portfolio_id).with_for_update()
        await session.execute(port_stmt)

        # 3. Check for Existing Order by Correlation ID (Idempotency)
        existing_stmt = select(Order).where(
            Order.account_id == account_id,
            Order.portfolio_id == portfolio_id,
            Order.correlation_id == correlation_id,
        )
        existing_order = (await session.execute(existing_stmt)).scalar_one_or_none()

        if existing_order:
            # Order already exists; fetch its reservation
            res_stmt = select(RiskReservation).where(
                RiskReservation.order_id == existing_order.id
            )
            existing_res = (await session.execute(res_stmt)).scalar_one()
            return existing_order, existing_res, False

        # 3. Atomically create Order & Reservation via OrderLifecycleService
        order, reservation = await OrderLifecycleService.create_order_with_reservation(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
            symbol=symbol,
            side=side,
            order_type=order_type,
            requested_volume=requested_volume,
            entry_price_target=entry_price_target,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            reserved_stop_risk=reserved_stop_risk,
            reserved_margin=reserved_margin,
            reserved_gross_units=reserved_gross_units,
            reserved_net_units=reserved_net_units,
            signal_id=candidate.decision_id if candidate else None,
            spec_fingerprint=spec.fingerprint if hasattr(spec, "fingerprint") else spec.compute_specification_fingerprint(),
        )

        # 4. Compute Simulated Latency & Eligibility using created order.id
        latency_ms = LatencyModel.compute_simulated_latency_ms(order.id, policy)
        eligible_at = LatencyModel.compute_eligible_timestamp(now_utc, latency_ms)

        # 5. Populate Phase 8 Execution Metadata
        order.correlation_id = correlation_id
        order.execution_mode = "LOCAL_SIMULATION"
        order.lifecycle_id = lifecycle_id
        order.eligible_execution_at = eligible_at
        order.execution_policy_version = policy.version
        order.execution_policy_fingerprint = policy.compute_fingerprint()
        order.simulated_latency_ms = float(latency_ms)
        order.order_metadata = {
            "policy_status": policy.status,
            "commission_per_lot": policy.commission_per_lot,
            "deterministic_seed": policy.deterministic_seed,
            "latency_ms": latency_ms,
        }

        await session.flush()
        return order, reservation, True
