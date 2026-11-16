"""
Phase 5 Milestone 4: Position-State Sequencing & Valuation Snapshot Service.
Provides causal watermark tracking, reproducible valuation proof bundles,
and executable Bid/Ask mark-to-market valuation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.execution import Order, Position, RiskReservation
from backend.app.models.ledger import AccountLedgerHead
from backend.app.models.risk_state import (
    AccountPositionHead,
    AccountSnapshot,
)
from backend.app.quant.risk.ledger_service import AccountLedgerService


class ValuationFeedError(Exception):
    """Raised when quote or FX feeds fail causality, staleness, or sanity checks."""
    pass


def validate_quote(
    bid: float,
    ask: float,
    quote_timestamp: datetime,
    valuation_timestamp: datetime,
    max_staleness_seconds: float = 5.0,
) -> None:
    """Validates quote causality, non-staleness, and positive bid-ask spread."""
    if bid <= 0.0 or ask <= 0.0:
        raise ValuationFeedError(f"Non-positive quote prices: bid={bid}, ask={ask}")
    if bid >= ask:
        raise ValuationFeedError(f"Crossed or inverted quote: bid={bid} >= ask={ask}")

    # Ensure UTC timezone awareness
    if quote_timestamp.tzinfo is None:
        q_utc = quote_timestamp.replace(tzinfo=timezone.utc)
    else:
        q_utc = quote_timestamp.astimezone(timezone.utc)

    if valuation_timestamp.tzinfo is None:
        v_utc = valuation_timestamp.replace(tzinfo=timezone.utc)
    else:
        v_utc = valuation_timestamp.astimezone(timezone.utc)

    if q_utc > v_utc:
        raise ValuationFeedError(
            f"Non-causal future quote: quote_ts={q_utc.isoformat()} > val_ts={v_utc.isoformat()}"
        )

    staleness = (v_utc - q_utc).total_seconds()
    if staleness > max_staleness_seconds:
        raise ValuationFeedError(
            f"Stale market quote: age={staleness:.2f}s exceeds limit {max_staleness_seconds:.2f}s"
        )


def validate_fx_rate(
    rate: float,
    fx_timestamp: datetime,
    valuation_timestamp: datetime,
    max_staleness_seconds: float = 60.0,
) -> None:
    """Validates FX rate causality, non-staleness, and positivity."""
    if rate <= 0.0:
        raise ValuationFeedError(f"Non-positive FX rate: {rate}")

    if fx_timestamp.tzinfo is None:
        f_utc = fx_timestamp.replace(tzinfo=timezone.utc)
    else:
        f_utc = fx_timestamp.astimezone(timezone.utc)

    if valuation_timestamp.tzinfo is None:
        v_utc = valuation_timestamp.replace(tzinfo=timezone.utc)
    else:
        v_utc = valuation_timestamp.astimezone(timezone.utc)

    if f_utc > v_utc:
        raise ValuationFeedError(
            f"Non-causal future FX rate: fx_ts={f_utc.isoformat()} > val_ts={v_utc.isoformat()}"
        )

    staleness = (v_utc - f_utc).total_seconds()
    if staleness > max_staleness_seconds:
        raise ValuationFeedError(
            f"Stale FX rate: age={staleness:.2f}s exceeds limit {max_staleness_seconds:.2f}s"
        )


def compute_bundle_id(
    account_id: str,
    portfolio_id: str,
    w_ledger: int,
    w_pos: int,
    val_ts: datetime,
    quote_symbol: str,
    bid: float,
    ask: float,
) -> str:
    """Computes deterministic digest for snapshot reproducibility."""
    payload = f"{account_id}|{portfolio_id}|{w_ledger}|{w_pos}|{val_ts.isoformat()}|{quote_symbol}|{bid:.5f}|{ask:.5f}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ValuationSnapshotService:
    """Service generating causal point-in-time valuation cuts."""

    @staticmethod
    async def advance_position_sequence(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
    ) -> int:
        """
        Atomically advances the account-wide position sequence under row lock.
        Called whenever any position or fill tranche changes state.
        """
        stmt = (
            select(AccountPositionHead)
            .where(AccountPositionHead.account_id == account_id)
            .with_for_update()
        )
        head = (await session.execute(stmt)).scalar_one_or_none()
        now_utc = datetime.now(timezone.utc)

        if not head:
            head = AccountPositionHead(
                account_id=account_id,
                portfolio_id=portfolio_id,
                last_position_sequence=1,
                updated_at=now_utc,
            )
            session.add(head)
            await session.flush()
            return 1

        head.last_position_sequence += 1
        head.updated_at = now_utc
        await session.flush()
        return head.last_position_sequence

    @staticmethod
    async def capture_valuation_snapshot(
        session: AsyncSession,
        account_id: str,
        portfolio_id: str,
        quote_symbol: str,
        quote_bid: float,
        quote_ask: float,
        quote_timestamp: datetime,
        quote_source_seq: Optional[int] = None,
        fx_pair: str = "USDUSD",
        fx_rate: float = 1.0,
        fx_timestamp: Optional[datetime] = None,
        fx_source_seq: Optional[int] = None,
        valuation_timestamp: Optional[datetime] = None,
        max_quote_staleness_seconds: float = 5.0,
        max_fx_staleness_seconds: float = 60.0,
        contract_size: float = 100.0,
        initial_margin_rate: float = 0.05,
    ) -> AccountSnapshot:
        """
        Captures an immutable valuation snapshot with complete causal proof bundle.
        """
        val_ts = valuation_timestamp or datetime.now(timezone.utc)
        fx_ts = fx_timestamp or val_ts

        # 1. Validate Feeds
        validate_quote(
            bid=quote_bid,
            ask=quote_ask,
            quote_timestamp=quote_timestamp,
            valuation_timestamp=val_ts,
            max_staleness_seconds=max_quote_staleness_seconds,
        )
        validate_fx_rate(
            rate=fx_rate,
            fx_timestamp=fx_ts,
            valuation_timestamp=val_ts,
            max_staleness_seconds=max_fx_staleness_seconds,
        )

        # 2. Read Causal Watermarks
        ledger_head_stmt = select(AccountLedgerHead).where(
            AccountLedgerHead.account_id == account_id
        )
        ledger_head = (await session.execute(ledger_head_stmt)).scalar_one_or_none()
        w_ledger = ledger_head.last_sequence_number if ledger_head else 0

        pos_head_stmt = select(AccountPositionHead).where(
            AccountPositionHead.account_id == account_id
        )
        pos_head = (await session.execute(pos_head_stmt)).scalar_one_or_none()
        w_pos = pos_head.last_position_sequence if pos_head else 0

        # 3. Derive Settled Cash Balance
        settled_balance = await AccountLedgerService.get_settled_balance(
            session=session,
            account_id=account_id,
            portfolio_id=portfolio_id,
        )

        # 4. Read Open Positions and Compute Mark-to-Market uPnL
        pos_stmt = select(Position).where(
            Position.account_id == account_id,
            Position.portfolio_id == portfolio_id,
            Position.status.in_(["OPEN", "PARTIALLY_CLOSED"]),
        )
        positions = (await session.execute(pos_stmt)).scalars().all()

        unrealized_pnl = 0.0
        committed_heat = 0.0
        margin_used = 0.0
        gross_units = 0.0
        net_units = 0.0

        for pos in positions:
            rem_vol = float(pos.remaining_volume)
            entry_px = float(pos.volume_weighted_entry_price)
            pos_units = rem_vol * contract_size

            # Mark-to-market using counter-party executable price
            if pos.side.upper() == "BUY":
                pnl = (quote_bid - entry_px) * pos_units * fx_rate
                net_units += pos_units
            else:
                pnl = (entry_px - quote_ask) * pos_units * fx_rate
                net_units -= pos_units

            unrealized_pnl += pnl
            committed_heat += float(pos.total_committed_risk)
            gross_units += pos_units

            # Margin requirement
            pos_margin = pos_units * entry_px * initial_margin_rate * fx_rate
            margin_used += pos_margin

        # 5. Add Pending Order Reservations
        res_stmt = select(RiskReservation).where(
            RiskReservation.account_id == account_id,
            RiskReservation.portfolio_id == portfolio_id,
            RiskReservation.status == "ACTIVE",
        )
        active_reservations = (await session.execute(res_stmt)).scalars().all()

        for res in active_reservations:
            committed_heat += float(res.reserved_stop_risk)
            margin_used += float(res.reserved_margin)
            gross_units += float(res.reserved_gross_units)
            net_units += float(res.reserved_net_units)

        # 6. Total Equity and Drawdown
        total_equity = settled_balance + unrealized_pnl

        # Query previous peak equity
        peak_stmt = select(func.max(AccountSnapshot.peak_equity)).where(
            AccountSnapshot.account_id == account_id,
            AccountSnapshot.portfolio_id == portfolio_id,
        )
        prev_peak = (await session.execute(peak_stmt)).scalar()
        peak_equity = max(float(prev_peak or 0.0), total_equity)

        if peak_equity > 0.0:
            current_drawdown = max(0.0, (peak_equity - total_equity) / peak_equity)
        else:
            current_drawdown = 0.0

        # Portfolio heat fraction
        heat_fraction = (committed_heat / total_equity) if total_equity > 0.0 else 1.0

        # Available margin and headroom (50% max allocation ceiling)
        max_margin_budget = total_equity * 0.50
        margin_headroom = max(0.0, max_margin_budget - margin_used)
        available_margin = max(0.0, total_equity - margin_used)

        # Snapshot sequence allocation
        seq_stmt = select(func.count(AccountSnapshot.id)).where(
            AccountSnapshot.account_id == account_id
        )
        snap_count = (await session.execute(seq_stmt)).scalar() or 0
        snapshot_seq = snap_count + 1

        bundle_id = compute_bundle_id(
            account_id=account_id,
            portfolio_id=portfolio_id,
            w_ledger=w_ledger,
            w_pos=w_pos,
            val_ts=val_ts,
            quote_symbol=quote_symbol,
            bid=quote_bid,
            ask=quote_ask,
        )

        snapshot = AccountSnapshot(
            id=str(uuid.uuid4()),
            account_id=account_id,
            portfolio_id=portfolio_id,
            snapshot_sequence=snapshot_seq,
            valuation_timestamp=val_ts,
            bundle_id=bundle_id,
            settled_balance=round(settled_balance, 4),
            unrealized_pnl=round(unrealized_pnl, 4),
            total_equity=round(total_equity, 4),
            peak_equity=round(peak_equity, 4),
            current_drawdown_fraction=round(current_drawdown, 6),
            committed_portfolio_heat=round(committed_heat, 4),
            portfolio_heat_fraction=round(heat_fraction, 6),
            total_margin_used=round(margin_used, 4),
            available_margin=round(available_margin, 4),
            margin_headroom=round(margin_headroom, 4),
            gross_exposure_units=round(gross_units, 4),
            net_exposure_units=round(net_units, 4),
            open_positions_count=len(positions),
            pending_orders_count=len(active_reservations),
            quote_symbol=quote_symbol,
            quote_bid=quote_bid,
            quote_ask=quote_ask,
            quote_timestamp=quote_timestamp,
            quote_source_sequence=quote_source_seq,
            fx_pair=fx_pair,
            fx_rate=fx_rate,
            fx_timestamp=fx_ts,
            fx_source_sequence=fx_source_seq,
            ledger_sequence_watermark=w_ledger,
            position_sequence_watermark=w_pos,
            created_at=datetime.now(timezone.utc),
        )
        session.add(snapshot)
        await session.flush()
        return snapshot
