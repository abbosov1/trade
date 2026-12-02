"""
Phase 15.4.2: Visualization Integration & Schema Generator Module.

Builds standardized, strictly auditable data structures for charting and UI consumption:
- Multi-layer Equity Curves (Gross, Spread-adj, Comm-adj, Slip-adj, Financing-adj, Net).
- Drawdown Curves (USD and %).
- Return and PnL Distributions (Histograms and Quantiles).
- Rolling Performance Trajectories (Rolling Sharpe, Win Rate, Drawdown).
- Comprehensive Confidence Interval Comparisons (HAC, Bootstrap, Wilson, Student-t).
- Win/Loss Breakdown Summaries.

Crucial Guarantee: Zero manufactured data. All visualization payloads derive deterministically
from observed trade execution logs and authentic cost decompositions.
"""

from typing import List, Dict, Any, Optional
import numpy as np

from backend.app.quant.stats.schemas import (
    ConfidenceIntervalReport,
    DistributionHistogram,
    DrawdownPoint,
    EquityCurvePoint,
    RollingPerformancePoint,
    TradeRecord,
    VisualizationDataPackage,
)


def build_equity_curve(
    trades: List[TradeRecord],
    initial_capital: float = 100_000.0,
    is_cost_complete: bool = True,
) -> List[Dict[str, Any]]:
    """
    Constructs multi-layer cumulative equity trajectories across all execution cost dimensions.
    """
    if len(trades) == 0:
        return [{
            "index": 0,
            "timestamp_utc": None,
            "gross_equity_usd": round(initial_capital, 2),
            "spread_adjusted_equity_usd": round(initial_capital, 2),
            "commission_adjusted_equity_usd": round(initial_capital, 2),
            "slippage_adjusted_equity_usd": round(initial_capital, 2),
            "financing_adjusted_equity_usd": round(initial_capital, 2) if is_cost_complete else None,
            "net_equity_usd": round(initial_capital, 2) if is_cost_complete else None,
        }]

    points: List[Dict[str, Any]] = []

    # Genesis point
    first_time = trades[0].entry_time_utc.isoformat() if trades[0].entry_time_utc else None
    points.append({
        "index": 0,
        "timestamp_utc": first_time,
        "gross_equity_usd": round(initial_capital, 2),
        "spread_adjusted_equity_usd": round(initial_capital, 2),
        "commission_adjusted_equity_usd": round(initial_capital, 2),
        "slippage_adjusted_equity_usd": round(initial_capital, 2),
        "financing_adjusted_equity_usd": round(initial_capital, 2) if is_cost_complete else None,
        "net_equity_usd": round(initial_capital, 2) if is_cost_complete else None,
    })

    cum_gross = initial_capital
    cum_spread_adj = initial_capital
    cum_comm_adj = initial_capital
    cum_slip_adj = initial_capital
    cum_financing_adj = initial_capital
    cum_net = initial_capital

    for i, t in enumerate(trades, start=1):
        mid_to_mid = t.gross_pnl_usd + t.spread_cost_usd
        cum_gross += mid_to_mid

        spread_adj = mid_to_mid - t.spread_cost_usd
        cum_spread_adj += spread_adj

        comm_adj = spread_adj - t.commission_usd
        cum_comm_adj += comm_adj

        slip_adj = comm_adj - t.slippage_usd
        cum_slip_adj += slip_adj

        if is_cost_complete and t.financing_cost_usd is not None and t.net_pnl_usd is not None:
            fin_adj = slip_adj - t.financing_cost_usd
            cum_financing_adj += fin_adj
            cum_net += t.net_pnl_usd
            fin_val: Optional[float] = round(cum_financing_adj, 2)
            net_val: Optional[float] = round(cum_net, 2)
        else:
            fin_val = None
            net_val = None

        ts = t.exit_time_utc.isoformat() if t.exit_time_utc else None
        points.append({
            "index": i,
            "timestamp_utc": ts,
            "gross_equity_usd": round(cum_gross, 2),
            "spread_adjusted_equity_usd": round(cum_spread_adj, 2),
            "commission_adjusted_equity_usd": round(cum_comm_adj, 2),
            "slippage_adjusted_equity_usd": round(cum_slip_adj, 2),
            "financing_adjusted_equity_usd": fin_val,
            "net_equity_usd": net_val,
        })

    return points


def build_drawdown_curve(
    pnls: np.ndarray,
    initial_capital: float = 100_000.0,
    timestamps: Optional[List[Optional[str]]] = None,
) -> List[Dict[str, Any]]:
    """
    Constructs drawdown trajectory curve in USD and percentage terms.
    """
    if len(pnls) == 0:
        return []

    equity = initial_capital + np.cumsum(pnls)
    running_max = np.maximum.accumulate(np.insert(equity, 0, initial_capital))[1:]
    dd_usd = running_max - equity
    dd_pct = (dd_usd / running_max) * 100.0

    points: List[Dict[str, Any]] = []
    for i in range(len(pnls)):
        ts = timestamps[i] if timestamps and i < len(timestamps) else None
        points.append({
            "index": i + 1,
            "timestamp_utc": ts,
            "drawdown_usd": round(float(dd_usd[i]), 2),
            "drawdown_pct": round(float(dd_pct[i]), 4),
            "peak_equity_usd": round(float(running_max[i]), 2),
        })
    return points


def build_distribution_histogram(
    series: np.ndarray,
    num_bins: int = 30,
) -> Dict[str, Any]:
    """
    Computes histogram bins, counts, bin centers, and normalized empirical densities.
    """
    if len(series) == 0:
        return {
            "bin_edges": [],
            "counts": [],
            "densities": [],
            "bin_centers": [],
        }

    # If all values identical (zero variance), create tight single bin
    s_min = float(np.min(series))
    s_max = float(np.max(series))
    if abs(s_max - s_min) < 1e-8:
        return {
            "bin_edges": [round(s_min - 0.5, 4), round(s_min + 0.5, 4)],
            "counts": [len(series)],
            "densities": [1.0],
            "bin_centers": [round(s_min, 4)],
        }

    counts, edges = np.histogram(series, bins=num_bins, density=False)
    densities, _ = np.histogram(series, bins=num_bins, density=True)
    centers = (edges[:-1] + edges[1:]) / 2.0

    return {
        "bin_edges": [round(float(e), 4) for e in edges],
        "counts": [int(c) for c in counts],
        "densities": [round(float(d), 6) for d in densities],
        "bin_centers": [round(float(c), 4) for c in centers],
    }


def build_rolling_performance(
    pnls: np.ndarray,
    timestamps: Optional[List[Optional[str]]] = None,
    window_size: int = 30,
) -> List[Dict[str, Any]]:
    """
    Computes rolling window performance (Rolling Win Rate, Rolling Sharpe, Rolling Drawdown).
    """
    N = len(pnls)
    if N < window_size or window_size < 5:
        return []

    points: List[Dict[str, Any]] = []
    for i in range(window_size, N + 1):
        window = pnls[i - window_size: i]
        wr = float(np.mean(window > 0))

        m = float(np.mean(window))
        s = float(np.std(window, ddof=1))
        rolling_sharpe = (m / s) if s > 1e-8 else 0.0

        # Window local drawdown
        eq = np.cumsum(window)
        rmax = np.maximum.accumulate(eq)
        max_dd = float(np.max(rmax - eq)) if len(eq) > 0 else 0.0

        ts = timestamps[i - 1] if timestamps and i - 1 < len(timestamps) else None
        points.append({
            "index": i,
            "timestamp_utc": ts,
            "rolling_win_rate": round(wr, 4),
            "rolling_sharpe": round(rolling_sharpe, 4),
            "rolling_max_drawdown_usd": round(max_dd, 2),
        })

    return points


def build_win_loss_summary(trades: List[TradeRecord]) -> Dict[str, Any]:
    """
    Aggregates win/loss count, monetary sums, and quantile breakdown.
    """
    if len(trades) == 0:
        return {
            "wins_count": 0,
            "losses_count": 0,
            "breakeven_count": 0,
            "win_pnls_usd": {},
            "loss_pnls_usd": {},
        }

    pnls = np.array([t.net_pnl_usd if t.net_pnl_usd is not None else t.gross_pnl_usd for t in trades])
    wins = pnls[pnls > 0]
    losses = pnls[pnls < 0]
    be = pnls[pnls == 0]

    win_quantiles = {}
    if len(wins) > 0:
        for q in [25, 50, 75, 90]:
            win_quantiles[f"p{q}"] = round(float(np.percentile(wins, q)), 2)

    loss_quantiles = {}
    if len(losses) > 0:
        for q in [25, 50, 75, 90]:
            loss_quantiles[f"p{q}"] = round(float(np.percentile(losses, q)), 2)

    return {
        "wins_count": len(wins),
        "losses_count": len(losses),
        "breakeven_count": len(be),
        "total_win_pnl_usd": round(float(np.sum(wins)), 2) if len(wins) > 0 else 0.0,
        "total_loss_pnl_usd": round(float(np.sum(losses)), 2) if len(losses) > 0 else 0.0,
        "win_quantiles_usd": win_quantiles,
        "loss_quantiles_usd": loss_quantiles,
    }
