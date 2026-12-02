# Reproducible Build Procedure: XAU/USD Research Dataset Revision 3

## 1. Overview & Purpose

This document provides the canonical, reproducible build procedure for the **XAU/USD Research Dataset Revision 3**.

Revision 3 is constructed deterministically from eight genuine Exness forward market collection sessions using the authoritative, committed [`ResearchDatasetBuilder`](../backend/app/market_data/research/builder.py). It operates entirely offline without relying on ephemeral scratch scripts.

---

## 2. Source Sessions Specification

Revision 3 aggregates exactly eight untracked forward collection sessions stored under `data/forward_market/exness/XAUUSD/sessions/`:

| # | Session Identifier | Collection UTC Window | Total Quotes | Replay Valid | Replay Quarantined | Replay Rejected | M1 Retained | M5 Retained |
|---|---|---|---|---|---|---|---|---|
| 1 | `fwd_exness_xauusd_20261117_111720_d9ff16` | 2026-11-17 11:17:20 – 11:38:15 | 1,392 | 1,392 | 0 | 0 | 20 | 3 |
| 2 | `fwd_exness_xauusd_20261117_124051_871b3d` | 2026-11-17 12:40:51 – 12:50:51 | 749 | 749 | 0 | 0 | 9 | 1 |
| 3 | `fwd_exness_xauusd_20261117_131922_a2d46f` | 2026-11-17 13:19:22 – 13:49:23 | 2,893 | 2,851 | 42 | 0 | 29 | 5 |
| 4 | `fwd_exness_xauusd_20261119_142618_444979` | 2026-11-19 14:26:18 – 14:26:20 | 1 | 1 | 0 | 0 | 0 | 0 |
| 5 | `fwd_exness_xauusd_20261119_142733_7d88fb` | 2026-11-19 14:27:33 – 14:37:33 | 1,099 | 1,097 | 2 | 0 | 9 | 1 |
| 6 | `fwd_exness_xauusd_20261120_172639_f8a030` | 2026-11-20 17:26:39 – 18:26:39 | 6,562 | 6,542 | 20 | 0 | 59 | 11 |
| 7 | `fwd_exness_xauusd_20261120_185635_b9ef65` | 2026-11-20 18:56:35 – 19:56:35 | 6,469 | 6,441 | 28 | 0 | 54 | 8 |
| 8 | `fwd_exness_xauusd_20261124_110031_20804d` | 2026-11-24 11:00:31 – 11:30:32 | 2,484 | 2,484 | 0 | 0 | 29 | 5 |
| **Total** | **8 Sessions** | — | **21,649** | **21,557** | **92** | **0** | **209** | **34** |

---

## 3. Builder Configuration & Invariants

Deterministic reconstruction requires the following parameters:

- **Replay Mode**: `DYNAMIC_QUOTE_VALIDATOR_RECOVERY`
  - Replays quotes through per-session isolated [`QuoteValidator`](../backend/app/market_data/forward/validator.py) instances.
  - Microstructure floor: `$0.25` minimum standard deviation; `$1.00` minimum price deviation.
  - Quarantine capacity: 50 candidate quotes; expiration: 60.0s.
- **Resampling**: Causal M1 and M5 aggregation via [`CausalBarResampler`](../backend/app/market_data/forward/resampler.py).
  - Minimum coverage ratio: `0.95` (95% continuous observation requirement).
  - Quote gap silence threshold: `15.0s`.
  - Zero lookahead, zero synthetic boundary imputation.
- **Classification & Governance**:
  - `confirmatory_evaluation_eligible = False`
  - `research_classification = "INSUFFICIENT_FOR_MODEL_TRAINING"`
  - `dataset_version = "3.0.0"`
  - `builder_version = "14.1.0"`

---

## 4. Canonical Python Execution Snippet

To reproduce the Revision 3 dataset artifacts directly from the repository environment:

```python
from pathlib import Path
from backend.app.market_data.research.builder import ResearchDatasetBuilder, DatasetVerifier

SESSION_IDS = [
    "fwd_exness_xauusd_20261117_111720_d9ff16",
    "fwd_exness_xauusd_20261117_124051_871b3d",
    "fwd_exness_xauusd_20261117_131922_a2d46f",
    "fwd_exness_xauusd_20261119_142618_444979",
    "fwd_exness_xauusd_20261119_142733_7d88fb",
    "fwd_exness_xauusd_20261120_172639_f8a030",
    "fwd_exness_xauusd_20261120_185635_b9ef65",
    "fwd_exness_xauusd_20261124_110031_20804d",
]

sessions_root = Path("data/forward_market/exness/XAUUSD/sessions")
session_dirs = [sessions_root / sid for sid in SESSION_IDS]

for timeframe, target_dir in [
    ("M1", Path("data/research_datasets/XAUUSD/M1/revision_3")),
    ("M5", Path("data/research_datasets/XAUUSD/M5/revision_3")),
]:
    builder = ResearchDatasetBuilder(
        symbol="XAUUSD",
        timeframe=timeframe,
        replay_mode="DYNAMIC_QUOTE_VALIDATOR_RECOVERY",
        min_research_coverage_ratio=0.95,
        dataset_version="3.0.0",
        confirmatory_evaluation_eligible=False,
        research_classification="INSUFFICIENT_FOR_MODEL_TRAINING",
    )
    dest, manifest = builder.build_dataset(session_dirs, output_dir=target_dir)
    res = DatasetVerifier.verify(dest, strict=True)
    print(f"Built and verified {timeframe} Revision 3 at {dest}: {res.row_count} rows")
```

---

## 5. Expected Output Checksums & Metrics

Reconstruction yields identical cryptographic outputs:

### 5.1 M1 Timeframe (Revision 3)
- **Directory**: `data/research_datasets/XAUUSD/M1/revision_3/`
- **Dataset ID**: `ds_xauusd_m1_8f3b22b07317d6c6`
- **Retained Complete Bars**: `209`
- **Parquet SHA-256**: `a37e034ae0d0d8b09096bd1d4322efde48b6269b5b1fb9065fd50d0f59277868`
- **Manifest SHA-256**: `9be765b080a1c44221e2167ce40949b0dbdd21d1446cd7c7e5de1ea5704b751e`
- **Exclusions SHA-256**: `f7236f0acfb1472fc829bd209aa703ce7e6a64108b4495d162ed75396053ea65`
- **Derived Classifications SHA-256**: `105841ed5a21f8dbcefa22e639e2bbbf80769b77a5b25fefc4cec36add9f339e`

### 5.2 M5 Timeframe (Revision 3)
- **Directory**: `data/research_datasets/XAUUSD/M5/revision_3/`
- **Dataset ID**: `ds_xauusd_m5_6e4730a0eb7b99a2`
- **Retained Complete Bars**: `34`
- **Parquet SHA-256**: `c2236ea818b44fe9e3959034526d64f72e9e1556baebc02cf2f88d5fdab0f67f`
- **Manifest SHA-256**: `8eb65b30a5036118128372cf136c0aac31ee8c0f002a4f074709d3e120f08b22`
- **Exclusions SHA-256**: `060c2ea2674bcdd04d4b51529b888f1508e66ec040b817d72ba838806a450647`
- **Derived Classifications SHA-256**: `105841ed5a21f8dbcefa22e639e2bbbf80769b77a5b25fefc4cec36add9f339e`
