import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional
import numpy as np
import pandas as pd


class ProviderComparator:
    """
    Compares market data feeds between independent historical research providers
    (e.g., Dukascopy) and broker execution feeds (e.g., MetaTrader 5).
    Audits basis differences, spread variances, and price slippage distributions.
    """

    def __init__(self, reports_dir: str = "./reports/provider_comparison"):
        self.reports_dir = Path(reports_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def compare_feeds(
        self,
        df_dukascopy: pd.DataFrame,
        df_mt5: pd.DataFrame,
        symbol: str = "XAUUSD"
    ) -> Dict[str, Any]:
        """
        Merge overlapping timestamps and compute statistical basis difference.
        Basis = MT5_Close - Dukascopy_Close
        Spread_Diff = MT5_Spread - Dukascopy_Spread
        """
        # Ensure timestamp is UTC datetime index
        d1 = df_dukascopy[["timestamp", "open", "high", "low", "close", "spread"]].copy()
        d2 = df_mt5[["timestamp", "open", "high", "low", "close", "spread"]].copy()

        d1 = d1.rename(columns={
            "close": "close_duka",
            "spread": "spread_duka"
        })
        d2 = d2.rename(columns={
            "close": "close_mt5",
            "spread": "spread_mt5"
        })

        merged = pd.merge(d1, d2, on="timestamp", how="inner")
        if merged.empty:
            return {
                "status": "NO_OVERLAPPING_TIMESTAMPS",
                "symbol": symbol,
                "dukascopy_count": len(df_dukascopy),
                "mt5_count": len(df_mt5)
            }

        price_diff = merged["close_mt5"] - merged["close_duka"]
        spread_diff = merged["spread_mt5"] - merged["spread_duka"]

        stats = {
            "symbol": symbol,
            "comparison_timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "overlapping_observations": len(merged),
            "price_difference_usd": {
                "mean": float(np.round(price_diff.mean(), 3)),
                "std": float(np.round(price_diff.std(), 3)),
                "min": float(np.round(price_diff.min(), 3)),
                "max": float(np.round(price_diff.max(), 3)),
                "mae": float(np.round(np.abs(price_diff).mean(), 3))
            },
            "spread_comparison_usd": {
                "dukascopy_median_spread": float(np.round(merged["spread_duka"].median(), 3)),
                "mt5_median_spread": float(np.round(merged["spread_mt5"].median(), 3)),
                "mean_spread_difference": float(np.round(spread_diff.mean(), 3))
            },
            "methodology_notes": [
                "Dukascopy feed represents interbank spot metal quotes with M1 bar-close spread proxies.",
                "MT5 feed represents broker-specific CFD/spot execution quotes with broker markups.",
                "Execution backtests must prioritize MT5 broker data over Dukascopy to prevent underestimating friction."
            ]
        }
        return stats

    def export_comparison_report(self, stats: Dict[str, Any], filename: str = "dukascopy_vs_mt5.md") -> Path:
        """Export provider comparison audit report in markdown format."""
        out_path = self.reports_dir / filename
        p_diff = stats.get("price_difference_usd", {})
        s_comp = stats.get("spread_comparison_usd", {})

        md = f"""# Market Data Provider Comparison Audit: Dukascopy vs. MetaTrader 5

- **Target Instrument**: {stats.get('symbol', 'XAUUSD')}
- **Audit Timestamp**: `{stats.get('comparison_timestamp_utc')}`
- **Overlapping Samples Evaluated**: {stats.get('overlapping_observations', 0):,}

---

### 1. Close Price Difference (MT5 Broker Quote - Dukascopy Spot)
- **Mean Difference**: ${p_diff.get('mean', 0.0):.3f} / oz
- **Mean Absolute Error (MAE)**: ${p_diff.get('mae', 0.0):.3f} / oz
- **Standard Deviation**: ${p_diff.get('std', 0.0):.3f}
- **Maximum Deviation**: ${p_diff.get('max', 0.0):.3f} / oz

### 2. Bid-Ask Spread Comparison (USD/oz)
- **Dukascopy Median Spread**: ${s_comp.get('dukascopy_median_spread', 0.0):.3f}
- **MT5 Broker Median Spread**: ${s_comp.get('mt5_median_spread', 0.0):.3f}
- **Mean Spread Markup**: ${s_comp.get('mean_spread_difference', 0.0):.3f}

### 3. Execution & Strategy Directives
- **Zero-Contamination Invariant**: Dukascopy historical data and MT5 broker data are stored in isolated namespaces (`data/raw/dukascopy/` vs `data/raw/mt5/`).
- **Execution Priority**: In-sample research models may be trained on long-range Dukascopy data, but execution validation and forward testing must strictly evaluate against the actual broker's MT5 feed.
"""
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(md)

        # Also write JSON companion
        json_path = self.reports_dir / filename.replace(".md", ".json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2)

        return out_path
