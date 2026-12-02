"""
Phase 15.4.2: Risk-Adjusted Metrics & Distribution Statistics Module.

Implements:
- Sharpe Ratio (unannualized and annualized via explicit AnnualizationConfig).
- Sortino Ratio (downside deviation relative to target return).
- Calmar Ratio (annualized return / max drawdown).
- Annualized Volatility.
- Distribution Moments: Skewness, Excess Kurtosis, Jarque-Bera normality test.
- Percentiles & Tail Risk: Empirical VaR (95%, 99%) and CVaR / Expected Shortfall.
"""

from typing import Dict, List, Optional, Tuple, Any
import math
import numpy as np
import scipy.stats as stats

from backend.app.quant.stats.schemas import AnnualizationConfig, RiskAdjustedMetrics


def compute_distribution_moments(returns: np.ndarray) -> Tuple[float, float, float, float, float, float, bool]:
    """
    Computes sample mean, standard deviation, Fisher-Pearson skewness,
    Fisher excess kurtosis, and Jarque-Bera normality test.

    Returns:
        (mean, std, skewness, excess_kurtosis, jb_stat, jb_p_value, is_normal)
    """
    n = len(returns)
    if n < 2:
        mean_val = float(returns[0]) if n == 1 else 0.0
        return mean_val, 0.0, 0.0, 0.0, 0.0, 1.0, False

    mean_val = float(np.mean(returns))
    std_val = float(np.std(returns, ddof=1))

    if std_val <= 1e-8 or n < 3:
        # Zero variance or insufficient samples for skewness/kurtosis
        return mean_val, std_val, 0.0, 0.0, 0.0, 1.0, False

    # Skewness and Excess Kurtosis
    skew_val = float(stats.skew(returns, bias=False))
    kurt_val = float(stats.kurtosis(returns, bias=False))  # Fisher excess kurtosis (normal=0)

    # Jarque-Bera test
    if n >= 8:
        jb_res = stats.jarque_bera(returns)
        jb_stat = float(jb_res.statistic)
        jb_p_value = float(jb_res.pvalue)
    else:
        jb_stat = 0.0
        jb_p_value = 1.0

    is_normal = (jb_p_value >= 0.05)
    return mean_val, std_val, skew_val, kurt_val, jb_stat, jb_p_value, is_normal


def compute_tail_risk(returns: np.ndarray) -> Tuple[Dict[str, float], float, float, float, float]:
    """
    Computes empirical return percentiles, Value-at-Risk (95%, 99%), and Conditional VaR.

    Returns:
        (percentiles_dict, var_95, var_99, cvar_95, cvar_99)
    """
    n = len(returns)
    if n == 0:
        pcts = {p: 0.0 for p in ["p1", "p5", "p25", "p50", "p75", "p95", "p99"]}
        return pcts, 0.0, 0.0, 0.0, 0.0

    pct_keys = [1, 5, 25, 50, 75, 95, 99]
    pct_vals = np.percentile(returns, pct_keys)
    pcts_dict = {f"p{k}": round(float(v), 6) for k, v in zip(pct_keys, pct_vals)}

    # Historical VaR at alpha: -Quantile(1 - alpha)
    # E.g. VaR 95% is the loss corresponding to 5th percentile
    q5 = float(pct_vals[1])
    q1 = float(pct_vals[0])

    var_95 = -q5 if q5 < 0 else 0.0
    var_99 = -q1 if q1 < 0 else 0.0

    # Conditional VaR (Expected Shortfall): average of returns <= quantile
    tail_95 = returns[returns <= q5]
    cvar_95 = -float(np.mean(tail_95)) if len(tail_95) > 0 and q5 < 0 else 0.0

    tail_99 = returns[returns <= q1]
    cvar_99 = -float(np.mean(tail_99)) if len(tail_99) > 0 and q1 < 0 else 0.0

    return pcts_dict, round(var_95, 6), round(var_99, 6), round(cvar_95, 6), round(cvar_99, 6)


def compute_risk_adjusted_metrics(
    returns: List[float],
    annualization_config: AnnualizationConfig,
    max_drawdown_pct: float = 0.0,
    target_return: float = 0.0,
    risk_free_rate: float = 0.0,
) -> RiskAdjustedMetrics:
    """
    Computes annualized risk-adjusted return ratios and return distribution statistics.
    Requires an explicit AnnualizationConfig; arbitrary annualization factors are strictly rejected.
    """
    N = len(returns)
    ann_factor = math.sqrt(annualization_config.periods_per_year)

    if N == 0:
        pcts, var95, var99, cvar95, cvar99 = compute_tail_risk(np.array([]))
        return RiskAdjustedMetrics(
            annualization_config=annualization_config.to_dict(),
            sharpe_ratio_unannualized=0.0,
            annualized_sharpe_ratio=0.0,
            annualized_sortino_ratio=0.0,
            calmar_ratio=0.0,
            annualized_volatility=0.0,
            downside_deviation=0.0,
            mean_return=0.0,
            std_return=0.0,
            skewness=0.0,
            kurtosis_excess=0.0,
            jarque_bera_stat=0.0,
            jarque_bera_p_value=1.0,
            is_normal_distribution=False,
            percentiles=pcts,
            var_95_pct=var95,
            var_99_pct=var99,
            cvar_95_pct=cvar95,
            cvar_99_pct=cvar99,
        )

    ret_arr = np.array(returns, dtype=np.float64)
    if np.any(np.isnan(ret_arr)) or np.any(np.isinf(ret_arr)):
        raise ValueError("Non-finite values (NaN or Inf) detected in returns array")

    mean_ret, std_ret, skew_val, kurt_val, jb_stat, jb_p_val, is_normal = compute_distribution_moments(ret_arr)
    pcts_dict, var_95, var_99, cvar_95, cvar_99 = compute_tail_risk(ret_arr)

    # Sharpe Ratio
    excess_mean = mean_ret - (risk_free_rate / annualization_config.periods_per_year)
    if std_ret > 1e-8:
        sharpe_unann = excess_mean / std_ret
        sharpe_ann = sharpe_unann * ann_factor
        ann_vol = std_ret * ann_factor
    else:
        sharpe_unann = 0.0
        sharpe_ann = 0.0
        ann_vol = 0.0

    # Downside Deviation & Sortino Ratio
    # Downside difference: min(0, r - target)
    downside_diffs = np.minimum(0.0, ret_arr - target_return)
    downside_dev = float(np.sqrt(np.mean(downside_diffs ** 2)))

    if downside_dev > 1e-8:
        sortino_ann = ((mean_ret - target_return) / downside_dev) * ann_factor
    elif excess_mean > 0:
        sortino_ann = sharpe_ann  # Zero downside deviations with positive returns
    else:
        sortino_ann = 0.0

    # Calmar Ratio: Annualized Return / Max Drawdown %
    ann_return = mean_ret * annualization_config.periods_per_year
    calmar: Optional[float]
    if max_drawdown_pct > 1e-6:
        # Note: If returns are fractional (e.g. 0.01 = 1%), convert to %
        calmar = round(float((ann_return * 100.0) / max_drawdown_pct), 4)
    elif ann_return > 0:
        calmar = None  # Unbounded: positive annualized return with zero drawdown
    else:
        calmar = 0.0

    return RiskAdjustedMetrics(
        annualization_config=annualization_config.to_dict(),
        sharpe_ratio_unannualized=round(float(sharpe_unann), 4),
        annualized_sharpe_ratio=round(float(sharpe_ann), 4),
        annualized_sortino_ratio=round(float(sortino_ann), 4),
        calmar_ratio=calmar,
        annualized_volatility=round(float(ann_vol), 6),
        downside_deviation=round(float(downside_dev), 6),
        mean_return=round(float(mean_ret), 6),
        std_return=round(float(std_ret), 6),
        skewness=round(float(skew_val), 4),
        kurtosis_excess=round(float(kurt_val), 4),
        jarque_bera_stat=round(float(jb_stat), 4),
        jarque_bera_p_value=round(float(jb_p_val), 6),
        is_normal_distribution=is_normal,
        percentiles=pcts_dict,
        var_95_pct=var_95,
        var_99_pct=var_99,
        cvar_95_pct=cvar_95,
        cvar_99_pct=cvar_99,
    )
