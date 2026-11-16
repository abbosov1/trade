from datetime import datetime, timezone
import hashlib
from typing import Any, Dict, List, Optional
import uuid
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.models.execution import RiskReservation
from backend.app.models.lifecycle import SignalLifecycle, SignalLifecycleEvent
from backend.app.quant.lifecycle.models import LifecycleState, ResolutionMethod
from backend.app.quant.synthesis.models import DecisionStatus, TradeDecisionCandidate, TradeDirection
from backend.app.realtime.outbox_service import OutboxService


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SignalLifecycleService:
    """
    Authoritative service for persistent, auditable tracking of simulated signal lifecycles.
    Strictly simulated execution domain — DOES NOT route or create real broker orders.
    """

    @classmethod
    async def create_lifecycle_from_candidate(
        cls,
        session: AsyncSession,
        candidate: TradeDecisionCandidate,
        reservation_id: Optional[str] = None,
        actor: str = "SYNTHESIZER_PIPELINE",
    ) -> SignalLifecycle:
        """
        Initializes a simulated lifecycle record in PENDING state from an APPROVED candidate.
        Strictly rejects WAIT or REJECTED candidates.
        """
        if candidate.decision_status != DecisionStatus.APPROVED:
            raise ValueError(
                f"Cannot create lifecycle: Candidate status is {candidate.decision_status.value}. "
                "Only APPROVED candidates are admitted to the lifecycle monitor."
            )

        if not candidate.direction or candidate.direction == TradeDirection.WAIT:
            raise ValueError("Cannot create lifecycle: Candidate direction must be BUY or SELL.")

        b = candidate.barrier_details
        entry_ref = b.get("entry_reference_price")
        tp_price = b.get("take_profit_price")
        sl_price = b.get("stop_loss_price")

        if not entry_ref or not tp_price or not sl_price:
            raise ValueError("Cannot create lifecycle: Missing required barrier prices (entry, TP, SL).")

        now = utc_now()
        lifecycle_id = str(uuid.uuid4())

        record = SignalLifecycle(
            id=lifecycle_id,
            decision_id=candidate.decision_id,
            reservation_id=reservation_id or candidate.reservation_reference,
            symbol=candidate.symbol,
            direction=candidate.direction.value,
            state=LifecycleState.PENDING.value,
            entry_reference_price=float(entry_ref),
            activation_price=None,
            stop_loss_price=float(sl_price),
            take_profit_price=float(tp_price),
            cost_adjusted_rr=float(b.get("cost_adjusted_reward_to_risk") or 1.5),
            decision_timestamp=candidate.decision_timestamp,
            activated_at=None,
            closed_at=None,
            exit_price=None,
            terminal_reason=None,
            resolution_method=None,
            barrier_fingerprint=candidate.barrier_details.get("fingerprint") or candidate.instrument_fingerprint,
            decision_fingerprint=candidate.decision_fingerprint,
            lifecycle_version="v1.0.0",
            provenance={
                "model_version": candidate.model_provenance.get("model_version", "unknown"),
                "calibration_version": candidate.model_provenance.get("calibration_version", "unknown"),
                "probabilities": candidate.model_probabilities,
                "ev_net": candidate.ev_calculation.get("net_ev_usd_per_oz", 0.0),
                "is_simulation": True,
            },
            created_at=now,
            updated_at=now,
        )
        session.add(record)

        # Append initial transition event
        idempotency_key = f"{lifecycle_id}:CREATED:{now.isoformat()}"
        initial_event = SignalLifecycleEvent(
            id=str(uuid.uuid4()),
            lifecycle_id=lifecycle_id,
            from_state=None,
            to_state=LifecycleState.PENDING.value,
            event_type="LIFECYCLE_CREATED",
            event_timestamp=now,
            observation_timestamp=candidate.decision_timestamp,
            price=float(entry_ref),
            reason="Approved decision candidate admitted to local simulation monitor.",
            idempotency_key=idempotency_key,
            actor=actor,
            created_at=now,
        )
        session.add(initial_event)

        # Record outbox event for durable delivery
        await OutboxService.record_event(
            session=session,
            event_type="lifecycle.created",
            stream_id=f"lifecycle:{record.symbol}",
            payload={
                "lifecycle_id": lifecycle_id,
                "decision_id": candidate.decision_id,
                "symbol": candidate.symbol,
                "direction": candidate.direction.value,
                "state": LifecycleState.PENDING.value,
                "entry_reference_price": float(entry_ref),
                "take_profit_price": float(tp_price),
                "stop_loss_price": float(sl_price),
                "version": record.version,
            },
            correlation_id=candidate.decision_id,
            source="LOCAL_SIMULATION",
            source_type="SIMULATION_ENGINE",
            occurred_at=now,
        )

        await session.flush()
        return record

    @classmethod
    async def process_quote_observation(
        cls,
        session: AsyncSession,
        lifecycle_id: str,
        bid: float,
        ask: float,
        observation_time: datetime,
        actor: str = "LOCAL_SIMULATION_FEED",
    ) -> Optional[SignalLifecycle]:
        """
        Evaluates a point-in-time executable quote against lifecycle rules.
        Executable side conventions:
        - BUY entry activates at ASK; BUY exit evaluates at BID.
        - SELL entry activates at BID; SELL exit evaluates at ASK.
        """
        stmt = select(SignalLifecycle).where(SignalLifecycle.id == lifecycle_id).with_for_update()
        result = await session.execute(stmt)
        record = result.scalar_one_or_none()

        if not record:
            return None

        # Idempotent terminal protection
        if record.state in (
            LifecycleState.HIT_TP.value,
            LifecycleState.HIT_SL.value,
            LifecycleState.EXPIRED.value,
            LifecycleState.CANCELLED.value,
        ):
            return record

        now = utc_now()

        # -------------------------------------------------------------
        # 1. State: PENDING -> ACTIVE (Simulated Entry Activation)
        # -------------------------------------------------------------
        if record.state == LifecycleState.PENDING.value:
            if record.direction == "BUY":
                # BUY entry executes at Ask
                event_key = f"{lifecycle_id}:ACTIVE:{observation_time.isoformat()}"
                check_evt = await session.execute(
                    select(SignalLifecycleEvent).where(SignalLifecycleEvent.idempotency_key == event_key)
                )
                if check_evt.scalar_one_or_none():
                    return record

                record.state = LifecycleState.ACTIVE.value
                record.activation_price = ask
                record.activated_at = observation_time
                record.version += 1
                record.updated_at = now

                event = SignalLifecycleEvent(
                    id=str(uuid.uuid4()),
                    lifecycle_id=lifecycle_id,
                    from_state=LifecycleState.PENDING.value,
                    to_state=LifecycleState.ACTIVE.value,
                    event_type="SIMULATED_ACTIVATION",
                    event_timestamp=now,
                    observation_timestamp=observation_time,
                    price=ask,
                    reason=f"Simulated BUY entry activated at Ask quote {ask:.2f}.",
                    idempotency_key=event_key,
                    actor=actor,
                    created_at=now,
                )
                session.add(event)

                await OutboxService.record_event(
                    session=session,
                    event_type="lifecycle.activated",
                    stream_id=f"lifecycle:{record.symbol}",
                    payload={
                        "lifecycle_id": lifecycle_id,
                        "decision_id": record.decision_id,
                        "symbol": record.symbol,
                        "direction": "BUY",
                        "state": LifecycleState.ACTIVE.value,
                        "activation_price": ask,
                        "version": record.version,
                    },
                    correlation_id=record.decision_id,
                    source="LOCAL_SIMULATION",
                    source_type="SIMULATION_ENGINE",
                    occurred_at=observation_time,
                )

                await session.flush()
                return record

            elif record.direction == "SELL":
                # SELL entry executes at Bid
                event_key = f"{lifecycle_id}:ACTIVE:{observation_time.isoformat()}"
                check_evt = await session.execute(
                    select(SignalLifecycleEvent).where(SignalLifecycleEvent.idempotency_key == event_key)
                )
                if check_evt.scalar_one_or_none():
                    return record

                record.state = LifecycleState.ACTIVE.value
                record.activation_price = bid
                record.activated_at = observation_time
                record.version += 1
                record.updated_at = now

                event = SignalLifecycleEvent(
                    id=str(uuid.uuid4()),
                    lifecycle_id=lifecycle_id,
                    from_state=LifecycleState.PENDING.value,
                    to_state=LifecycleState.ACTIVE.value,
                    event_type="SIMULATED_ACTIVATION",
                    event_timestamp=now,
                    observation_timestamp=observation_time,
                    price=bid,
                    reason=f"Simulated SELL entry activated at Bid quote {bid:.2f}.",
                    idempotency_key=event_key,
                    actor=actor,
                    created_at=now,
                )
                session.add(event)

                await OutboxService.record_event(
                    session=session,
                    event_type="lifecycle.activated",
                    stream_id=f"lifecycle:{record.symbol}",
                    payload={
                        "lifecycle_id": lifecycle_id,
                        "decision_id": record.decision_id,
                        "symbol": record.symbol,
                        "direction": "SELL",
                        "state": LifecycleState.ACTIVE.value,
                        "activation_price": bid,
                        "version": record.version,
                    },
                    correlation_id=record.decision_id,
                    source="LOCAL_SIMULATION",
                    source_type="SIMULATION_ENGINE",
                    occurred_at=observation_time,
                )

                await session.flush()
                return record

        # -------------------------------------------------------------
        # 2. State: ACTIVE -> HIT_TP or HIT_SL
        # -------------------------------------------------------------
        if record.state == LifecycleState.ACTIVE.value:
            if record.direction == "BUY":
                # BUY exit is at Bid
                if bid >= record.take_profit_price:
                    return await cls._transition_terminal(
                        session=session,
                        record=record,
                        to_state=LifecycleState.HIT_TP.value,
                        event_type="TAKE_PROFIT_TRIGGERED",
                        price=bid,
                        observation_time=observation_time,
                        reason=f"Take-profit triggered: Executable Bid {bid:.2f} >= TP {record.take_profit_price:.2f}.",
                        method=ResolutionMethod.EXACT_QUOTE.value,
                        actor=actor,
                    )
                elif bid <= record.stop_loss_price:
                    return await cls._transition_terminal(
                        session=session,
                        record=record,
                        to_state=LifecycleState.HIT_SL.value,
                        event_type="STOP_LOSS_TRIGGERED",
                        price=bid,
                        observation_time=observation_time,
                        reason=f"Stop-loss triggered: Executable Bid {bid:.2f} <= SL {record.stop_loss_price:.2f}.",
                        method=ResolutionMethod.EXACT_QUOTE.value,
                        actor=actor,
                    )

            elif record.direction == "SELL":
                # SELL exit is at Ask
                if ask <= record.take_profit_price:
                    return await cls._transition_terminal(
                        session=session,
                        record=record,
                        to_state=LifecycleState.HIT_TP.value,
                        event_type="TAKE_PROFIT_TRIGGERED",
                        price=ask,
                        observation_time=observation_time,
                        reason=f"Take-profit triggered: Executable Ask {ask:.2f} <= TP {record.take_profit_price:.2f}.",
                        method=ResolutionMethod.EXACT_QUOTE.value,
                        actor=actor,
                    )
                elif ask >= record.stop_loss_price:
                    return await cls._transition_terminal(
                        session=session,
                        record=record,
                        to_state=LifecycleState.HIT_SL.value,
                        event_type="STOP_LOSS_TRIGGERED",
                        price=ask,
                        observation_time=observation_time,
                        reason=f"Stop-loss triggered: Executable Ask {ask:.2f} >= SL {record.stop_loss_price:.2f}.",
                        method=ResolutionMethod.EXACT_QUOTE.value,
                        actor=actor,
                    )

        return record

    @classmethod
    async def process_bar_observation(
        cls,
        session: AsyncSession,
        lifecycle_id: str,
        high: float,
        low: float,
        close: float,
        observation_time: datetime,
        is_expired: bool = False,
        actor: str = "LOCAL_SIMULATION_FEED",
    ) -> Optional[SignalLifecycle]:
        """
        Evaluates an OHLC bar for terminal resolution with strict ambiguous-bar safety:
        If both Stop-Loss and Take-Profit are touched in the same bar, applies conservative
        stop-first resolution (HIT_SL). Never assumes the profitable outcome.
        """
        stmt = select(SignalLifecycle).where(SignalLifecycle.id == lifecycle_id).with_for_update()
        result = await session.execute(stmt)
        record = result.scalar_one_or_none()

        if not record or record.state != LifecycleState.ACTIVE.value:
            return record

        now = utc_now()

        # Handle vertical horizon expiration
        if is_expired:
            return await cls._transition_terminal(
                session=session,
                record=record,
                to_state=LifecycleState.EXPIRED.value,
                event_type="VERTICAL_EXPIRY_REACHED",
                price=close,
                observation_time=observation_time,
                reason="Vertical time horizon reached before barrier touch.",
                method=ResolutionMethod.VERTICAL_HORIZON_EXPIRY.value,
                actor=actor,
            )

        if record.direction == "BUY":
            tp_touched = high >= record.take_profit_price
            sl_touched = low <= record.stop_loss_price

            if tp_touched and sl_touched:
                # Ambiguous bar: conservative stop-first resolution
                return await cls._transition_terminal(
                    session=session,
                    record=record,
                    to_state=LifecycleState.HIT_SL.value,
                    event_type="STOP_LOSS_TRIGGERED",
                    price=record.stop_loss_price,
                    observation_time=observation_time,
                    reason=(
                        f"Ambiguous same-bar touch: High {high:.2f} >= TP {record.take_profit_price:.2f} "
                        f"and Low {low:.2f} <= SL {record.stop_loss_price:.2f}. "
                        "Resolved conservatively as stop-loss."
                    ),
                    method=ResolutionMethod.BAR_CONSERVATIVE_STOP_FIRST.value,
                    actor=actor,
                )
            elif tp_touched:
                return await cls._transition_terminal(
                    session=session,
                    record=record,
                    to_state=LifecycleState.HIT_TP.value,
                    event_type="TAKE_PROFIT_TRIGGERED",
                    price=record.take_profit_price,
                    observation_time=observation_time,
                    reason=f"Take-profit touched: High {high:.2f} >= TP {record.take_profit_price:.2f}.",
                    method=ResolutionMethod.EXACT_QUOTE.value,
                    actor=actor,
                )
            elif sl_touched:
                return await cls._transition_terminal(
                    session=session,
                    record=record,
                    to_state=LifecycleState.HIT_SL.value,
                    event_type="STOP_LOSS_TRIGGERED",
                    price=record.stop_loss_price,
                    observation_time=observation_time,
                    reason=f"Stop-loss touched: Low {low:.2f} <= SL {record.stop_loss_price:.2f}.",
                    method=ResolutionMethod.EXACT_QUOTE.value,
                    actor=actor,
                )

        elif record.direction == "SELL":
            tp_touched = low <= record.take_profit_price
            sl_touched = high >= record.stop_loss_price

            if tp_touched and sl_touched:
                # Ambiguous bar: conservative stop-first resolution
                return await cls._transition_terminal(
                    session=session,
                    record=record,
                    to_state=LifecycleState.HIT_SL.value,
                    event_type="STOP_LOSS_TRIGGERED",
                    price=record.stop_loss_price,
                    observation_time=observation_time,
                    reason=(
                        f"Ambiguous same-bar touch: Low {low:.2f} <= TP {record.take_profit_price:.2f} "
                        f"and High {high:.2f} >= SL {record.stop_loss_price:.2f}. "
                        "Resolved conservatively as stop-loss."
                    ),
                    method=ResolutionMethod.BAR_CONSERVATIVE_STOP_FIRST.value,
                    actor=actor,
                )
            elif tp_touched:
                return await cls._transition_terminal(
                    session=session,
                    record=record,
                    to_state=LifecycleState.HIT_TP.value,
                    event_type="TAKE_PROFIT_TRIGGERED",
                    price=record.take_profit_price,
                    observation_time=observation_time,
                    reason=f"Take-profit touched: Low {low:.2f} <= TP {record.take_profit_price:.2f}.",
                    method=ResolutionMethod.EXACT_QUOTE.value,
                    actor=actor,
                )
            elif sl_touched:
                return await cls._transition_terminal(
                    session=session,
                    record=record,
                    to_state=LifecycleState.HIT_SL.value,
                    event_type="STOP_LOSS_TRIGGERED",
                    price=record.stop_loss_price,
                    observation_time=observation_time,
                    reason=f"Stop-loss touched: High {high:.2f} >= SL {record.stop_loss_price:.2f}.",
                    method=ResolutionMethod.EXACT_QUOTE.value,
                    actor=actor,
                )

        return record

    @classmethod
    async def cancel_lifecycle(
        cls,
        session: AsyncSession,
        lifecycle_id: str,
        reason: str,
        actor: str = "PRE_BLACKOUT_SWEEP",
    ) -> Optional[SignalLifecycle]:
        """
        Cancels a PENDING simulated candidate prior to economic news blackout or on explicit admin cancellation.

        CRITICAL SAFETY RULE:
        ACTIVE simulated positions represent already executed entries and MUST NOT be cancelled by pre-blackout sweeps!
        ACTIVE positions remain monitored for take-profit, stop-loss, and vertical expiry with full risk accounting.
        """
        stmt = select(SignalLifecycle).where(SignalLifecycle.id == lifecycle_id).with_for_update()
        result = await session.execute(stmt)
        record = result.scalar_one_or_none()

        if not record:
            return None

        # If already terminal, return unchanged (idempotent no-op)
        if record.state in (
            LifecycleState.HIT_TP.value,
            LifecycleState.HIT_SL.value,
            LifecycleState.EXPIRED.value,
            LifecycleState.CANCELLED.value,
        ):
            return record

        # CRITICAL SAFETY INVARIANT: Active positions are NEVER cancelled by pre-blackout sweeps
        if record.state == LifecycleState.ACTIVE.value:
            if actor == "PRE_BLACKOUT_SWEEP":
                # Explicitly preserved: remains ACTIVE, retaining SL/TP, risk accounting, and reservations
                return record
            raise ValueError("Cannot cancel ACTIVE lifecycle. Active positions must resolve via TP, SL, or expiry.")

        # At this point, record.state must be PENDING
        return await cls._transition_terminal(
            session=session,
            record=record,
            to_state=LifecycleState.CANCELLED.value,
            event_type="LIFECYCLE_CANCELLED",
            price=record.entry_reference_price,
            observation_time=utc_now(),
            reason=reason,
            method=ResolutionMethod.PRE_BLACKOUT_SWEEP.value,
            actor=actor,
        )

    @classmethod
    async def sweep_pending_lifecycles_prior_to_blackout(
        cls,
        session: AsyncSession,
        symbol: str,
        blackout_event_name: str,
        actor: str = "PRE_BLACKOUT_SWEEP",
    ) -> List[SignalLifecycle]:
        """
        Identifies and safely cancels all PENDING simulated lifecycles for symbol prior to an upcoming news blackout.
        Guarantees:
        1. Only PENDING lifecycles are cancelled.
        2. ACTIVE simulated positions are NEVER cancelled and remain monitored under original SL/TP.
        3. Headroom reservations for cancelled pending lifecycles are released exactly once.
        4. Re-running the sweep is completely idempotent (no duplicate events, no duplicate releases).
        """
        stmt = (
            select(SignalLifecycle)
            .where(
                SignalLifecycle.symbol == symbol,
                SignalLifecycle.state == LifecycleState.PENDING.value,
            )
            .with_for_update()
        )
        records = (await session.execute(stmt)).scalars().all()
        cancelled_records: List[SignalLifecycle] = []

        for record in records:
            reason = f"Pre-blackout entry cancellation: High-impact economic news '{blackout_event_name}' approaching."
            cancelled = await cls.cancel_lifecycle(
                session=session,
                lifecycle_id=record.id,
                reason=reason,
                actor=actor,
            )
            if cancelled and cancelled.state == LifecycleState.CANCELLED.value:
                cancelled_records.append(cancelled)

        return cancelled_records

    @classmethod
    async def _transition_terminal(
        cls,
        session: AsyncSession,
        record: SignalLifecycle,
        to_state: str,
        event_type: str,
        price: float,
        observation_time: datetime,
        reason: str,
        method: str,
        actor: str,
    ) -> SignalLifecycle:
        """Internal helper for atomic terminal state transition, idempotency, and immutable event recording."""
        now = utc_now()
        from_state = record.state

        # Terminal state protection: terminal state cannot transition again
        if from_state in (
            LifecycleState.HIT_TP.value,
            LifecycleState.HIT_SL.value,
            LifecycleState.EXPIRED.value,
            LifecycleState.CANCELLED.value,
        ):
            return record

        event_key = f"{record.id}:{to_state}:{observation_time.isoformat()}"
        # Check idempotency key to prevent duplicate transition events
        existing_stmt = select(SignalLifecycleEvent).where(SignalLifecycleEvent.idempotency_key == event_key)
        existing_evt = (await session.execute(existing_stmt)).scalar_one_or_none()
        if existing_evt:
            return record

        record.state = to_state
        record.exit_price = price
        record.closed_at = observation_time
        record.terminal_reason = reason
        record.resolution_method = method
        record.version += 1
        record.updated_at = now

        event = SignalLifecycleEvent(
            id=str(uuid.uuid4()),
            lifecycle_id=record.id,
            from_state=from_state,
            to_state=to_state,
            event_type=event_type,
            event_timestamp=now,
            observation_timestamp=observation_time,
            price=price,
            reason=reason,
            idempotency_key=event_key,
            actor=actor,
            created_at=now,
        )
        session.add(event)

        # Release reservation if cancelling PENDING order
        if to_state == LifecycleState.CANCELLED.value and record.reservation_id:
            res_stmt = select(RiskReservation).where(
                (RiskReservation.id == record.reservation_id) | (RiskReservation.order_id == record.reservation_id),
                RiskReservation.status.in_(["ACTIVE", "PARTIALLY_CONSUMED"]),
            ).with_for_update()
            reservation = (await session.execute(res_stmt)).scalar_one_or_none()
            if reservation:
                reservation.status = "RELEASED"
                reservation.released_at = now
                reservation.reserved_stop_risk = 0.0
                reservation.reserved_margin = 0.0
                reservation.reserved_gross_units = 0.0
                reservation.reserved_net_units = 0.0

        # Durable outbox event recording
        await OutboxService.record_event(
            session=session,
            event_type=f"lifecycle.{to_state.lower()}",
            stream_id=f"lifecycle:{record.symbol}",
            payload={
                "lifecycle_id": record.id,
                "decision_id": record.decision_id,
                "symbol": record.symbol,
                "direction": record.direction,
                "from_state": from_state,
                "to_state": to_state,
                "price": price,
                "reason": reason,
                "resolution_method": method,
                "version": record.version,
                "terminal_at": observation_time.isoformat(),
            },
            correlation_id=record.decision_id,
            source="LOCAL_SIMULATION",
            source_type="SIMULATION_ENGINE",
            occurred_at=observation_time,
        )

        await session.flush()
        return record

    @classmethod
    def reconstruct_state_from_events(cls, events: List[SignalLifecycleEvent]) -> str:
        """
        Deterministically reconstructs authoritative lifecycle state from its immutable
        event history. Ignores duplicates and enforces terminal state finality.
        """
        sorted_events = sorted(events, key=lambda e: e.created_at)
        current_state = LifecycleState.PENDING.value
        seen_keys = set()

        for ev in sorted_events:
            if ev.idempotency_key in seen_keys:
                continue
            seen_keys.add(ev.idempotency_key)

            if current_state in (
                LifecycleState.HIT_TP.value,
                LifecycleState.HIT_SL.value,
                LifecycleState.EXPIRED.value,
                LifecycleState.CANCELLED.value,
            ):
                continue

            if ev.to_state:
                current_state = ev.to_state

        return current_state
