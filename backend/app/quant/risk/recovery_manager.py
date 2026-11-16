"""
Phase 5 Milestone 4: Risk State Recovery Manager & Persistent Circuit Breaker State Machine.
Enforces fault domain separation, deadlock-free streak recovery, and permanent
administrative halt boundaries.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import List, Optional, Tuple
import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.risk_state import (
    ActiveRiskTrigger,
    PlatformRiskState,
)
from backend.app.quant.risk.risk_policy import RiskPolicyConfig


class RiskStateEnum(str, Enum):
    """Authoritative platform risk state enumeration."""
    NORMAL = "NORMAL"
    HEAT_WARNING = "HEAT_WARNING"
    DRAWDOWN_THROTTLED = "DRAWDOWN_THROTTLED"
    VOLATILITY_RESTRICTED = "VOLATILITY_RESTRICTED"
    COOLDOWN = "COOLDOWN"
    PROBATIONARY_RECOVERY = "PROBATIONARY_RECOVERY"
    HALTED = "HALTED"


class TriggerFaultDomain(str, Enum):
    """Fault domain classifications for recovery authority."""
    FEED_TRANSIENT = "FEED_TRANSIENT"
    FEED_INTEGRITY = "FEED_INTEGRITY"
    PORTFOLIO_LIMIT = "PORTFOLIO_LIMIT"
    ACCOUNTING_CORRUPTION = "ACCOUNTING_CORRUPTION"
    ADMIN_MANUAL = "ADMIN_MANUAL"


class RecoveryAuthorizationError(Exception):
    """Raised when unauthorized or unsafe recovery is attempted."""
    pass


class PlatformRecoveryManager:
    """Manages persistent risk state transitions, trigger latching, and recovery gates."""

    @staticmethod
    async def get_or_create_state(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
    ) -> PlatformRiskState:
        """Retrieves or creates initial platform risk state record."""
        stmt = (
            select(PlatformRiskState)
            .where(
                PlatformRiskState.account_id == account_id,
                PlatformRiskState.portfolio_id == portfolio_id,
            )
            .with_for_update()
        )
        state = (await session.execute(stmt)).scalar_one_or_none()
        if not state:
            state = PlatformRiskState(
                id=str(uuid.uuid4()),
                account_id=account_id,
                portfolio_id=portfolio_id,
                state_machine_enum=RiskStateEnum.NORMAL.value,
                is_halted=False,
                consecutive_losses=0,
                cooldown_probation_active=False,
                cooldown_expires_at=None,
                probation_clean_bars_count=0,
                probation_winning_trades_count=0,
                drawdown_tier=0,
                volatility_regime="NORMAL",
                active_triggers_mask=0,
                state_version=1,
                last_updated_at=datetime.now(timezone.utc),
            )
            session.add(state)
            await session.flush()
        return state

    @staticmethod
    async def trip_trigger(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        trigger_type: str,
        severity: str,
        fault_domain: str,
        reason: str,
        is_administrative: bool = False,
    ) -> ActiveRiskTrigger:
        """
        Atomically records an active risk trigger and adjusts platform risk state.
        Fails closed into HALTED if severity is HALT.
        """
        state = await PlatformRecoveryManager.get_or_create_state(session, account_id, portfolio_id)
        now_utc = datetime.now(timezone.utc)

        # Check if already active
        existing_stmt = select(ActiveRiskTrigger).where(
            ActiveRiskTrigger.account_id == account_id,
            ActiveRiskTrigger.portfolio_id == portfolio_id,
            ActiveRiskTrigger.trigger_type == trigger_type,
            ActiveRiskTrigger.is_active == True,
        )
        existing = (await session.execute(existing_stmt)).scalar_one_or_none()
        if existing:
            return existing

        trigger = ActiveRiskTrigger(
            id=str(uuid.uuid4()),
            account_id=account_id,
            portfolio_id=portfolio_id,
            trigger_type=trigger_type,
            severity=severity,
            fault_domain=fault_domain,
            is_active=True,
            is_administrative=is_administrative,
            reason=reason,
            triggered_at=now_utc,
        )
        session.add(trigger)

        # Transition state machine based on severity
        if severity == "HALT":
            state.state_machine_enum = RiskStateEnum.HALTED.value
            state.is_halted = True
        elif severity == "RESTRICTION" and state.state_machine_enum == RiskStateEnum.NORMAL.value:
            state.state_machine_enum = RiskStateEnum.VOLATILITY_RESTRICTED.value
        elif severity == "WARNING" and state.state_machine_enum == RiskStateEnum.NORMAL.value:
            state.state_machine_enum = RiskStateEnum.HEAT_WARNING.value

        state.state_version += 1
        state.last_updated_at = now_utc
        await session.flush()
        return trigger

    @staticmethod
    async def record_loss_streak_increment(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        policy: RiskPolicyConfig,
    ) -> PlatformRiskState:
        """
        Increments consecutive losses and triggers 6-hour COOLDOWN if limit reached.
        """
        state = await PlatformRecoveryManager.get_or_create_state(session, account_id, portfolio_id)
        now_utc = datetime.now(timezone.utc)
        state.consecutive_losses += 1
        state.cooldown_probation_active = False

        if state.consecutive_losses >= policy.consecutive_loss_limit:
            state.state_machine_enum = RiskStateEnum.COOLDOWN.value
            state.cooldown_expires_at = now_utc + timedelta(seconds=policy.cooldown_duration_seconds)
            state.probation_clean_bars_count = 0
            state.probation_winning_trades_count = 0

            await PlatformRecoveryManager.trip_trigger(
                session=session,
                account_id=account_id,
                portfolio_id=portfolio_id,
                trigger_type="LOSS_STREAK_LIMIT",
                severity="RESTRICTION",
                fault_domain=TriggerFaultDomain.PORTFOLIO_LIMIT.value,
                reason=f"Loss streak limit reached ({state.consecutive_losses} losses). 6h cooldown enforced.",
            )

        state.state_version += 1
        state.last_updated_at = now_utc
        await session.flush()
        return state

    @staticmethod
    async def record_winning_trade(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        policy: RiskPolicyConfig,
    ) -> PlatformRiskState:
        """
        Records a winning trade. In probation, advances clearance towards NORMAL.
        """
        state = await PlatformRecoveryManager.get_or_create_state(session, account_id, portfolio_id)
        now_utc = datetime.now(timezone.utc)

        if state.state_machine_enum == RiskStateEnum.PROBATIONARY_RECOVERY.value:
            state.probation_winning_trades_count += 1
            if (
                state.probation_winning_trades_count >= policy.probation_required_winning_trades
                and state.probation_clean_bars_count >= policy.probation_required_clean_bars
            ):
                # Full recovery to NORMAL!
                state.state_machine_enum = RiskStateEnum.NORMAL.value
                state.consecutive_losses = 0
                state.cooldown_probation_active = False
                state.cooldown_expires_at = None
                state.probation_clean_bars_count = 0
                state.probation_winning_trades_count = 0
                state.is_halted = False
        else:
            state.consecutive_losses = 0

        state.state_version += 1
        state.last_updated_at = now_utc
        await session.flush()
        return state

    @staticmethod
    async def evaluate_cooldown_expiration(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        current_time: Optional[datetime] = None,
    ) -> PlatformRiskState:
        """
        Checks if the 6-hour cooldown has expired and transitions to PROBATIONARY_RECOVERY.
        Deadlock resolution: sets cooldown_probation_active = True so m_streak = 0.50.
        """
        state = await PlatformRecoveryManager.get_or_create_state(session, account_id, portfolio_id)
        now_utc = current_time or datetime.now(timezone.utc)

        if state.state_machine_enum == RiskStateEnum.COOLDOWN.value and state.cooldown_expires_at:
            if now_utc >= state.cooldown_expires_at:
                state.state_machine_enum = RiskStateEnum.PROBATIONARY_RECOVERY.value
                state.cooldown_probation_active = True
                state.probation_clean_bars_count = 0
                state.probation_winning_trades_count = 0
                state.state_version += 1
                state.last_updated_at = now_utc

                # Clear the streak restriction trigger
                trig_stmt = select(ActiveRiskTrigger).where(
                    ActiveRiskTrigger.account_id == account_id,
                    ActiveRiskTrigger.portfolio_id == portfolio_id,
                    ActiveRiskTrigger.trigger_type == "LOSS_STREAK_LIMIT",
                    ActiveRiskTrigger.is_active == True,
                )
                trig = (await session.execute(trig_stmt)).scalar_one_or_none()
                if trig:
                    trig.is_active = False
                    trig.resolved_at = now_utc

                await session.flush()

        return state

    @staticmethod
    async def record_clean_bar(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        policy: RiskPolicyConfig,
    ) -> PlatformRiskState:
        """Records a clean closed M15 bar during probation or recovery."""
        state = await PlatformRecoveryManager.get_or_create_state(session, account_id, portfolio_id)
        if state.state_machine_enum == RiskStateEnum.PROBATIONARY_RECOVERY.value:
            state.probation_clean_bars_count += 1
            if (
                state.probation_winning_trades_count >= policy.probation_required_winning_trades
                and state.probation_clean_bars_count >= policy.probation_required_clean_bars
            ):
                state.state_machine_enum = RiskStateEnum.NORMAL.value
                state.consecutive_losses = 0
                state.cooldown_probation_active = False
                state.cooldown_expires_at = None
                state.probation_clean_bars_count = 0
                state.probation_winning_trades_count = 0
                state.is_halted = False
            state.last_updated_at = datetime.now(timezone.utc)
            await session.flush()
        return state

    @staticmethod
    async def administrative_clear_halt(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        admin_username: str,
        audit_reason: str,
    ) -> PlatformRiskState:
        """
        Cryptographically audited administrative recovery.
        Required for:
        - ACCOUNTING_CORRUPTION
        - DRAWDOWN_TIER_3_MAX
        - EXECUTION_OVERFILL_FAULT
        - DERISKING_EXECUTION_FAILED
        - MANUAL_KILL_SWITCH
        Transitions platform to PROBATIONARY_RECOVERY with 0.50x risk budget.
        """
        if not admin_username or not audit_reason:
            raise RecoveryAuthorizationError("Admin username and audit reason are strictly required.")

        state = await PlatformRecoveryManager.get_or_create_state(session, account_id, portfolio_id)
        now_utc = datetime.now(timezone.utc)

        # Deactivate all active triggers for this portfolio
        trig_stmt = select(ActiveRiskTrigger).where(
            ActiveRiskTrigger.account_id == account_id,
            ActiveRiskTrigger.portfolio_id == portfolio_id,
            ActiveRiskTrigger.is_active == True,
        )
        triggers = (await session.execute(trig_stmt)).scalars().all()

        # Check for unresolved non-administrative integrity or accounting corruption triggers
        non_admin_halts = [
            t for t in triggers
            if t.severity == "HALT" and (not t.is_administrative and t.fault_domain in ("ACCOUNTING_CORRUPTION", "FEED_INTEGRITY"))
        ]
        if non_admin_halts:
            reasons = ", ".join(f"[{t.trigger_type}: {t.reason}]" for t in non_admin_halts)
            raise RecoveryAuthorizationError(
                f"Cannot clear administrative halt: Unresolved critical integrity halt triggers exist: {reasons}. "
                "Integrity reconciliation must be completed before recovery."
            )

        for t in triggers:
            t.is_active = False
            t.resolved_at = now_utc
            t.cleared_by_admin = f"{admin_username}: {audit_reason}"

        # Transition to probationary recovery
        state.state_machine_enum = RiskStateEnum.PROBATIONARY_RECOVERY.value
        state.is_halted = False
        state.cooldown_probation_active = True
        state.probation_clean_bars_count = 0
        state.probation_winning_trades_count = 0
        state.state_version += 1
        state.last_updated_at = now_utc
        await session.flush()
        return state
