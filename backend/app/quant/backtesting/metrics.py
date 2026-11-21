"""
Quantitative Performance and Risk Metrics for Institutional Backtesting.

Computes comprehensive hedge-fund grade performance statistics:
- Profit Factor, Win Rate, Expected Payoff
- Peak-to-Valley Drawdown and Maximum Drawdown Duration
- Annualized Sharpe Ratio, Sortino Ratio, Calmar Ratio
- Gross and Net Returns with exact friction accounting
- Statistical reliability diagnostics (Wilson score CIs, Student's t test, sample-size warnings)

Methodological & Semantic Disclosures:
1. Sharpe Metrics:
   - 'trade_sharpe_ratio': Unannualized per-trade net dollar PnL signal-to-noise ratio (mean / std)
     for a standardized 1.0 troy ounce position. It is a dimensionless trade-level efficiency metric.
   - 'annualized_sharpe_ratio': Trade-frequency-scaled annualized proxy:
     S_ann = S_trade * sqrt(trades_per_year).
     This is NOT a conventional calendar-period (daily/monthly) portfolio-return Sharpe ratio.
     Trade holding periods vary across observations (e.g. 5m to 80m); annualizing by trade velocity
     compounds trade-arrival rate variance, autocorrelation, and regime shifts.
   - 'trade_sharpe_stderr': Lo (2002) asymptotic standard error for trade returns under i.i.d. normality.
     Reported only when N >= 10 trades.
2. Profit Factor:
   - Ordinary finite profit factor is gross_profit / gross_loss.
   - Unbounded profit factor (gross_profit > 0 and gross_loss == 0) is represented in Python as None
     (and 'profit_factor_status': 'UNBOUNDED_NO_LOSSES'), serializing strictly to 'null' in RFC 8259 JSON.
     Literal Infinity and NaN are strictly avoided across all API serialization paths.
3. Degenerate Zero-Variance Inference:
   - When sample variance is zero (std <= 1e-8 for N >= 2, e.g. all trades identical), Student's t inference
     is mathematically undefined. Inferential confidence intervals and p-values are set to None, accompanied
     by an explicit 'DEGENERATE_ZERO_VARIANCE' diagnostic warning.
"""

from dataclasses import asdict, dataclass, field
import math
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import scipy.stats as stats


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
    profit_factor: Optional[float]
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

    # --- Phase 12.7 Statistical Reliability & Uncertainty Diagnostics ---
    zero_pnl_trades: int = 0
    is_low_sample: bool = True
    low_sample_threshold: int = 30
    win_rate_ci_lower: Optional[float] = None
    win_rate_ci_upper: Optional[float] = None
    win_rate_ci_level: float = 0.95
    mean_pnl_usd: float = 0.0
    std_pnl_usd: Optional[float] = None
    stderr_pnl_usd: Optional[float] = None
    mean_pnl_ci_lower: Optional[float] = None
    mean_pnl_ci_upper: Optional[float] = None
    mean_pnl_ci_level: float = 0.95
    degrees_of_freedom: Optional[int] = None
    t_statistic: Optional[float] = None
    p_value_two_sided: Optional[float] = None
    trade_sharpe_ratio: float = 0.0
    trade_sharpe_stderr: Optional[float] = None
    profit_factor_status: str = "NO_TRADES"
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_wilson_score_interval(
    wins: int,
    total: int,
    confidence: float = 0.95,
) -> Tuple[Optional[float], Optional[float]]:
    """
    Computes Wilson score confidence interval for a binomial proportion.
    Correctly bounded in [0, 1] without artificial certainty for small samples or boundary cases (all wins / all losses).
    Returns (None, None) for total <= 0.
    """
    if total <= 0:
        return None, None
    if wins < 0 or wins > total:
        raise ValueError(f"Invalid wins count {wins} for total {total}")

    z = float(stats.norm.ppf(1.0 - (1.0 - confidence) / 2.0))
    p = float(wins / total)
    z2 = z * z
    n = float(total)

    denom = 1.0 + (z2 / n)
    center = (p + (z2 / (2.0 * n))) / denom
    radicand = (p * (1.0 - p) / n) + (z2 / (4.0 * (n ** 2)))
    half_width = (z * math.sqrt(max(0.0, radicand))) / denom

    lower = max(0.0, center - half_width)
    upper = min(1.0, center + half_width)

    if wins == 0:
        lower = 0.0
    if wins == total:
        upper = 1.0

    return round(lower, 4), round(upper, 4)


def compute_expected_payoff_uncertainty(
    pnls: np.ndarray,
    confidence: float = 0.95,
) -> Dict[str, Any]:
    """
    Computes Student's t distribution diagnostics for trade-level net PnL.
    Handles N=0 and N=1 explicitly without division by zero or fabricated inferences.
    For degenerate zero-variance samples (std <= 1e-8 on N >= 2), confidence intervals, t-statistic,
    and p-value are set to None, as Student's t inference is statistically undefined.
    """
    n = len(pnls)
    if n == 0:
        return {
            "mean": 0.0,
            "std": None,
            "stderr": None,
            "ci_lower": None,
            "ci_upper": None,
            "df": None,
            "t_stat": None,
            "p_value": None,
            "is_degenerate": False,
        }
    if n == 1:
        mean_val = float(pnls[0])
        return {
            "mean": round(mean_val, 4),
            "std": None,
            "stderr": None,
            "ci_lower": None,
            "ci_upper": None,
            "df": None,
            "t_stat": None,
            "p_value": None,
            "is_degenerate": False,
        }

    mean_val = float(np.mean(pnls))
    std_val = float(np.std(pnls, ddof=1))
    df = n - 1
    stderr = float(std_val / math.sqrt(n))

    if std_val > 1e-8:
        t_crit = float(stats.t.ppf(1.0 - (1.0 - confidence) / 2.0, df=df))
        ci_lower = mean_val - (t_crit * stderr)
        ci_upper = mean_val + (t_crit * stderr)
        t_stat = mean_val / stderr
        p_val = float(2.0 * stats.t.sf(abs(t_stat), df=df))
        is_degenerate = False
    else:
        # Degenerate zero-variance sample (all trades identical):
        # Student's t inference is statistically undefined; do not report [mean, mean] as population CI.
        ci_lower = None
        ci_upper = None
        t_stat = None
        p_val = None
        is_degenerate = True

    return {
        "mean": round(mean_val, 4),
        "std": round(std_val, 4),
        "stderr": round(stderr, 4),
        "ci_lower": round(ci_lower, 4) if ci_lower is not None else None,
        "ci_upper": round(ci_upper, 4) if ci_upper is not None else None,
        "df": df,
        "t_stat": round(t_stat, 4) if t_stat is not None else None,
        "p_value": round(p_val, 4) if p_val is not None else None,
        "is_degenerate": is_degenerate,
    }


def compute_trade_sharpe_diagnostics(
    pnls: np.ndarray,
) -> Tuple[float, Optional[float]]:
    """
    Computes unannualized per-trade Sharpe ratio (mean / std) and Lo (2002) asymptotic standard error.
    Standard error requires N >= 10 trades under i.i.d. normality assumptions.
    """
    n = len(pnls)
    if n < 2:
        return 0.0, None

    mean_val = float(np.mean(pnls))
    std_val = float(np.std(pnls, ddof=1))
    if std_val <= 1e-8:
        return 0.0, None

    s_trade = mean_val / std_val
    if n < 10:
        return round(s_trade, 4), None

    # Lo (2002) asymptotic SE for trade returns: SE(S) = sqrt((1 + 0.5 * S^2) / (N - 1))
    stderr = math.sqrt((1.0 + 0.5 * (s_trade ** 2)) / (n - 1))
    return round(s_trade, 4), round(stderr, 4)


def resolve_profit_factor_status(
    gross_profit: float,
    gross_loss: float,
    total_trades: int,
) -> Tuple[Optional[float], str]:
    """
    Resolves profit factor and status, explicitly handling unbounded and zero-loss edge cases.
    Unbounded profit factor (zero gross loss with positive profit) returns None to ensure
    strict RFC 8259 JSON compatibility (null) across all API serializers.
    """
    if total_trades == 0:
        return 0.0, "NO_TRADES"
    if gross_loss > 0.0:
        return round(gross_profit / gross_loss, 4), "DEFINED"
    if gross_profit > 0.0:
        return None, "UNBOUNDED_NO_LOSSES"
    return 0.0, "ZERO_GROSS_PROFIT_AND_LOSS"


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
    low_sample_threshold: int = 30,
    ci_confidence_level: float = 0.95,
) -> PerformanceMetrics:
    """
    Calculate institutional performance, risk, and statistical reliability diagnostics from trade returns.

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
        low_sample_threshold: Configurable trade count threshold triggering informational warning (default 30).
        ci_confidence_level: Confidence level for Wilson score and Student's t intervals (default 0.95).
    """
    N = len(net_pnls)
    if N == 0:
        return PerformanceMetrics(
            total_trades=0,
            winning_trades=0,
            losing_trades=0,
            zero_pnl_trades=0,
            is_low_sample=True,
            low_sample_threshold=low_sample_threshold,
            win_rate=0.0,
            win_rate_ci_lower=None,
            win_rate_ci_upper=None,
            win_rate_ci_level=ci_confidence_level,
            gross_profit_usd=0.0,
            gross_loss_usd=0.0,
            net_profit_usd=0.0,
            profit_factor=0.0,
            profit_factor_status="NO_TRADES",
            expected_payoff_usd=0.0,
            mean_pnl_usd=0.0,
            std_pnl_usd=None,
            stderr_pnl_usd=None,
            mean_pnl_ci_lower=None,
            mean_pnl_ci_upper=None,
            mean_pnl_ci_level=ci_confidence_level,
            degrees_of_freedom=None,
            t_statistic=None,
            p_value_two_sided=None,
            average_win_usd=0.0,
            average_loss_usd=0.0,
            win_loss_payout_ratio=0.0,
            max_drawdown_usd=0.0,
            max_drawdown_pct=0.0,
            max_drawdown_duration_bars=0,
            max_drawdown_duration_trades=0,
            trade_sharpe_ratio=0.0,
            trade_sharpe_stderr=None,
            annualized_sharpe_ratio=0.0,
            annualized_sortino_ratio=0.0,
            calmar_ratio=0.0,
            market_exposure_pct=0.0,
            total_commission_usd=0.0,
            total_slippage_usd=0.0,
            total_friction_usd=0.0,
            exit_reason_counts={},
            warnings=["NO_TRADES: Zero completed trades in evaluation period. Statistical metrics are undefined."],
        )

    pnls = np.array(net_pnls, dtype=np.float64)
    wins = pnls[pnls > 0]
    losses = pnls[pnls < 0]
    zero_pnls = pnls[pnls == 0.0]

    n_wins = len(wins)
    n_losses = len(losses)
    n_zero = len(zero_pnls)
    win_rate = float(n_wins / N)

    gross_profit = float(np.sum(wins)) if n_wins > 0 else 0.0
    gross_loss = float(abs(np.sum(losses))) if n_losses > 0 else 0.0
    net_profit = float(np.sum(pnls))

    # Profit factor & status resolution (unbounded returns None for JSON compliance)
    profit_factor, profit_factor_status = resolve_profit_factor_status(gross_profit, gross_loss, N)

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

    # --- Phase 12.7 Statistical Reliability & Uncertainty Diagnostics ---
    is_low_sample = (N < low_sample_threshold)

    # 1. 95% Wilson Score Interval for Win Rate
    wr_ci_lower, wr_ci_upper = compute_wilson_score_interval(
        wins=n_wins, total=N, confidence=ci_confidence_level
    )

    # 2. Trade-Level Expected Payoff Uncertainty (Student's t)
    payoff_diag = compute_expected_payoff_uncertainty(
        pnls=pnls, confidence=ci_confidence_level
    )

    # 3. Trade-Level Sharpe Diagnostics (unannualized per-trade Sharpe & Lo's SE)
    trade_sharpe, trade_sharpe_se = compute_trade_sharpe_diagnostics(pnls)

    # 4. Structured Informational Diagnostics Warnings
    warnings: List[str] = []
    if is_low_sample:
        warnings.append(
            f"LOW_SAMPLE_SIZE: Sample size N={N} is below warning threshold of {low_sample_threshold} trades. "
            "Performance metrics exhibit high sampling error."
        )
    if profit_factor_status == "UNBOUNDED_NO_LOSSES":
        warnings.append(
            "PROFIT_FACTOR_UNBOUNDED: Zero gross losses observed. Profit factor is mathematically unbounded (null in JSON)."
        )
    if wr_ci_lower is not None and wr_ci_upper is not None:
        wr_span = round(wr_ci_upper - wr_ci_lower, 4)
        if wr_span > 0.30:
            warnings.append(
                f"WIDE_WIN_RATE_CI: 95% Wilson confidence interval span is {wr_span:.2f} "
                f"([{wr_ci_lower:.2f}, {wr_ci_upper:.2f}]). Point estimate {win_rate:.2f} has substantial uncertainty."
            )
    if payoff_diag.get("is_degenerate", False):
        warnings.append(
            "DEGENERATE_ZERO_VARIANCE: Sample variance is zero (all trades identical). "
            "Student's t inference and confidence intervals are undefined."
        )
    elif N == 1:
        warnings.append(
            "EXPECTED_PAYOFF_INSUFFICIENT_SAMPLE: Single trade (N=1) cannot provide sample standard deviation, "
            "standard error, or Student-t significance."
        )
    elif payoff_diag["p_value"] is not None and payoff_diag["p_value"] >= 0.05:
        warnings.append(
            f"MEAN_PNL_INCONCLUSIVE: Two-sided Student-t test against zero mean PnL yields p={payoff_diag['p_value']:.4f} >= 0.05. "
            "Mean net PnL is not statistically distinguishable from zero at 95% confidence."
        )
    if N < 10:
        warnings.append(
            f"SHARPE_UNSUPPORTED_SAMPLE: N={N} trades is insufficient for asymptotic Sharpe standard error (minimum N=10 required)."
        )
    warnings.append(
        "STATISTICAL_ASSUMPTIONS_CAVEAT: Statistical tests assume independent, identically distributed trade returns. "
        "Serial correlation, regime shifts, variable holding durations, and strategy selection may invalidate naive inference. "
        "Annualized Sharpe is a trade-rate scaled proxy, not a calendar-period portfolio return Sharpe."
    )

    return PerformanceMetrics(
        total_trades=N,
        winning_trades=n_wins,
        losing_trades=n_losses,
        zero_pnl_trades=n_zero,
        is_low_sample=is_low_sample,
        low_sample_threshold=low_sample_threshold,
        win_rate=round(win_rate, 4),
        win_rate_ci_lower=wr_ci_lower,
        win_rate_ci_upper=wr_ci_upper,
        win_rate_ci_level=ci_confidence_level,
        gross_profit_usd=round(gross_profit, 2),
        gross_loss_usd=round(gross_loss, 2),
        net_profit_usd=round(net_profit, 2),
        profit_factor=profit_factor,
        profit_factor_status=profit_factor_status,
        expected_payoff_usd=round(expected_payoff, 2),
        mean_pnl_usd=round(expected_payoff, 2),
        std_pnl_usd=payoff_diag["std"],
        stderr_pnl_usd=payoff_diag["stderr"],
        mean_pnl_ci_lower=payoff_diag["ci_lower"],
        mean_pnl_ci_upper=payoff_diag["ci_upper"],
        mean_pnl_ci_level=ci_confidence_level,
        degrees_of_freedom=payoff_diag["df"],
        t_statistic=payoff_diag["t_stat"],
        p_value_two_sided=payoff_diag["p_value"],
        average_win_usd=round(avg_win, 2),
        average_loss_usd=round(avg_loss, 2),
        win_loss_payout_ratio=payout_ratio,
        max_drawdown_usd=round(max_dd_usd, 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        max_drawdown_duration_bars=max_dd_duration,
        max_drawdown_duration_trades=max_dd_duration,
        trade_sharpe_ratio=trade_sharpe,
        trade_sharpe_stderr=trade_sharpe_se,
        annualized_sharpe_ratio=round(sharpe, 4),
        annualized_sortino_ratio=round(sortino, 4),
        calmar_ratio=calmar,
        market_exposure_pct=exposure_pct,
        total_commission_usd=round(total_comm, 2),
        total_slippage_usd=round(total_slip, 2),
        total_friction_usd=round(total_comm + total_slip, 2),
        exit_reason_counts=reason_counts,
        warnings=warnings,
    )
