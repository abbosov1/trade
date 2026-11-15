"""
Quantitative Performance and Risk Metrics for Institutional Backtesting.

Computes comprehensive hedge-fund grade performance statistics:
- Profit Factor, Win Rate, Expected Payoff
- Peak-to-Valley Drawdown and Maximum Drawdown Duration
- Annualized Sharpe Ratio, Sortino Ratio, Calmar Ratio
- Gross and Net Returns with exact friction accounting
"""

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional
import numpy as np


@dataclass
class PerformanceMetrics:
    """Comprehensive performance and risk statistics for a backtest run."""
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    gross_profit_usd: float
    gross_loss_usd: float
    net_profit_usd: float
    profit_factor: float
    expected_payoff_usd: float
    average_win_usd: float
    average_loss_usd: float
    win_loss_payout_ratio: float
    max_drawdown_usd: float
    max_drawdown_pct: float
    max_drawdown_duration_bars: int
    max_drawdown_duration_trades: int = 0
    annualized_sharpe_ratio: float = 0.0
    annualized_sortino_ratio: float = 0.0
    calmar_ratio: float = 0.0
    market_exposure_pct: float = 0.0
    total_commission_usd: float = 0.0
    total_slippage_usd: float = 0.0
    total_friction_usd: float = 0.0
    exit_reason_counts: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def calculate_performance_metrics(
    net_pnls: List[float],
    durations_bars: Optional[List[int]] = None,
    total_bars: int = 1,
    commissions: Optional[List[float]] = None,
    slippages: Optional[List[float]] = None,
    initial_capital: float = 100_000.0,
    annual_trading_days: int = 252,
    bars_per_day: int = 288,  # M5 bars per 24h
    exit_reasons: Optional[List[str]] = None,
) -> PerformanceMetrics:
    """
    Calculate institutional performance and risk statistics from a sequence of trade returns.

    Args:
        net_pnls: Realized net PnL in USD for each executed trade.
        durations_bars: Holding duration in M5 bars for each trade.
        total_bars: Total chronological observations in the evaluation period.
        commissions: Commission in USD per trade.
        slippages: Slippage in USD per trade.
        initial_capital: Notional starting account capital in USD.
        annual_trading_days: Assumed trading days per calendar year (default 252).
        bars_per_day: Decision bars per day (288 for 5-minute bars).
        exit_reasons: Optional list of trade exit reason strings.
    """
    N = len(net_pnls)
    if N == 0:
        return PerformanceMetrics(
            total_trades=0,
            winning_trades=0,
            losing_trades=0,
            win_rate=0.0,
            gross_profit_usd=0.0,
            gross_loss_usd=0.0,
            net_profit_usd=0.0,
            profit_factor=0.0,
            expected_payoff_usd=0.0,
            average_win_usd=0.0,
            average_loss_usd=0.0,
            win_loss_payout_ratio=0.0,
            max_drawdown_usd=0.0,
            max_drawdown_pct=0.0,
            max_drawdown_duration_bars=0,
            max_drawdown_duration_trades=0,
            annualized_sharpe_ratio=0.0,
            annualized_sortino_ratio=0.0,
            calmar_ratio=0.0,
            market_exposure_pct=0.0,
            total_commission_usd=0.0,
            total_slippage_usd=0.0,
            total_friction_usd=0.0,
            exit_reason_counts={},
        )

    pnls = np.array(net_pnls, dtype=np.float64)
    wins = pnls[pnls > 0]
    losses = pnls[pnls < 0]

    n_wins = len(wins)
    n_losses = len(losses)
    win_rate = float(n_wins / N)

    gross_profit = float(np.sum(wins)) if n_wins > 0 else 0.0
    gross_loss = float(abs(np.sum(losses))) if n_losses > 0 else 0.0
    net_profit = float(np.sum(pnls))

    # Profit factor: handle zero loss gracefully
    if gross_loss > 0.0:
        profit_factor = round(gross_profit / gross_loss, 4)
    else:
        profit_factor = round(gross_profit, 4) if gross_profit > 0 else 1.0

    avg_win = float(np.mean(wins)) if n_wins > 0 else 0.0
    avg_loss = float(abs(np.mean(losses))) if n_losses > 0 else 0.0
    expected_payoff = float(np.mean(pnls))

    payout_ratio = round(avg_win / avg_loss, 4) if avg_loss > 0 else (avg_win if avg_win > 0 else 0.0)

    # Equity curve and Drawdown calculation
    equity_curve = initial_capital + np.cumsum(pnls)
    running_max = np.maximum.accumulate(np.insert(equity_curve, 0, initial_capital))
    drawdowns_usd = running_max[1:] - equity_curve
    drawdowns_pct = drawdowns_usd / running_max[1:]

    max_dd_usd = float(np.max(drawdowns_usd)) if len(drawdowns_usd) > 0 else 0.0
    max_dd_pct = float(np.max(drawdowns_pct)) * 100.0 if len(drawdowns_pct) > 0 else 0.0

    # Drawdown duration in bars
    max_dd_duration = 0
    current_dd_duration = 0
    for dd in drawdowns_usd:
        if dd > 0:
            current_dd_duration += 1
            if current_dd_duration > max_dd_duration:
                max_dd_duration = current_dd_duration
        else:
            current_dd_duration = 0

    # Annualized Sharpe and Sortino Ratios (per-trade scaled to annual frequency)
    trades_per_year = (N / max(1, total_bars)) * (annual_trading_days * bars_per_day)
    annualization_factor = np.sqrt(max(1.0, trades_per_year))

    mean_pnl = np.mean(pnls)
    std_pnl = np.std(pnls, ddof=1) if N > 1 else 0.0

    if std_pnl > 1e-8:
        sharpe = float((mean_pnl / std_pnl) * annualization_factor)
    else:
        sharpe = 0.0

    # Downside deviation for Sortino (target return = 0)
    downside_pnls = pnls[pnls < 0]
    if len(downside_pnls) > 1:
        downside_std = np.sqrt(np.sum(downside_pnls ** 2) / N)
        sortino = float((mean_pnl / downside_std) * annualization_factor) if downside_std > 1e-8 else 0.0
    else:
        sortino = sharpe

    # Calmar ratio (Annualized return / Max drawdown pct)
    years = total_bars / (annual_trading_days * bars_per_day)
    if years > 0 and max_dd_pct > 0:
        annualized_return_pct = ((net_profit / initial_capital) / years) * 100.0
        calmar = round(annualized_return_pct / max_dd_pct, 4)
    else:
        calmar = 0.0

    # Exposure: % of total evaluation bars spent in an active position
    if durations_bars and total_bars > 0:
        exposure_bars = sum(durations_bars)
        exposure_pct = round(min(100.0, (exposure_bars / total_bars) * 100.0), 2)
    else:
        exposure_pct = 0.0

    total_comm = float(np.sum(commissions)) if commissions else 0.0
    total_slip = float(np.sum(slippages)) if slippages else 0.0

    # Calculate exit reason distribution
    reason_counts: Dict[str, int] = {}
    if exit_reasons:
        for r in exit_reasons:
            reason_counts[r] = reason_counts.get(r, 0) + 1

    return PerformanceMetrics(
        total_trades=N,
        winning_trades=n_wins,
        losing_trades=n_losses,
        win_rate=round(win_rate, 4),
        gross_profit_usd=round(gross_profit, 2),
        gross_loss_usd=round(gross_loss, 2),
        net_profit_usd=round(net_profit, 2),
        profit_factor=profit_factor,
        expected_payoff_usd=round(expected_payoff, 2),
        average_win_usd=round(avg_win, 2),
        average_loss_usd=round(avg_loss, 2),
        win_loss_payout_ratio=payout_ratio,
        max_drawdown_usd=round(max_dd_usd, 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        max_drawdown_duration_bars=max_dd_duration,
        max_drawdown_duration_trades=max_dd_duration,
        annualized_sharpe_ratio=round(sharpe, 4),
        annualized_sortino_ratio=round(sortino, 4),
        calmar_ratio=calmar,
        market_exposure_pct=exposure_pct,
        total_commission_usd=round(total_comm, 2),
        total_slippage_usd=round(total_slip, 2),
        total_friction_usd=round(total_comm + total_slip, 2),
        exit_reason_counts=reason_counts,
    )
