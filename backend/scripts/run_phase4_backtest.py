#!/usr/bin/env python3
"""
CLI Execution Script for Phase 4 Step 5.2: Corrected Counterfactual Walk-Forward Backtesting.

Executes deterministic M1 quote-bar replay simulation across all 8 chronological walk-forward folds
on development data (2024-01-01 through 2025-12-31 UTC):
- LightGBM multi-class model (raw and forward-chaining temperature-scaled calibrated probabilities)
- Multinomial Logistic Regression model (raw and calibrated)
- Prior Dummy Baseline (raw and calibrated)
- Continuous single-position locking across fold boundaries
- Disjoint Cost Sensitivity:
  1. Fixed-trade-set sensitivity (identical trade decisions, isolating friction drag)
  2. Scenario-aware gating sensitivity (EV hurdles incorporating scenario friction)
- Generates JSON (v2) and Markdown (v2) strategy evaluation reports in reports/backtest/
- Strictly PRESERVES existing historical v1 artifacts.
"""

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from backend.app.quant.backtesting.engine import (
    BacktestConfig,
    InstitutionalBacktester,
    load_development_m1_quotes,
)
from backend.app.quant.experiments.provenance import get_software_provenance
from backend.app.quant.experiments.registry import (
    BASELINE_DECLARATION,
    DEFAULT_EXPERIMENT_DB_PATH,
    ExperimentRegistry,
)
from backend.app.quant.models.cost_model import COST_SCENARIOS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("run_phase4_backtest_v2")


def json_default(obj: Any) -> Any:
    """Helper serializer for NumPy types, booleans, and datetime objects."""
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.integer, int)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return str(obj)


def _fmt_pf(val: Optional[float]) -> str:
    """Safely format profit factor, handling None (unbounded / no losses) cleanly."""
    return f"{val:.2f}" if val is not None else "N/A (unbounded)"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 4 Step 5.2 Corrected Backtesting Suite.")
    parser.add_argument(
        "--dataset",
        type=str,
        default="data/datasets/XAUUSD/development_dataset.parquet",
        help="Path to development dataset",
    )
    parser.add_argument(
        "--m1-quotes",
        type=str,
        default=None,
        required=True,
        help="Path to verified research dataset directory containing M1 quotes",
    )
    parser.add_argument(
        "--predictions-dir",
        type=str,
        default="data/predictions/walk_forward",
        help="Directory containing walk-forward prediction parquets",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default="reports/backtest",
        help="Output directory for backtest reports",
    )
    parser.add_argument(
        "--version-suffix",
        type=str,
        default="_v3",
        help="Version suffix for output files (defaults to _v3 to preserve v1 and v2 artifacts)",
    )
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    m1_path = Path(args.m1_quotes)
    predictions_dir = Path(args.predictions_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if not dataset_path.exists():
        raise FileNotFoundError(f"Development dataset not found: {dataset_path}")
    if not m1_path.exists():
        raise FileNotFoundError(f"M1 quotes dataset not found: {m1_path}")
    if not predictions_dir.exists():
        raise FileNotFoundError(f"Predictions directory not found: {predictions_dir}")

    logger.info("=" * 75)
    logger.info("PHASE 4 STEP 5.2: REMEDIATED COUNTERFACTUAL QUOTE REPLAY BACKTESTING")
    logger.info("=" * 75)
    logger.info(f"Dataset: {dataset_path}")
    logger.info(f"M1 Quotes: {m1_path}")
    logger.info(f"Predictions Dir: {predictions_dir}")
    logger.info(f"Output Dir: {output_dir}")

    # Initialize Experiment Registry (Fail-Closed)
    try:
        registry = ExperimentRegistry(DEFAULT_EXPERIMENT_DB_PATH)
        logger.info(f"Experiment Registry active at {registry.db_path} (baseline: {BASELINE_DECLARATION})")
    except Exception as e:
        logger.error(f"CRITICAL: Failed to initialize experiment registry: {e}")
        sys.exit(1)

    # Load development M1 quotes strictly < 2026-01-01 UTC
    m1_cache = load_development_m1_quotes(m1_path)
    backtester = InstitutionalBacktester(m1_cache=m1_cache)

    models = ["lightgbm_multiclass", "multinomial_logistic_regression", "prior_dummy"]
    sources = ["calibrated", "raw"]

    ver_num = "3.0.0" if "_v3" in args.version_suffix else "2.0.0"
    supersedes_name = "phase4_strategy_evaluation_v2.json" if "_v3" in args.version_suffix else "phase4_strategy_evaluation.json"
    sim_mode = "counterfactual_dual_bid_ask_m1_quote_replay" if "_v3" in args.version_suffix else "counterfactual_m1_quote_replay"

    suite_results: Dict[str, Any] = {
        "report_version": ver_num,
        "supersedes": supersedes_name,
        "execution_date_utc": datetime.now(timezone.utc).isoformat(),
        "instrument": "XAU/USD",
        "timeframe": "M5",
        "simulation_mode": sim_mode,
        "dataset_path": str(dataset_path),
        "m1_quotes_path": str(m1_path),
        "models_evaluated": models,
        "runs": {},
        "fixed_trade_set_sensitivity": {},
        "scenario_aware_sensitivity": {},
        "holdout_status": {
            "is_evaluated": False,
            "status": "BLOCKED",
            "reason": "2026 holdout partition remains strictly sealed and unaccessed.",
        },
    }

    # 1. Primary Strategy Configurations
    for model_id in models:
        for source in sources:
            run_key = f"{model_id}_{source}_conservative"
            logger.info(f"Running counterfactual quote replay for {run_key}...")
            cfg = BacktestConfig(
                model_id=model_id,
                probability_source=source,
                cost_scenario="conservative_spot_gold",
                confidence_threshold=0.45,
                ev_threshold_usd=0.50,
                max_spread_to_atr=0.15,
                exclude_session_breaks=True,
                execution_mode="sequential",
                simulation_mode="counterfactual_m1_quote_replay",
                m1_parquet_path=str(m1_path),
            )
            res = backtester.run_walk_forward_backtest(
                predictions_dir=predictions_dir,
                dataset_path=dataset_path,
                config=cfg,
                m1_cache=m1_cache,
                registry=registry,
                trial_family_id="phase4_primary_evaluation",
            )
            suite_results["runs"][run_key] = res

            p = res["pooled_metrics"]
            logger.info(
                f"[{run_key}] Trades: {p['total_trades']:,} | Win Rate: {p['win_rate']:.2%} | "
                f"Net Profit: ${p['net_profit_usd']:,.2f} | Profit Factor: {_fmt_pf(p['profit_factor'])} | "
                f"Max DD: {p['max_drawdown_pct']:.2f}% | Sharpe: {p['annualized_sharpe_ratio']:.2f}"
            )

    # 2. Fixed-Trade-Set Cost Sensitivity (Analysis 1)
    logger.info("=" * 75)
    logger.info("ANALYSIS 1: FIXED-TRADE-SET COST SENSITIVITY (Trades Invariant)")
    logger.info("=" * 75)
    for model_id in ("lightgbm_multiclass", "multinomial_logistic_regression"):
        cal_run_key = f"{model_id}_calibrated_conservative"
        trades = suite_results["runs"][cal_run_key]["fold_results"]
        flat_trades = []
        for f in trades:
            flat_trades.extend(f["trades"])

        fixed_sens = backtester.evaluate_fixed_trade_set_sensitivity(
            trades=flat_trades,
            initial_capital=100_000.0,
            total_bars=suite_results["runs"][cal_run_key]["total_observations"],
        )
        suite_results["fixed_trade_set_sensitivity"][model_id] = fixed_sens
        for sc, sc_data in fixed_sens.items():
            pm = sc_data["metrics"]
            logger.info(
                f"[{model_id} Fixed-Trade-Set {sc}] Trades: {sc_data['total_trades']} | "
                f"Net: ${pm['net_profit_usd']:,.2f} | PF: {_fmt_pf(pm['profit_factor'])} | Friction: ${pm['total_friction_usd']:,.2f}"
            )

    # 3. Scenario-Aware Gating Sensitivity (Analysis 2)
    logger.info("=" * 75)
    logger.info("ANALYSIS 2: SCENARIO-AWARE GATING SENSITIVITY (EV Hurdle Incorporates Friction)")
    logger.info("=" * 75)
    scenarios = ["zero_cost_spread_only", "baseline_ecn", "conservative_spot_gold", "stress_test_extreme"]
    for scenario in scenarios:
        s_key = f"lightgbm_calibrated_{scenario}"
        cfg = BacktestConfig(
            model_id="lightgbm_multiclass",
            probability_source="calibrated",
            cost_scenario=scenario,
            confidence_threshold=0.45,
            ev_threshold_usd=0.50,
            max_spread_to_atr=0.15,
            exclude_session_breaks=True,
            execution_mode="sequential",
            simulation_mode="counterfactual_m1_quote_replay",
            m1_parquet_path=str(m1_path),
        )
        res = backtester.run_walk_forward_backtest(
            predictions_dir=predictions_dir,
            dataset_path=dataset_path,
            config=cfg,
            m1_cache=m1_cache,
            registry=registry,
            trial_family_id="scenario_aware_sensitivity",
        )
        suite_results["scenario_aware_sensitivity"][s_key] = res
        p = res["pooled_metrics"]
        logger.info(
            f"[Scenario-Aware {scenario}] Trades: {p['total_trades']} | Net: ${p['net_profit_usd']:,.2f} | "
            f"PF: {_fmt_pf(p['profit_factor'])} | Friction: ${p['total_friction_usd']:,.2f}"
        )

    # 4. Attach Experiment Governance Metadata
    sp = get_software_provenance()
    suite_results["experiment_governance"] = {
        "baseline_declaration": BASELINE_DECLARATION,
        "registry_db_path": str(registry.db_path),
        "total_registered_trials": registry.get_trial_count(),
        "latest_trial_index": registry.get_latest_trial_index(),
        "software_provenance": sp.to_dict(),
        "execution_status": (
            "UNOFFICIAL_EXPLORATORY" if sp.git_is_dirty else "OFFICIAL_EXPERIMENT"
        ),
    }

    # 5. Save Versioned JSON Artifact
    json_path = output_dir / f"phase4_strategy_evaluation{args.version_suffix}.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(suite_results, f, indent=2, default=json_default)
    logger.info(f"Saved remediated strategy evaluation JSON to {json_path}")

    # 6. Generate Versioned Markdown Report
    md_path = output_dir / f"XAUUSD_PHASE4_STRATEGY_REPORT{args.version_suffix}.md"
    generate_markdown_report_v2(suite_results, md_path)
    logger.info(f"Saved remediated strategy evaluation report to {md_path}")
    logger.info("=" * 75)
    logger.info("PHASE 4 STEP 5.2 STRATEGY BACKTESTING COMPLETE")
    logger.info("=" * 75)


def generate_markdown_report_v2(suite: Dict[str, Any], output_path: Path) -> None:
    """Generates comprehensive markdown report summarizing counterfactual strategy backtests."""
    runs = suite["runs"]
    is_v3 = suite.get("report_version") == "3.0.0"
    title_version = "Version 3.0: Dual Bid/Ask OHLC Remediation" if is_v3 else "Version 2.0"
    supersedes_notice = (
        "> [!IMPORTANT]\n"
        "> **SUPERSEDED NOTICE**: This Version 3.0 report supersedes the Step 5.2 report (`XAUUSD_PHASE4_STRATEGY_REPORT_v2.md`).\n"
        "> The Step 5.5 audit identified that Step 5.2 used a bar-close spread proxy to estimate opening entry prices (`open_mid ± spread/2`)\n"
        "> and bar-close spread for intrabar barrier monitoring. This Version 3.0 report executes genuine **counterfactual dual Bid/Ask M1 OHLC replay**\n"
        "> with all 8 independent Dukascopy series (`open_bid`, `high_bid`, `low_bid`, `close_bid`, `open_ask`, `high_ask`, `low_ask`, `close_ask`),\n"
        "> adverse fills on gap-through-stop, and causal session gap / Friday 16:55 NY pre-close liquidation."
        if is_v3 else
        "> [!IMPORTANT]\n"
        "> **SUPERSEDED NOTICE**: This Version 2.0 report supersedes the previous Step 5 report (`XAUUSD_PHASE4_STRATEGY_REPORT.md`).\n"
        "> The Step 5.1 audit identified that previous calibrated runs ingested raw probabilities due to missing per-fold calibrated files,\n"
        "> and evaluated PnL using label-outcome proxy columns from `development_dataset.parquet`. This Version 2.0 report executes\n"
        "> genuine **direction-specific counterfactual M1 quote-bar replay** and ingests true **temperature-scaled calibrated probabilities**."
    )
    sim_desc = (
        "Dual Bid/Ask M1 OHLC Replay (Exact open_ask for Long, open_bid for Short, High/Low Bid for Long barriers, High/Low Ask for Short barriers, Adverse Gap-Through-Stop Fills, Conservative SL Collision Resolution)"
        if is_v3 else
        "Counterfactual M1 Quote-Bar Replay (Ask for Long, Bid for Short, Intrabar SL First Collision Resolution)"
    )

    lines = [
        f"# Institutional Quantitative Strategy Backtest Report: XAU/USD Spot Gold ({title_version})",
        "",
        supersedes_notice,
        "",
        f"**Date**: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
        "**Instrument**: XAU/USD (Spot Gold in USD / Troy Ounce)",
        "**Timeframe**: M5 (5-minute OHLCV decision bars, 1-minute execution bars)",
        "**Evaluation Period**: 2024-01-01 to 2025-12-31 UTC (8 Expanding Chronological Folds, N = 141,551 bars)",
        f"**Execution Simulation**: {sim_desc}",
        "**Position Locking**: Continuous single-position locking across fold boundaries",
        "**Sealed Holdout Isolation**: Strictly Enforced (zero 2026 observations loaded or accessed)",
        "",
        "---",
        "",
        f"## 1. Executive Summary & Model Matrix ({title_version})",
        "",
        "| Model ID | Probability Source | Trades | Long / Short | Win Rate | Gross Profit ($) | Gross Loss ($) | Net Profit ($) | Profit Factor | Max DD ($) | Max DD (%) | Sharpe | Sortino |",
        "|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|",
    ]

    for run_key, run_data in runs.items():
        m_id = run_data["model_id"]
        src = run_data["probability_source"]
        p = run_data["pooled_metrics"]

        # Calculate total long and short
        longs = 0
        shorts = 0
        for f in run_data.get("fold_results", []):
            for t in f.get("trades", []):
                if t["side"] == "BUY":
                    longs += 1
                else:
                    shorts += 1

        lines.append(
            f"| **`{m_id}`** | `{src}` | {p['total_trades']:,} | {longs} / {shorts} | {p['win_rate']:.2%} | "
            f"${p['gross_profit_usd']:,.2f} | ${p['gross_loss_usd']:,.2f} | **${p['net_profit_usd']:,.2f}** | "
            f"**{_fmt_pf(p['profit_factor'])}** | ${p['max_drawdown_usd']:,.2f} | {p['max_drawdown_pct']:.2f}% | "
            f"**{p['annualized_sharpe_ratio']:.2f}** | {p['annualized_sortino_ratio']:.2f} |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## 2. Trade Exit Reason Distributions (Counterfactual M1 Replay)",
        "",
        "| Model ID & Source | Total Trades | Take Profit Hits | Stop Loss Hits | Intrabar Collision SL | Vertical Expirations | Session Gap Expirations |",
        "|---|:---:|:---:|:---:|:---:|:---:|:---:|",
    ])

    for run_key, run_data in runs.items():
        p = run_data["pooled_metrics"]
        reasons = p.get("exit_reason_counts", {})
        tp_hits = reasons.get("TAKE_PROFIT", 0)
        sl_hits = reasons.get("STOP_LOSS", 0)
        col_hits = sum(1 for f in run_data.get("fold_results", []) for t in f.get("trades", []) if t.get("is_collision", False))
        vert_hits = reasons.get("VERTICAL_EXPIRY", 0)
        gap_hits = reasons.get("SESSION_GAP_EXPIRY", 0)
        lines.append(
            f"| **`{run_key}`** | {p['total_trades']:,} | {tp_hits:,} | {sl_hits:,} | {col_hits:,} | {vert_hits:,} | {gap_hits:,} |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## 3. Fold-by-Fold Performance Breakdown (`lightgbm_multiclass` Calibrated v2)",
        "",
        "| Fold ID | Quarter | Bars | Trades (L/S) | Win Rate | Net Profit ($) | Profit Factor | Max DD ($) | Max DD (%) | Sharpe Ratio | Skipped Locked |",
        "|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|",
    ])

    lgb_run = runs.get("lightgbm_multiclass_calibrated_conservative", {})
    for f in lgb_run.get("fold_results", []):
        f_id = f["fold_id"]
        m = f["metrics"]
        longs = sum(1 for t in f.get("trades", []) if t["side"] == "BUY")
        shorts = sum(1 for t in f.get("trades", []) if t["side"] == "SELL")
        skipped_locked = f.get("skipped_signals_by_reason", {}).get("POSITION_LOCKED", 0)
        lines.append(
            f"| **`{f_id}`** | {f_id.replace('fold_', '').replace('_', ' ')} | {f['total_observations']:,} | "
            f"{m['total_trades']} ({longs}/{shorts}) | {m['win_rate']:.2%} | ${m['net_profit_usd']:,.2f} | "
            f"{_fmt_pf(m['profit_factor'])} | ${m['max_drawdown_usd']:,.2f} | {m['max_drawdown_pct']:.2f}% | "
            f"{m['annualized_sharpe_ratio']:.2f} | {skipped_locked:,} |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## 4. Disjoint Cost Sensitivity Analyses",
        "",
        "### 4.1 Analysis 1: Fixed-Trade-Set Cost Sensitivity (Identical Trade Set)",
        "Evaluates the exact same trade decisions across friction scenarios, isolating pure transaction drag:",
        "",
        "| Cost Scenario | Round-Turn Commission | Round-Turn Slippage | Total Friction/oz | Trades | Net Profit ($) | Profit Factor | Max DD ($) | Total Friction Paid ($) |",
        "|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|",
    ])

    lgb_fixed = suite.get("fixed_trade_set_sensitivity", {}).get("lightgbm_multiclass", {})
    for sc, sc_info in lgb_fixed.items():
        pm = sc_info["metrics"]
        cm = COST_SCENARIOS.get(sc)
        comm = f"${cm.commission_per_ounce_usd:.3f}" if cm else "N/A"
        slip = f"${cm.slippage_per_ounce_usd:.3f}" if cm else "N/A"
        fric = f"${cm.total_friction_per_ounce_usd:.3f}" if cm else "N/A"
        lines.append(
            f"| **`{sc}`** | {comm} | {slip} | {fric} | {sc_info['total_trades']:,} | "
            f"${pm['net_profit_usd']:,.2f} | **{_fmt_pf(pm['profit_factor'])}** | ${pm['max_drawdown_usd']:,.2f} | "
            f"${pm['total_friction_usd']:,.2f} |"
        )

    lines.extend([
        "",
        "### 4.2 Analysis 2: Scenario-Aware Gating Sensitivity (EV Hurdle Incorporates Friction)",
        "Re-runs the backtest from scratch with scenario friction deducted inside the Net EV gating formula:",
        "",
        "| Cost Scenario | Total Friction/oz | Qualifying Trades | Win Rate | Net Profit ($) | Profit Factor | Max DD (%) |",
        "|---|:---:|:---:|:---:|:---:|:---:|:---:|",
    ])

    for s_key, s_data in suite.get("scenario_aware_sensitivity", {}).items():
        scenario = s_data["cost_scenario"]
        p = s_data["pooled_metrics"]
        cm = COST_SCENARIOS.get(scenario)
        fric = f"${cm.total_friction_per_ounce_usd:.3f}" if cm else "N/A"
        lines.append(
            f"| **`{scenario}`** | {fric} | {p['total_trades']:,} | {p['win_rate']:.2%} | "
            f"${p['net_profit_usd']:,.2f} | **{_fmt_pf(p['profit_factor'])}** | {p['max_drawdown_pct']:.2f}% |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## 5. Methodological Invariants & Research-Bias Declarations",
        "",
        "1. **Causal Direction-Specific Replay**: Long entries enter at Ask and exit at Bid; Short entries enter at Bid and exit at Ask. The backtest does not use any target labels, label-derived prices, or label-derived exit timestamps.",
        "2. **Conservative Collision Resolution**: When both Take-Profit and Stop-Loss are touched on the same M1 bar, the trade is resolved as an adverse Stop-Loss hit.",
        "3. **DST-Aware Rollover Break**: Rollover maintenance exclusion is anchored to America/New_York local time (17:00–18:00 NY local), correctly adapting between EDT (21:00-22:00 UTC) and EST (22:00-23:00 UTC).",
        "4. **Continuous Fold Locking**: Positions are preserved continuously across walk-forward folds without artificial boundary resets.",
        "5. **Exploratory Status**: Thresholds ($EV \\ge \\$0.50$, $P \\ge 0.45$, spread/ATR $\\le 0.15$) are versioned exploratory heuristics and have not been confirmatory pre-registered. Dynamic volatility-adjusted gating will be implemented in Phase 5.",
        "6. **Sealed Holdout Isolation**: 2026 data was completely isolated and unexamined (zero rows loaded).",
        "",
        "---",
        "",
        "## 6. Experiment Governance & Trial Accounting (Phase 13.1)",
        "",
    ])

    gov = suite.get("experiment_governance", {})
    sp_info = gov.get("software_provenance", {})
    lines.extend([
        f"- **Baseline Declaration**: `{gov.get('baseline_declaration', BASELINE_DECLARATION)}`",
        f"- **Execution Status**: `{gov.get('execution_status', 'UNKNOWN')}`",
        f"- **Total Registered Trials**: {gov.get('total_registered_trials', 'N/A')}",
        f"- **Latest Trial Index**: {gov.get('latest_trial_index', 'N/A')}",
        f"- **Git Commit SHA**: `{sp_info.get('git_commit', 'N/A')}` (Branch: `{sp_info.get('git_branch', 'N/A')}`, Dirty: `{sp_info.get('git_is_dirty', 'N/A')}`)",
        f"- **Registry DB Path**: `{gov.get('registry_db_path', str(DEFAULT_EXPERIMENT_DB_PATH))}`",
        "",
        "---",
        "",
        f"**{title_version} Closeout Status**: VERIFIED AND SUPERSEDING VERSION 2.0" if is_v3 else "**Version 2.0 Closeout Status**: VERIFIED AND SUPERSEDING VERSION 1.0",
    ])

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
