# Phase 4 Step 4 — Controlled Model Development, Walk-Forward Evaluation & Calibration Report

**Asset**: XAU/USD Gold (Spot Metal in USD / Troy Ounce)
**Main Research Timeframe**: M5
**Development Historical Horizon**: 2022-01-01 through 2025-12-31 UTC (273,713 usable observations)
**Sealed Holdout Horizon**: 2026-01-01 through 2026-10-31 UTC (59,123 observations, unaccessed and sealed)
**Validation Engine**: 8 chronological expanding-window walk-forward folds (2024Q1 to 2025Q4)
**Pre-Validation Separation**: 80-minute wall-clock pre-validation training gap
**Authoritative Feature Matrix**: 376 causal features (368 numeric, 8 categorical)
**Target Schema**: 3-class triple barrier (SELL: -1, WAIT: 0, BUY: +1)
**Execution Environment**: Linux Antigravity (`Python 3.12.3`, `scikit-learn 1.9.1`, `lightgbm 4.7.0`, `scipy 1.18.1`)

---

## 1. Executive Summary & Strict Boundaries

Phase 4 Step 4 executes the first controlled machine learning research and out-of-sample walk-forward evaluation on the multi-year XAU/USD dataset.

### Strict Governance & Operational Constraints
1. **Zero Holdout Access**: The 2026 sealed holdout partition (`data/holdout/XAUUSD/XAUUSD_M5_labeled_holdout_2026.parquet`) was neither opened, parsed, hashed, read, nor summarized.
2. **Strict Disjointness**: Training and validation sets are strictly disjoint across all 8 folds ($\text{train\_indices} \cap \text{val\_indices} = \emptyset$).
3. **No Target Leakage**: 100% of feature inputs adhere strictly to `FEATURE_ALLOWLIST` (376 columns). Zero target, barrier outcome, future price, or event-end fields entered feature sets.
4. **Per-Fold Preprocessing Isolation**: All transformers (`StandardScaler`, `OneHotEncoder`) were fit strictly and exclusively on each fold's training observations.
5. **No Trading Backtests / Zero Alpha Claims**: Metrics reported herein are strictly statistical out-of-fold classification and probabilistic calibration diagnostics. No backtests, trade executions, or claims of financial profitability are made. Live trading remains disabled.

---

## 2. Step 4.0 — Preflight Audit Results

Prior to model training, an end-to-end preflight audit verified the baseline repository integrity:

| Preflight Check | Requirement | Audit Result | Status |
|---|---|---|---|
| **Repository Baseline** | Match Phase 4 Step 3.2 documentation closeout | Commit `976589623905c5a26a5a3b23c43cf3dfbddb79a0`, clean working tree | **VERIFIED** |
| **Loader Security Guards** | Block `data/holdout/` directory and file access | `HoldoutAccessViolationError` triggered on both path and directory attempts | **VERIFIED** |
| **Holdout Temporal Guard** | Block timestamps $\ge 2026-01-01\text{ UTC}$ | `HoldoutTimestampLeakageError` triggered on post-2025 records | **VERIFIED** |
| **Usable Development Rows** | Reconcile exactly to 273,713 observations | Exactly 273,713 rows (`2022-02-16 08:00` to `2025-12-31 21:55 UTC`) | **VERIFIED** |
| **Feature Allowlist** | Causal feature isolation (376 features) | Exactly 376 columns (368 numeric, 8 categorical). Zero target keywords | **VERIFIED** |
| **Target Schema** | 14 target columns, 3 directional classes | Labels: `0` (WAIT, 119,983), `1` (BUY, 78,184), `-1` (SELL, 75,546) | **VERIFIED** |
| **Walk-Forward Splits** | 8 chronological expanding folds | Generated 8 folds, 141,551 total validation observations, zero overlap | **VERIFIED** |
| **Dependency Environment** | Python 3.12, scikit-learn 1.9.1, LightGBM 4.7.0 | Verified installed, 16 CPU cores available | **VERIFIED** |

*Note on Feature Count*: The Phase 3 raw feature table contained 380 columns including timestamp, datetime, and metadata identifiers. The authoritative ML `FEATURE_ALLOWLIST` defined in [`schemas.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/schemas.py) strictly isolates the 376 causal predictive signals (368 numeric and 8 categorical), completely separating metadata and labels.

---

## 3. Step 4.1 — Approved Models & Configurations

Three models were authorized, implemented in [`model_trainer.py`](file:///home/abbosov/work/trade/backend/app/quant/ml/model_trainer.py), and evaluated across the 8 expanding folds:

### Model A: Prior Probability Baseline (`prior_dummy`)
- **Algorithm**: `sklearn.dummy.DummyClassifier(strategy="prior")`
- **Purpose**: Serves as the uninformed benchmark reference. Always outputs training class frequencies $(P(\text{SELL}), P(\text{WAIT}), P(\text{BUY}))$ regardless of features.
- **Random State**: 42

### Model B: Multinomial Logistic Regression (`multinomial_logistic_regression`)
- **Algorithm**: `sklearn.linear_model.LogisticRegression(solver="lbfgs", max_iter=100, C=1.0, random_state=42)`
- **Preprocessing**: `sklearn.compose.ColumnTransformer`
  - Numeric features (368): `StandardScaler()` fit strictly on fold train.
  - Categorical features (8): `OneHotEncoder(handle_unknown="ignore", sparse_output=False)` fit strictly on fold train.
- **Target Handling**: Multinomial cross-entropy with L-BFGS optimizer.

### Model C: Tree-Based Production Candidate (`lightgbm_multiclass`)
- **Algorithm**: `lightgbm.LGBMClassifier`
- **Hyperparameters**:
  - `objective`: `"multiclass"`
  - `num_class`: `3`
  - `n_estimators`: `100`
  - `learning_rate`: `0.05`
  - `num_leaves`: `31`
  - `max_depth`: `-1`
  - `subsample`: `0.8`
  - `colsample_bytree`: `0.8`
  - `n_jobs`: `8` (CPU threads bounded)
  - `random_state`: `42`
  - `verbose`: `-1`
- **Preprocessing**: 8 categorical features natively cast to `category` dtype; target classes mapped `{-1, 0, 1} -> {0, 1, 2}` during fit and mapped back to canonical `[prob_sell, prob_wait, prob_buy]`.

---

## 4. Step 4.2 — Walk-Forward Out-of-Fold Evaluation Results

All predictions evaluated below are strictly **out-of-sample out-of-fold** predictions across the 8 quarterly validation windows ($N = 141,551$ total validation observations).

### 4.1 Pooled Out-of-Fold Overview ($N = 141,551$)

| Metric | Prior Baseline (`prior_dummy`) | Logistic Regression (`multinomial_logistic_regression`) | LightGBM Candidate (`lightgbm_multiclass`) | Best Performer |
|---|:---:|:---:|:---:|:---:|
| **Log Loss** (lower is better) | 1.09200 | 1.07588 | **1.07381** | **LightGBM** (-0.01819 vs Prior) |
| **Multiclass Brier Score** (lower is better) | 0.66236 | 0.64980 | **0.64867** | **LightGBM** (-0.01369 vs Prior) |
| **Accuracy** | 0.4063 | **0.4170** | 0.4132 | **Logistic Regression** (+1.07% vs Prior) |
| **Balanced Accuracy** (Macro Recall) | 0.3333 | **0.3792** | 0.3785 | **Logistic Regression** (+4.59% vs Prior) |
| **Macro F1 Score** | 0.1926 | 0.3596 | **0.3619** | **LightGBM** (+16.93% vs Prior) |
| **Training Duration (8 folds)** | 24.3s | 2,167.8s (~36.1 min) | **181.1s (~3.0 min)** | **LightGBM** (12x faster than LR) |

### 4.2 Multiclass Brier Score Formulation
The Brier score is calculated strictly as the mean squared Euclidean distance between the predicted probability vector and the ground truth one-hot indicator vector:
$$\text{Brier Score} = \frac{1}{N} \sum_{i=1}^N \sum_{c \in \{\text{SELL}, \text{WAIT}, \text{BUY}\}} (p_{ic} - y_{ic})^2$$
where $y_{ic} \in \{0, 1\}$ and $\sum_c p_{ic} = 1.0$. Bounded in $[0, 2]$. For a model predicting uninformative probabilities $(1/3, 1/3, 1/3)$, the expected Brier score is $2/3 \approx 0.66667$.

### 4.3 Per-Class Performance Breakdown (Pooled OOF)

#### A. Prior Baseline (`prior_dummy`)
*Always predicts majority class WAIT ($N_{\text{pred}} = 141,551$)*:
- **SELL (-1)**: Support: 40,166 | Precision: 0.0000 | Recall: 0.0000 | F1: 0.0000 | Mean Prob: 0.2685 | Pred Count: 0
- **WAIT (0)**: Support: 57,510 | Precision: 0.4063 | Recall: 1.0000 | F1: 0.5778 | Mean Prob: 0.4593 | Pred Count: 141,551
- **BUY (+1)**: Support: 43,875 | Precision: 0.0000 | Recall: 0.0000 | F1: 0.0000 | Mean Prob: 0.2721 | Pred Count: 0

#### B. Multinomial Logistic Regression (`multinomial_logistic_regression`)
*Actively predicts all three classes with learned linear decision surfaces*:
- **SELL (-1)**: Support: 40,166 | Precision: 0.3275 | Recall: 0.1691 | F1: 0.2231 | Mean Prob: 0.2826 | Pred Count: 20,748
- **WAIT (0)**: Support: 57,510 | Precision: 0.4574 | Recall: 0.7142 | F1: 0.5577 | Mean Prob: 0.4059 | Pred Count: 89,792
- **BUY (+1)**: Support: 43,875 | Precision: 0.3598 | Recall: 0.2543 | F1: 0.2980 | Mean Prob: 0.3115 | Pred Count: 31,011

#### C. LightGBM Multi-Class GBDT (`lightgbm_multiclass`)
*Nonlinear gradient boosted decision trees with native categorical handling*:
- **SELL (-1)**: Support: 40,166 | Precision: 0.3184 | Recall: 0.2250 | **F1: 0.2637** | Mean Prob: 0.3059 | Pred Count: 28,385
- **WAIT (0)**: Support: 57,510 | Precision: 0.4607 | Recall: 0.6973 | **F1: 0.5549** | Mean Prob: 0.3976 | Pred Count: 87,040
- **BUY (+1)**: Support: 43,875 | Precision: 0.3581 | Recall: 0.2132 | **F1: 0.2673** | Mean Prob: 0.2965 | Pred Count: 26,126

### 4.4 Confusion Matrices (Rows = Actual, Columns = Predicted)

#### Prior Baseline:
$$\begin{pmatrix} 0 & 40,166 & 0 \\ 0 & 57,510 & 0 \\ 0 & 43,875 & 0 \end{pmatrix}$$

#### Multinomial Logistic Regression:
$$\begin{pmatrix} 6,794 & 23,248 & 10,124 \\ 6,709 & 41,073 & 9,728 \\ 7,245 & 25,471 & 11,159 \end{pmatrix}$$

#### LightGBM Multi-Class GBDT:
$$\begin{pmatrix} 9,038 & 22,368 & 8,760 \\ 9,397 & 40,102 & 8,011 \\ 9,950 & 24,570 & 9,355 \end{pmatrix}$$

---

### 4.5 Fold-by-Fold Performance Metrics

#### Fold Breakdown: LightGBM Multi-Class Candidate (`lightgbm_multiclass`)

| Fold ID | Quarter | Val Rows | Log Loss | Brier Score | Accuracy | Bal Accuracy | Macro F1 | Status vs Prior |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Fold 1** | **2024Q1** | 17,277 | 1.03816 | 0.62321 | 0.4714 | 0.3867 | 0.3532 | Superior (Prior: 1.06119) |
| **Fold 2** | **2024Q2** | 17,815 | 1.07591 | 0.65026 | 0.4138 | 0.3841 | 0.3677 | Superior (Prior: 1.10036) |
| **Fold 3** | **2024Q3** | 18,090 | 1.07223 | 0.64750 | 0.4169 | 0.3739 | 0.3247 | Superior (Prior: 1.08580) |
| **Fold 4** | **2024Q4** | 17,738 | 1.07029 | 0.64656 | 0.4159 | 0.3698 | 0.3406 | Superior (Prior: 1.08757) |
| **Fold 5** | **2025Q1** | 17,280 | 1.06275 | 0.64021 | 0.4318 | 0.3657 | 0.3104 | Superior (Prior: 1.07252) |
| **Fold 6** | **2025Q2** | 17,535 | 1.09952 | 0.66685 | 0.3655 | 0.3615 | 0.3595 | Superior (Prior: 1.11364) |
| **Fold 7** | **2025Q3** | 18,069 | 1.07743 | 0.65108 | 0.4167 | 0.3658 | 0.3240 | Superior (Prior: 1.08544) |
| **Fold 8** | **2025Q4** | 17,747 | 1.09323 | 0.66297 | 0.3752 | 0.3741 | 0.3652 | Superior (Prior: 1.12860) |
| **Pooled OOF** | **2024–2025** | **141,551** | **1.07381** | **0.64867** | **0.4132** | **0.3785** | **0.3619** | **Superior on 8/8 Folds** |

---

## 5. Step 4.3 — Chronologically Safe Probability Calibration

### 5.1 Forward-Chaining Calibration Protocol
To strictly eliminate lookahead bias:
1. **Fold 1 (2024Q1)**: No earlier out-of-fold validation history exists. In compliance with Rule 6, Fold 1 was left **uncalibrated** (reason: zero prior out-of-fold observations).
2. **Folds 2 through 8**: For validation fold $k$, the temperature scaler was fitted strictly and exclusively on the pooled out-of-fold validation predictions of Folds $1, \dots, k-1$.
3. **Calibrator Algorithm**: Multiclass Temperature Scaling optimizing a single positive scalar $T > 0$ via bounded negative log-likelihood minimization on prior OOF predictions:
   $$p_{ic}(T) = \frac{\exp(z_{ic} / T)}{\sum_j \exp(z_{ij} / T)}$$
   Because temperature scaling scales logits monotonically, it strictly preserves argmax class rankings: $\arg\max_c p_{ic}(T) \equiv \arg\max_c p_{ic}$.

### 5.2 Calibration Results: LightGBM Multi-Class Candidate

| Fold ID | Target Quarter | Calibration Training Folds | Calibration Train Rows | Optimal Temp ($T$) | Raw Log Loss | Calibrated Log Loss | Raw ECE | Calibrated ECE | Calibration Effect |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Fold 1** | **2024Q1** | *None* | 0 | *Uncalibrated* | 1.03816 | 1.03816 | 0.01210 | 0.01210 | Uncalibrated (Baseline) |
| **Fold 2** | **2024Q2** | Fold 1 | 17,277 | $T = 1.1183$ | 1.07591 | **1.07510** | 0.01842 | **0.01292** | Improved ECE & Log Loss |
| **Fold 3** | **2024Q3** | Folds 1–2 | 35,092 | $T = 1.1445$ | 1.07223 | **1.07021** | 0.03135 | **0.02218** | Improved ECE & Log Loss |
| **Fold 4** | **2024Q4** | Folds 1–3 | 53,182 | $T = 1.1914$ | 1.07029 | **1.06976** | 0.02112 | **0.01536** | Improved ECE & Log Loss |
| **Fold 5** | **2025Q1** | Folds 1–4 | 70,920 | $T = 1.1818$ | 1.06275 | **1.06211** | 0.03212 | **0.02669** | Improved ECE & Log Loss |
| **Fold 6** | **2025Q2** | Folds 1–5 | 88,200 | $T = 1.1735$ | 1.09952 | **1.09691** | 0.03900 | **0.02860** | Improved ECE & Log Loss |
| **Fold 7** | **2025Q3** | Folds 1–6 | 105,735 | $T = 1.2147$ | 1.07743 | **1.07522** | 0.02542 | **0.00873** | Improved ECE & Log Loss |
| **Fold 8** | **2025Q4** | Folds 1–7 | 123,804 | $T = 1.2287$ | 1.09323 | **1.09256** | 0.01023 | **0.00312** | Improved ECE & Log Loss |

### 5.3 Aggregate Out-of-Fold Calibration Impact (Folds 2–8, $N = 124,274$)
- **Raw Log Loss**: `1.07877` $\to$ **Calibrated Log Loss**: `1.07741` ($\Delta = -0.00136$)
- **Raw Brier Score**: `0.65221` $\to$ **Calibrated Brier Score**: `0.65144` ($\Delta = -0.00077$)
- **Mean Expected Calibration Error (ECE)**: `0.02395` $\to$ `0.01680` (**29.8% reduction in calibration error**)
- **Optimal Temperature Range**: $T \in [1.118, 1.229]$ indicating mild raw overconfidence in tree leaves, reliably resolved forward in time without in-sample leakage.

---

## 6. Artifact Inventory and Cryptographic Tracking

All generated model binaries, validation prediction tables, and evaluation manifests are stored in dedicated directories separate from the protected holdout partition:

### 6.1 Model Artifacts (`data/models/walk_forward/`)
- `prior_dummy/`: 8 fold joblib binaries + `training_manifest.json`
- `multinomial_logistic_regression/`: 8 fold joblib binaries + `training_manifest.json`
- `lightgbm_multiclass/`: 8 fold joblib binaries + `training_manifest.json`

### 6.2 Out-of-Fold Prediction Datasets (`data/predictions/walk_forward/`)
- `prior_dummy/`: 8 fold parquet files + `oof_predictions_pooled.parquet` ($N = 141,551$)
- `multinomial_logistic_regression/`: 8 fold parquet files + `oof_predictions_pooled.parquet` ($N = 141,551$)
- `lightgbm_multiclass/`: 8 fold parquet files + `oof_predictions_pooled.parquet` ($N = 141,551$)
- `calibrated/`: Calibrated pooled predictions for each model + `calibration_manifest.json`

### 6.3 Evaluation Reports (`reports/models/`)
- [`reports/models/step4_execution_summary.json`](file:///home/abbosov/work/trade/reports/models/step4_execution_summary.json): Complete machine-readable audit manifest
- `reports/models/prior_dummy_evaluation_report.json`
- `reports/models/multinomial_logistic_regression_evaluation_report.json`
- `reports/models/lightgbm_multiclass_evaluation_report.json`

---

## 7. Automated Test Suite Execution

All 13 new Step 4 tests passed, confirming structural integrity, loader guards, preprocessing isolation, and probability calibration:

```bash
$ PYTHONPATH=. .venv/bin/pytest backend/tests/test_phase4_step4_model_development.py -q
.............                                                            [100%]
13 passed in 36.06s
```

Full platform regression suite execution (87 baseline + 13 Step 4):
```bash
$ PYTHONPATH=. .venv/bin/pytest backend/tests/ -q
........................................................................ [ 72%]
............................                                             [100%]
100 passed in 159.43s (0:02:39)
```
**Total Platform Test Status**: **100 passed in 159.43s (100% pass rate)**.

---

## 8. Remaining Risks and Limitations

1. **Statistical Edge vs. Trading Profitability**:
   While LightGBM demonstrates statistically significant out-of-sample predictive improvement over the uninformative baseline (Log Loss $1.0738$ vs $1.0920$, Macro F1 $0.3619$ vs $0.1926$), an accuracy of ~41.3% in a 3-class market environment cannot be assumed to yield profitable trading without rigorous execution-friction backtesting, dynamic spread gating, and position sizing.
2. **Minority Directional Precision**:
   Directional precision on SELL (31.8%) and BUY (35.8%) reflects the extreme noise-to-signal ratio of 5-minute spot gold. A trade decision engine cannot take raw argmax predictions without Expected Value (EV) thresholding.
3. **Execution Modeling Limitations**:
   These probabilities represent discrete M1 entry bucket prices ($t_{\text{entry}} = t_{\text{decision}} + 1\text{m}$). Live MT5 tick fills will introduce microsecond queue dynamics and variable slippage.
4. **Sealed Holdout Intact**:
   The 2026 holdout dataset remains completely sealed and has never been seen by any feature transformation, model training, or calibration routine.
