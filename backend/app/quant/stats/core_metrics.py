"""
Phase 15.4.2: Core Performance Metrics Module.

Computes trade-level performance indicators:
- Trade counts and distribution (wins, losses, breakevens, win rate).
- Payout ratios (avg win, avg loss, win/loss payout ratio).
- Gross and net PnL.
- Expectancy per trade.
- Profit factor with explicit unbounded handling.
- Maximum drawdown and drawdown duration (in trades and seconds).
- Recovery factor.
- Maximum and current streaks (consecutive wins and losses).
"""

from typing import List, Optional, Tuple, Dict, Any
import numpy as np

from backend.app.quant.stats.schemas import CorePerformanceMetrics


def resolve_profit_factor(
    gross_profit: float,
    gross_loss: float,
    total_trades: int,
) -> Tuple[Optional[float], str]:
    """
    Computes finite profit factor and status, resolving edge cases deterministically.
    Unbounded profit factor (zero losses with positive gains) returns None for strict RFC 8259 JSON compliance.
    """
    if total_trades == 0:
        return 0.0, "NO_TRADES"
    if gross_loss > 0.0:
        return round(float(gross_profit / gross_loss), 4), "DEFINED"
    if gross_profit > 0.0:
        return None, "UNBOUNDED_NO_LOSSES"
    return 0.0, "ZERO_GROSS_PROFIT_AND_LOSS"


def compute_streaks(pnls: np.ndarray) -> Tuple[int, int, int]:
    """
    Calculates maximum consecutive wins, maximum consecutive losses, and current streak.
    Current streak is signed (+k for k consecutive wins, -k for k consecutive losses, 0 for none/flat).
    """
    if len(pnls) == 0:
        return 0, 0, 0

    max_wins = 0
    max_losses = 0
    curr_wins = 0
    curr_losses = 0

    for p in pnls:
        if p > 0:
            curr_wins += 1
            curr_losses = 0
            if curr_wins > max_wins:
                max_wins = curr_wins
        elif p < 0:
            curr_losses += 1
            curr_wins = 0
            if curr_losses > max_losses:
                max_losses = curr_losses
        else:
            # Breakeven resets directional run
            curr_wins = 0
            curr_losses = 0

    # Determine current streak from the tail
    current_streak = 0
    for p in reversed(pnls):
        if p > 0:
            if current_streak >= 0:
                current_streak += 1
            else:
                break
        elif p < 0:
            if current_streak <= 0:
                current_streak -= 1
            else:
                break
        else:
            break

    return max_wins, max_losses, current_streak


def compute_drawdown_metrics(
    pnls: np.ndarray,
    initial_capital: float = 100_000.0,
    durations_seconds: Optional[List[float]] = None,
) -> Tuple[float, float, int, float, np.ndarray, np.ndarray]:
    """
    Computes peak-to-valley drawdown curves, maximum drawdown in USD and %,
    and maximum drawdown duration in trades and seconds.

    Returns:
        (max_dd_usd, max_dd_pct, max_dd_duration_trades, max_dd_duration_seconds, drawdowns_usd, drawdowns_pct)
    """
    if len(pnls) == 0:
        return 0.0, 0.0, 0, 0.0, np.array([]), np.array([])

    equity = initial_capital + np.cumsum(pnls)
    running_max = np.maximum.accumulate(np.insert(equity, 0, initial_capital))[1:]
    drawdowns_usd = running_max - equity
    drawdowns_pct = (drawdowns_usd / running_max) * 100.0

    max_dd_usd = float(np.max(drawdowns_usd)) if len(drawdowns_usd) > 0 else 0.0
    max_dd_pct = float(np.max(drawdowns_pct)) if len(drawdowns_pct) > 0 else 0.0

    # Drawdown duration in trades and seconds
    max_dd_duration_trades = 0
    curr_dd_duration_trades = 0

    max_dd_duration_sec = 0.0
    curr_dd_duration_sec = 0.0

    for i, dd in enumerate(drawdowns_usd):
        dur = durations_seconds[i] if durations_seconds and i < len(durations_seconds) else 0.0
        if dd > 1e-8:
            curr_dd_duration_trades += 1
            curr_dd_duration_sec += dur
            if curr_dd_duration_trades > max_dd_duration_trades:
                max_dd_duration_trades = curr_dd_duration_trades
            if curr_dd_duration_sec > max_dd_duration_sec:
                max_dd_duration_sec = curr_dd_duration_sec
        else:
            curr_dd_duration_trades = 0
            curr_dd_duration_sec = 0.0

    return (
        round(max_dd_usd, 2),
        round(max_dd_pct, 4),
        max_dd_duration_trades,
        round(max_dd_duration_sec, 2),
        drawdowns_usd,
        drawdowns_pct,
    )


def compute_core_metrics(
    gross_pnls: List[float],
    net_pnls: Optional[List[Optional[float]]] = None,
    durations_seconds: Optional[List[float]] = None,
    initial_capital: float = 100_000.0,
    is_cost_complete: bool = True,
) -> CorePerformanceMetrics:
    """
    Computes all core performance metrics from trade-level PnL observations.
    If is_cost_complete is False, net PnL and net expectancy are withheld as None.
    """
    N = len(gross_pnls)
    if N == 0:
        return CorePerformanceMetrics(
            total_trades=0,
            winning_trades=0,
            losing_trades=0,
            breakeven_trades=0,
            win_rate=0.0,
            average_win_usd=0.0,
            average_loss_usd=0.0,
            reward_to_risk_ratio=0.0,
            gross_pnl_usd=0.0,
            net_pnl_usd=0.0 if is_cost_complete else None,
            expectancy_per_trade_usd=0.0 if is_cost_complete else None,
            profit_factor=0.0,
            profit_factor_status="NO_TRADES",
            max_drawdown_usd=0.0,
            max_drawdown_pct=0.0,
            max_drawdown_duration_trades=0,
            max_drawdown_duration_seconds=0.0,
            recovery_factor=0.0,
            max_consecutive_wins=0,
            max_consecutive_losses=0,
            current_streak=0,
        )

    # Use net PnL for trading statistics if available and complete; otherwise gross
    gross_arr = np.array(gross_pnls, dtype=np.float64)
    if np.any(np.isnan(gross_arr)) or np.any(np.isinf(gross_arr)):
        raise ValueError("Non-finite values (NaN or Inf) detected in gross PnL array")

    effective_pnls: np.ndarray
    if is_cost_complete and net_pnls is not None and len(net_pnls) == N and all(p is not None for p in net_pnls):
        effective_pnls = np.array(net_pnls, dtype=np.float64)
        if np.any(np.isnan(effective_pnls)) or np.any(np.isinf(effective_pnls)):
            raise ValueError("Non-finite values (NaN or Inf) detected in net PnL array")
        has_net = True
    else:
        effective_pnls = gross_arr
        has_net = False

    wins = effective_pnls[effective_pnls > 0]
    losses = effective_pnls[effective_pnls < 0]
    breakevens = effective_pnls[effective_pnls == 0.0]

    n_wins = len(wins)
    n_losses = len(losses)
    n_be = len(breakevens)
    win_rate = float(n_wins / N)

    gross_profit = float(np.sum(wins)) if n_wins > 0 else 0.0
    gross_loss = float(abs(np.sum(losses))) if n_losses > 0 else 0.0

    avg_win = float(np.mean(wins)) if n_wins > 0 else 0.0
    avg_loss = float(abs(np.mean(losses))) if n_losses > 0 else 0.0
    reward_to_risk = round(avg_win / avg_loss, 4) if avg_loss > 0 else (round(avg_win, 4) if avg_win > 0 else 0.0)

    gross_total = float(np.sum(gross_arr))
    net_total: Optional[float] = float(np.sum(effective_pnls)) if (is_cost_complete and has_net) else None
    expectancy: Optional[float] = float(np.mean(effective_pnls)) if (is_cost_complete and has_net) else None

    # Profit Factor
    profit_factor, pf_status = resolve_profit_factor(gross_profit, gross_loss, N)

    # Drawdown
    max_dd_usd, max_dd_pct, max_dd_trades, max_dd_sec, _, _ = compute_drawdown_metrics(
        pnls=effective_pnls,
        initial_capital=initial_capital,
        durations_seconds=durations_seconds,
    )

    # Recovery Factor
    recovery_factor: Optional[float]
    if net_total is not None:
        if max_dd_usd > 1e-8:
            recovery_factor = round(net_total / max_dd_usd, 4)
        elif net_total > 0:
            recovery_factor = None  # Unbounded: gains with 0 drawdown
        else:
            recovery_factor = 0.0
    else:
        recovery_factor = None

    # Streaks
    max_wins, max_losses, current_streak = compute_streaks(effective_pnls)

    return CorePerformanceMetrics(
        total_trades=N,
        winning_trades=n_wins,
        losing_trades=n_losses,
        breakeven_trades=n_be,
        win_rate=round(win_rate, 4),
        average_win_usd=round(avg_win, 2),
        average_loss_usd=round(avg_loss, 2),
        reward_to_risk_ratio=reward_to_risk,
        gross_pnl_usd=round(gross_total, 2),
        net_pnl_usd=round(net_total, 2) if net_total is not None else None,
        expectancy_per_trade_usd=round(expectancy, 4) if expectancy is not None else None,
        profit_factor=profit_factor,
        profit_factor_status=pf_status,
        max_drawdown_usd=max_dd_usd,
        max_drawdown_pct=max_dd_pct,
        max_drawdown_duration_trades=max_dd_trades,
        max_drawdown_duration_seconds=max_dd_sec,
        recovery_factor=recovery_factor,
        max_consecutive_wins=max_wins,
        max_consecutive_losses=max_losses,
        current_streak=current_streak,
    )
