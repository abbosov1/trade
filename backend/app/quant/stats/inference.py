"""
Phase 15.4.2: Statistical Inference & Sample Size Diagnostics Module.

Implements:
- Newey-West (1987, 1994) HAC Covariance Estimation with Bartlett kernel and automatic or custom lag selection.
- Stationary Block Bootstrap (Politis & Romano, 1994) preserving time-series dependence.
- Wilson Score Confidence Intervals for Binomial Win Rates.
- Effective Sample Size (N_eff) accounting for first-order serial correlation.
- Outlier Sensitivity Analysis (Trimmed Mean, Max Win/Loss impact).
- Sample Adequacy Ratings and Structured Research Warnings.
"""

from typing import Dict, List, Optional, Tuple, Any
import math
import numpy as np
import scipy.stats as stats

from backend.app.quant.stats.schemas import (
    BootstrapMethod,
    SampleAdequacyRating,
    SampleSizeDiagnostics,
    StatisticalInferenceConfig,
    StatisticalInferenceMetrics,
)


def compute_newey_west_hac(
    series: np.ndarray,
    max_lags: Optional[int] = None,
    confidence_level: float = 0.95,
) -> Tuple[int, float, float, Optional[float], Optional[float], Optional[float], Optional[float]]:
    """
    Computes Newey-West Heteroskedasticity and Autocorrelation Consistent (HAC) variance
    of the sample mean using Bartlett kernel weights:
        w(j, L) = 1 - j / (L + 1)
        Omega_HAC = gamma_0 + 2 * sum_{j=1}^L w(j, L) * gamma_j
        SE_HAC = sqrt(Omega_HAC / T)

    Returns:
        (lags_used, omega_hac, se_hac, t_stat, p_value, ci_lower, ci_upper)
    """
    T = len(series)
    if T < 2:
        mean_val = float(series[0]) if T == 1 else 0.0
        return 0, 0.0, 0.0, None, None, mean_val, mean_val

    mean_val = float(np.mean(series))
    e = series - mean_val

    # Automatic lag selection: floor(4 * (T/100)^(2/9)) (Andrews 1991 / Newey-West 1994 rule)
    if max_lags is None:
        auto_lag = int(math.floor(4.0 * ((T / 100.0) ** (2.0 / 9.0))))
        L = min(max(1, auto_lag), T - 1)
    else:
        L = min(max(0, max_lags), T - 1)

    # Sample autocovariances: gamma_j = (1/T) * sum_{t=j+1}^T e_t * e_{t-j}
    gamma_0 = float(np.dot(e, e) / T)

    omega = gamma_0
    for j in range(1, L + 1):
        weight = 1.0 - (float(j) / (L + 1.0))  # Bartlett kernel
        cov_j = float(np.dot(e[j:], e[:-j]) / T)
        omega += 2.0 * weight * cov_j

    # Non-negative variance guarantee
    omega_hac = max(0.0, omega)
    se_hac = math.sqrt(omega_hac / T)

    if se_hac > 1e-8:
        t_stat = mean_val / se_hac
        df = max(1, T - 1)
        # Use Student's t critical value for small samples, approaching normal as T -> inf
        t_crit = float(stats.t.ppf(1.0 - (1.0 - confidence_level) / 2.0, df=df))
        p_val = float(2.0 * stats.t.sf(abs(t_stat), df=df))
        ci_lower = mean_val - (t_crit * se_hac)
        ci_upper = mean_val + (t_crit * se_hac)
    else:
        t_stat = None
        p_val = None
        ci_lower = mean_val if T > 0 else None
        ci_upper = mean_val if T > 0 else None

    return L, round(omega_hac, 6), round(se_hac, 6), (round(t_stat, 4) if t_stat is not None else None), (round(p_val, 6) if p_val is not None else None), (round(ci_lower, 4) if ci_lower is not None else None), (round(ci_upper, 4) if ci_upper is not None else None)


def compute_wilson_score_ci(
    wins: int,
    total: int,
    confidence_level: float = 0.95,
) -> Tuple[Optional[float], Optional[float]]:
    """
    Computes Wilson score confidence interval for a binomial proportion.
    Correctly bounded in [0, 1] without artificial certainty for small samples or boundary cases.

    Assumption & Limitation Disclosure:
    - Assumes independent, identically distributed Bernoulli trials.
    - Does NOT adjust for temporal dependence or autocorrelation.
    - Under positive serial correlation (e.g. winning or losing streaks), the true variance of the win rate
      is inflated by the sum of autocovariances:
          Var(W / N) = [p(1-p)/N] * [1 + 2 * sum_{k=1}^{N-1} (1 - k/N) * rho_k]
      Consequently, the Wilson score interval is too narrow and UNDERCOVERS the true parameter under dependent processes.
    - When serial correlation is material, researchers MUST prefer the Stationary Block Bootstrap Win Rate interval.
    """
    if total <= 0:
        return None, None
    if wins < 0 or wins > total:
        raise ValueError(f"Invalid wins count {wins} for total {total}")

    z = float(stats.norm.ppf(1.0 - (1.0 - confidence_level) / 2.0))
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


def compute_stationary_block_bootstrap(
    pnls: np.ndarray,
    config: StatisticalInferenceConfig,
) -> Dict[str, Any]:
    """
    Resamples time-series using Politis & Romano (1994) Stationary Bootstrap.
    At each step:
        With probability p = 1 / mean_block_length, start a new block at a uniform random index.
        With probability 1 - p, continue current block circularly: index = (index + 1) % T.

    Generates empirical distributions and percentile confidence intervals for:
    - Mean return / Expectancy
    - Sharpe ratio (unannualized)
    - Win rate
    - Profit factor
    """
    T = len(pnls)
    if T < 2:
        return {
            "mean_ci_lower": None,
            "mean_ci_upper": None,
            "expectancy_ci_lower": None,
            "expectancy_ci_upper": None,
            "sharpe_ci_lower": None,
            "sharpe_ci_upper": None,
            "win_rate_ci_lower": None,
            "win_rate_ci_upper": None,
            "profit_factor_ci_lower": None,
            "profit_factor_ci_upper": None,
            "sharpe_median": None,
            "sharpe_stderr": None,
        }

    rng = np.random.RandomState(config.random_seed)
    p_new_block = 1.0 / max(1.0, config.bootstrap_mean_block_length)
    B = config.bootstrap_replications

    boot_means = np.empty(B, dtype=np.float64)
    boot_sharpes = np.empty(B, dtype=np.float64)
    boot_win_rates = np.empty(B, dtype=np.float64)
    boot_pfs = []

    alpha = 1.0 - config.confidence_level
    lower_pct = (alpha / 2.0) * 100.0
    upper_pct = (1.0 - alpha / 2.0) * 100.0

    for b in range(B):
        # Generate stationary bootstrap sample indices
        sample_indices = np.empty(T, dtype=np.int64)
        curr_idx = rng.randint(0, T)
        sample_indices[0] = curr_idx

        # Geometric block transitions
        random_probs = rng.uniform(0.0, 1.0, size=T - 1)
        new_starts = rng.randint(0, T, size=T - 1)

        for t in range(1, T):
            if random_probs[t - 1] < p_new_block:
                curr_idx = new_starts[t - 1]
            else:
                curr_idx = (curr_idx + 1) % T
            sample_indices[t] = curr_idx

        b_sample = pnls[sample_indices]

        # 1. Mean
        m = float(np.mean(b_sample))
        boot_means[b] = m

        # 2. Sharpe (unannualized)
        s = float(np.std(b_sample, ddof=1))
        boot_sharpes[b] = (m / s) if s > 1e-8 else 0.0

        # 3. Win rate
        boot_win_rates[b] = float(np.mean(b_sample > 0))

        # 4. Profit factor
        w_sum = float(np.sum(b_sample[b_sample > 0]))
        l_sum = float(abs(np.sum(b_sample[b_sample < 0])))
        if l_sum > 0:
            boot_pfs.append(w_sum / l_sum)

    # Compute empirical percentile intervals
    mean_ci = np.percentile(boot_means, [lower_pct, upper_pct])
    sharpe_ci = np.percentile(boot_sharpes, [lower_pct, upper_pct])
    wr_ci = np.percentile(boot_win_rates, [lower_pct, upper_pct])

    if len(boot_pfs) >= max(10, int(0.5 * B)):
        pf_ci = np.percentile(boot_pfs, [lower_pct, upper_pct])
        pf_lower = round(float(pf_ci[0]), 4)
        pf_upper = round(float(pf_ci[1]), 4)
    else:
        pf_lower = None
        pf_upper = None

    sharpe_median = float(np.median(boot_sharpes))
    sharpe_stderr = float(np.std(boot_sharpes, ddof=1))

    return {
        "mean_ci_lower": round(float(mean_ci[0]), 4),
        "mean_ci_upper": round(float(mean_ci[1]), 4),
        "expectancy_ci_lower": round(float(mean_ci[0]), 4),
        "expectancy_ci_upper": round(float(mean_ci[1]), 4),
        "sharpe_ci_lower": round(float(sharpe_ci[0]), 4),
        "sharpe_ci_upper": round(float(sharpe_ci[1]), 4),
        "win_rate_ci_lower": round(float(wr_ci[0]), 4),
        "win_rate_ci_upper": round(float(wr_ci[1]), 4),
        "profit_factor_ci_lower": pf_lower,
        "profit_factor_ci_upper": pf_upper,
        "sharpe_median": round(sharpe_median, 4),
        "sharpe_stderr": round(sharpe_stderr, 4),
    }


def estimate_optimal_block_length(series: np.ndarray) -> float:
    """
    Estimates optimal stationary bootstrap mean block length B_opt based on
    first-order autocorrelation rho_1 (Politis & White, 2004; Patton, Politis & White, 2009 surrogate).
    """
    T = len(series)
    if T < 4:
        return 2.0
    mean_val = float(np.mean(series))
    e = series - mean_val
    gamma_0 = float(np.dot(e, e) / T)
    if gamma_0 <= 1e-8:
        return 2.0
    gamma_1 = float(np.dot(e[1:], e[:-1]) / T)
    rho_1 = gamma_1 / gamma_0
    if rho_1 <= 0.05:
        return 2.0
    rho_clamped = min(0.95, rho_1)
    factor = ((2.0 * (rho_clamped ** 2)) / (1.0 - (rho_clamped ** 2))) ** (1.0 / 3.0)
    b_opt = factor * (T ** (1.0 / 3.0))
    return round(max(2.0, min(float(T / 3.0), float(b_opt))), 2)


def compute_sample_size_diagnostics(
    pnls: np.ndarray,
    config: StatisticalInferenceConfig,
    omega_hac: float,
) -> SampleSizeDiagnostics:
    """
    Computes effective sample size adjusting for serial autocorrelation (rho_1),
    spectral density ratio, sample size adequacy rating, and outlier sensitivity.
    """
    T = len(pnls)
    if T == 0:
        return SampleSizeDiagnostics(
            total_observations=0,
            effective_sample_size_neff=0.0,
            effective_sample_size_spectral=0.0,
            first_order_autocorrelation=0.0,
            spectral_density_ratio=1.0,
            sample_adequacy_rating=SampleAdequacyRating.INSUFFICIENT,
            confidence_interval_width=None,
            trimmed_mean_5pct_usd=0.0,
            max_win_usd=0.0,
            max_loss_usd=0.0,
            impact_of_removing_max_win_pnl_usd=0.0,
            impact_of_removing_max_win_sharpe=0.0,
            impact_of_removing_max_loss_pnl_usd=0.0,
        )

    mean_val = float(np.mean(pnls))
    e = pnls - mean_val
    gamma_0 = float(np.dot(e, e) / T) if T > 0 else 0.0

    # First-order autocorrelation rho_1
    if T > 1 and gamma_0 > 1e-8:
        gamma_1 = float(np.dot(e[1:], e[:-1]) / T)
        rho_1 = gamma_1 / gamma_0
        rho_1 = max(-0.999, min(0.999, rho_1))
    else:
        rho_1 = 0.0

    # Effective sample size N_eff (AR1 parametric approximation):
    # Smooth clamp without discontinuous jump at boundaries
    rho_1_clamped = max(-0.99, min(0.99, rho_1))
    if T > 1:
        neff_raw = float(T * ((1.0 - rho_1_clamped) / (1.0 + rho_1_clamped)))
        neff = max(1.0, min(float(2 * T), neff_raw))
    else:
        neff = float(T)

    # Non-parametric HAC spectral density effective sample size:
    # N_eff_spectral = T * (gamma_0 / Omega_HAC)
    if omega_hac > 1e-8 and T > 1:
        spectral_ratio = float(gamma_0 / omega_hac)
        neff_spectral = max(1.0, min(float(2 * T), float(T * spectral_ratio)))
    else:
        spectral_ratio = 1.0
        neff_spectral = float(T)

    # Adequacy rating
    if T < config.low_sample_threshold:
        rating = SampleAdequacyRating.INSUFFICIENT
    elif T < config.moderate_sample_threshold:
        rating = SampleAdequacyRating.MODERATE
    else:
        rating = SampleAdequacyRating.ADEQUATE

    # Outlier Sensitivity
    sorted_pnls = np.sort(pnls)
    trim_k = int(math.floor(0.05 * T))
    if trim_k > 0 and (T - 2 * trim_k) > 0:
        trimmed = sorted_pnls[trim_k: T - trim_k]
        trimmed_mean = float(np.mean(trimmed))
    else:
        trimmed_mean = mean_val

    max_win = float(np.max(pnls))
    max_loss = float(np.min(pnls))

    # Impact of removing maximum win
    if T > 1:
        win_removed = np.delete(pnls, np.argmax(pnls))
        rem_mean = float(np.mean(win_removed))
        rem_std = float(np.std(win_removed, ddof=1))
        rem_sharpe = (rem_mean / rem_std) if rem_std > 1e-8 else 0.0
        orig_std = float(np.std(pnls, ddof=1))
        orig_sharpe = (mean_val / orig_std) if orig_std > 1e-8 else 0.0
        delta_pnl_win = float(np.sum(win_removed) - np.sum(pnls))
        delta_sharpe_win = rem_sharpe - orig_sharpe

        # Impact of removing maximum loss
        loss_removed = np.delete(pnls, np.argmin(pnls))
        delta_pnl_loss = float(np.sum(loss_removed) - np.sum(pnls))
    else:
        delta_pnl_win = -max_win
        delta_sharpe_win = 0.0
        delta_pnl_loss = -max_loss

    return SampleSizeDiagnostics(
        total_observations=T,
        effective_sample_size_neff=neff,
        effective_sample_size_spectral=neff_spectral,
        first_order_autocorrelation=rho_1,
        spectral_density_ratio=spectral_ratio,
        sample_adequacy_rating=rating,
        confidence_interval_width=None,  # Populated in engine
        trimmed_mean_5pct_usd=trimmed_mean,
        max_win_usd=max_win,
        max_loss_usd=max_loss,
        impact_of_removing_max_win_pnl_usd=delta_pnl_win,
        impact_of_removing_max_win_sharpe=delta_sharpe_win,
        impact_of_removing_max_loss_pnl_usd=delta_pnl_loss,
    )
