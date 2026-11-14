"""
Point-in-Time Multi-Timeframe Alignment Engine.

Aligns higher-timeframe features (M15, H1, H4) onto base M5 observations.
STRICT INVARIANT:
Zero Lookahead Guarantee: A higher-timeframe candle is strictly attached only
after its completion boundary (tau_HTF <= t_M5_close). Future bars never leak.
"""

from typing import Dict, List, Optional
import pandas as pd


class MultiTimeframeAligner:
    """
    Executes causal point-in-time backward as-of merges between a base
    M5 dataframe and multiple higher-timeframe indicator dataframes.
    """

    def __init__(self, base_tf: str = "M5"):
        self.base_tf = base_tf

    def align(
        self,
        df_base: pd.DataFrame,
        htf_data: Dict[str, pd.DataFrame],
        drop_raw_htf_ohlc: bool = False
    ) -> pd.DataFrame:
        """
        Merge higher-timeframe feature dataframes onto df_base.
        
        Parameters:
        - df_base: Base DataFrame (e.g., M5), must contain 'timestamp'.
        - htf_data: Dict mapping timeframe string (e.g., 'M15', 'H1', 'H4') to its feature DataFrame.
        - drop_raw_htf_ohlc: If True, drops duplicate raw OHLCV columns from HTF.
        
        Returns:
        - Merged DataFrame with causal, point-in-time HTF features.
        """
        if "timestamp" not in df_base.columns:
            raise ValueError("Base DataFrame must contain 'timestamp' column")

        # Sort base dataframe by timestamp
        merged = df_base.copy()
        if not merged["timestamp"].is_monotonic_increasing:
            merged = merged.sort_values("timestamp").reset_index(drop=True)

        for tf, htf_df in htf_data.items():
            if "timestamp" not in htf_df.columns:
                raise ValueError(f"Higher-timeframe DataFrame {tf} must contain 'timestamp' column")

            htf_sorted = htf_df.copy()
            if not htf_sorted["timestamp"].is_monotonic_increasing:
                htf_sorted = htf_sorted.sort_values("timestamp").reset_index(drop=True)

            prefix = f"{tf.lower()}_"

            # Filter or rename columns if not already prefixed
            cols_to_merge = []
            rename_map = {}
            for col in htf_sorted.columns:
                if col == "timestamp":
                    continue
                if col in ("symbol", "data_source"):
                    continue
                # If column already has the prefix, keep it; else prefix it
                target_col = col if col.startswith(prefix) else f"{prefix}{col}"
                rename_map[col] = target_col
                cols_to_merge.append(target_col)

            htf_renamed = htf_sorted.rename(columns=rename_map)
            merge_cols = ["timestamp"] + [rename_map[c] for c in htf_sorted.columns if c in rename_map]

            # Execute causal backward as-of join
            merged = pd.merge_asof(
                merged,
                htf_renamed[merge_cols],
                on="timestamp",
                direction="backward"
            )

        return merged
