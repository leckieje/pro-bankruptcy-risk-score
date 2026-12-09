# WSJ Pro Bankruptcy Monitor

A machine-learning tool that estimates the probability of a publicly traded company entering financial distress within the next two quarters (6 months). Built for financial journalists, credit analysts, and research analysts tracking early warning signals.

---

## What It Predicts

The monitor produces a single output per company: a **Distress Probability** from 0% to 100%, representing the model's confidence that the company will transition into financial distress in the near term.

It uses a **two-model system**, because the Altman Z-Score — the primary distress metric for non-financial companies — structurally misclassifies financial institutions (banks routinely carry ~90% leverage ratios, which the Z-Score interprets as extreme distress even for healthy firms):

**Main model** (~1,560 non-financial companies scored): Predicts Z-Score zone transitions — the likelihood a company currently above the Altman Z-Score distress threshold (Z > 1.81) will fall below it within two quarters. This is a proxy for financial distress, not a bankruptcy prediction, and because the Z-Score is also an input, part of the model's accuracy comes from companies already close to the line (see [Validation](#validation)).

**Financial sector model** (~600 companies scored — banks, insurance, REITs, other financial): Uses sector-specific distress definitions, all calculated from reported financials:

| Sector | Distress Definition |
|--------|-------------------|
| Banks | ROA < -0.5% OR Loan Loss Provisions/Loans > 0.5% (quarterly). NPL Ratio (non-performing loans / gross loans), Texas Ratio and Reserve Ratio (loan loss allowance / gross loans) are shown but not used in the label (adding NPL to the label is being tested) |
| Insurance | 2 consecutive quarters of negative NI/NPE (Combined Ratio not used: our calculation does not reconcile with reported values) |
| REITs | Interest Coverage < 1.5x AND Debt/Assets > 65% |
| Other Financial | ROA < -1% AND negative net income |

Financial companies are excluded from the main model's training and scoring.

---

## How the Models Work

### Architecture

| Component | Main Model | Financial Model |
|-----------|-----------|----------------|
| Algorithm | Random Forest + Gradient Boosting ensemble | XGBoost + Random Forest ensemble |
| Universe | ~906 non-financial companies | ~258 financial companies |
| Lookback window | 6 quarters | 6 quarters |
| Target | Z-Score zone transition (Z > 1.81 → Z ≤ 1.81) | Sector-specific distress entry |
| Class weighting | None | None (tested: up-weighting distress 3× gave the same AUC but inflated probabilities) |

### Feature Engineering

Each model engineers features from a **6-quarter lookback window** per indicator: current value, mean, trend slope, minimum, maximum, volatility, distance from distress threshold, and interaction terms. This produces ~56 features for the main model and ~80 for the financial model.

**Main model indicators:**

| Indicator | Category |
|-----------|----------|
| Altman Z-Score | Composite financial health |
| Quick Ratio | Liquidity |
| EBIT / Total Assets | Profitability (EBIT = reported Operating Income; EBITDA = Operating Income + D&A, our calculation) |
| Debt / EBITDA | Leverage |
| Total Liabilities / Total Assets | Leverage |
| Factiva Sentiment Signals | Market signal |

**Financial model feature groups:** ROA and net income trajectory, leverage and equity ratio, loan loss provisions / NIM (banks), loan-to-deposit ratio and efficiency ratio (banks), underwriting margin and reserve leverage (insurance), debt service coverage and Debt/EBITDA (REITs), plus ROA × leverage interaction terms.

---

## Validation

Both models are validated with **walk-forward temporal backtesting**: for each quarter, a model is trained only on outcomes that were already known at that point, then scores that quarter. The score is compared with what actually happened over the next two quarters. Data is never split randomly. (`model/backtest.py`; results in `model/data/backtest_metrics.json`.)

The validation was rebuilt in December 2026 after an audit found problems that inflated the original figures:

- the training window included one quarter of future outcomes (fixed)
- companies that stopped reporting were counted as "stayed healthy" (now excluded as unknown)
- delisted companies were missing from the history (survivorship bias; now included)
- full-year figures were stored as quarterly values and multiplied by 4, inflating Z-Scores (fixed)
- market cap was today's value rather than the quarter-end value (fixed)

### Performance (honest walk-forward, Q4 2021 – Q1 2026)

**Main model (non-financial):** 28,452 company-quarters; 3,076 crossed into the distress zone (10.8% base rate).

| Check | AUC | PR-AUC | What it means |
|-------|-----|--------|---------------|
| Model | **0.885** | 0.48 | Ranks companies that will cross Z = 1.81 well above those that won't |
| Z-Score alone | 0.71 | 0.32 | Baseline: the model adds substantially to the current Z-Score |
| Z level + Z trend only (logistic, walk-forward) | 0.69 | 0.28 | Skeptic's baseline: the model is much more than "Z is falling" |
| **Grey zone only (1.81 < Z ≤ 3), model** | **0.82** | 0.52 | The harder test, where the outcome is genuinely uncertain (21% base rate) |
| Grey zone, Z-Score alone | 0.74 | 0.44 | |
| Grey zone, Z level + Z trend | 0.64 | 0.37 | |
| Shuffled labels | 0.48 | 0.12 | Sanity check: near chance, so the pipeline does not leak outcomes |
| Trained without delisted companies | 0.883 | 0.48 | Survivorship has a negligible effect on accuracy |
| Old walk-forward (one quarter of label overlap) | 0.896 | 0.53 | The leak that was fixed was worth about 1 AUC point |

The pooled figures above also penalize a baseline whose probability level drifts from quarter to quarter. Averaging the AUC **within each quarter** (18 quarters) gives: model 0.89, Z level + trend 0.73, Z alone 0.72; in the grey zone, model 0.82, Z alone 0.74, Z level + trend 0.74. The model beats the Z level + trend baseline in the grey zone in all 18 quarters.

Calibration: average predicted probability 11.4% vs. 10.8% actual; Brier score 0.071. Within the grey zone, low and mid scores run slightly low (a 25% score corresponds to about 31% actual) and scores above 50% run slightly high (65% predicted, 59% actual). The probabilities are reliable for tiers, not as precise point estimates.

**How to read the 0.885.** The target is *the Altman Z-Score falling below 1.81 within two quarters*, and the model's inputs include the Z-Score itself, its trend and the ratios it is built from. Some of the 0.885 therefore comes from easy cases: companies already just above 1.81 and falling. The grey-zone result is the fairest single measure: where the call is genuinely uncertain, the model scores 0.82 against 0.74 for Z alone, clearly above the 0.75 bar set for a public claim. The defensible public claim is that the model **identifies companies likely to enter the Z-Score distress zone, and beats the Z-Score where the call is uncertain**, not that it predicts bankruptcy. The overall 0.885 should not be quoted without this context.

Earlier versions of this README reported AUC 0.933 and PR-AUC 0.354 (3.3% base rate). Those figures came from the flawed pipeline described above and should not be used. The PR-AUC values are not directly comparable: the corrected Z-Scores put more companies near the threshold, which raises the base rate and, with it, PR-AUC.

**Financial sector model:** 10,673 company-quarters; 455 entered sector-specific distress (4.3% base rate).

| Check | AUC | PR-AUC |
|-------|-----|--------|
| Model | **0.82** | 0.23 |
| ROA alone | 0.57 | 0.10 |
| Without sentiment | 0.82 | 0.23 |
| Shuffled labels | 0.46 | 0.04 |

Sentiment adds little to the financial model (0.819 vs 0.816). The model is unweighted: an up-weighted version (3×) ranked the same but inflated every probability. Even unweighted, high scores are overconfident: companies scored 30–50% entered distress about 26% of the time, and above 50% about 36%. Of companies in the Warning tier (≥ 30%), 29% entered distress; Alert or above (≥ 15%) catches 46% of all distress cases. Treat financial-model probabilities as a ranking, not a calibrated chance. A walk-forward calibration step (Platt and isotonic) was tested against a rule fixed in advance (lower Brier and calibration error, at most 0.005 AUC lost, better in most years) and rejected: both lowered AUC by about 0.02 and neither reduced calibration error, because the high-score overconfidence varies from year to year and a mapping learned from past years does not carry forward. Raw scores are kept; the test is re-run with each backtest (`financial_calibration_test` in `backtest_metrics.json`). Previously reported figures (AUC 0.884; per-sector 0.80–0.94) came from a version with calendar misalignment and broker-estimate inputs, and should not be used.

### Known limitations of the validation

- **Restated data, not point-in-time.** LSEG provides the latest restated financials, not what was published at the time. Restatements are uncommon, but they could flatter results slightly.
- **Partial survivorship coverage.** 271 delisted US companies are included in training and validation (from LSEG's inactive-equity screen). LSEG's coverage of delistings is incomplete, so some failed companies are still missing.
- **The target is a Z-Score zone, not bankruptcy.** See below.

---

## What This Is Not

- **Not a bankruptcy predictor.** The model predicts entry into financial distress zones, not bankruptcy filing. Many companies remain in distress for extended periods without filing. Bankruptcy involves legal, strategic, and market-access factors beyond financial ratios.
- **Not investment advice.** For informational and journalistic purposes only. Does not constitute a buy, sell, or hold recommendation.
- **Not real-time.** Financial data updates quarterly. Probabilities are static between updates, even if a company's situation changes rapidly.
- **Not infallible.** Many flagged companies will not enter distress; the model aims to catch deterioration early and accepts false alarms. Probabilities are calibrated on average (about 10% predicted vs. 10% actual), not guaranteed for any single company.
- **Not explanatory.** The model identifies statistical patterns associated with distress transitions. It does not explain why a company is deteriorating. The indicator breakdown shows which inputs contribute most, but correlation is not causation.
- **Not universal.** Companies with fewer than 6 quarters of financial history, no Z-Score data, or quarter-end market cap below $5M are excluded from scoring, as are SPACs and shell companies.

---

## Data Sources

| Data | Provider |
|------|----------|
| Financial statements (balance sheet, income statement, cash flow) | LSEG |
| Market data (market cap, price) | LSEG |
| Bank-specific data (loan loss provisions and allowances, gross loans, deposits, NIM) | LSEG |
| Insurance-specific data (combined ratio, net premiums earned) | LSEG |
| REIT-specific data (debt service, interest coverage) | LSEG |
| Sentiment signals (article counts, sentiment scores, weekly change) | Factiva Sentiment Signals |

---

## Operations and Monitoring

The pipeline runs as three Cloud Run jobs (`api-data-pull/cloud/deploy.sh`, schedules in `cloud/scheduler.yaml`). The quarterly panel and run-to-run state are kept in GCS between runs (`api-data-pull/gcs_sync.py`).

| Job | When | What it does |
|-----|------|--------------|
| `financial` | Monthly (15th) | Rebuilds the latest 3 quarters from LSEG + Factiva (`build_quarterly_panel.py --recent 3`), then runs the sanity check of our ratios against LSEG's |
| `model-regen` | Monthly (16th) | Retrains both models, scores the latest quarter, runs the **input drift check** and the validation gates; publishes only if validation passes |
| `monitor` | Quarterly (20th of Feb / May / Aug / Nov) | Re-runs the honest walk-forward backtest and raises **monitoring alerts** |

- **Drift check** (`model/drift.py`): compares the latest quarter's model inputs with the previous 8 quarters. It warns when an indicator's distribution shifts (PSI > 0.25), its coverage falls by more than 15 percentage points (for example, sentiment missing), or the universe changes by more than 15%.
- **Monitoring alerts** (`model/monitor.py`): main AUC below 0.85, grey-zone AUC below 0.78 or less than 0.04 above Z alone, financial AUC below 0.78, shuffled-label AUC above 0.56 (possible leakage), main calibration off by more than 2 points, or any AUC falling more than 0.02 since the previous backtest.
- Both only warn; alerts go to the run log and the email report.

---

## Tech Stack

- **Frontend**: React + Vite
- **Visualization**: Recharts
- **Data parsing**: PapaParse
- **State**: Immer
- **Data pipeline**: Python (pandas, numpy, scikit-learn)
- **Deployment**: GitHub Pages (auto-deploys on push to `main`)
