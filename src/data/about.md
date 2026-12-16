# About the WSJ Pro Distress Monitor

## What This Is

The WSJ Pro Distress Monitor is a machine-learning-powered tool that estimates the probability of a publicly traded company entering financial distress within the next two quarters (6 months). It uses a **two-model system** to cover both non-financial companies (~906) and financial-sector companies (~258), each with domain-appropriate distress definitions.

The tool produces a single output per company: a **Distress Probability** from 0% to 100%, representing the model's confidence that the company will transition into its sector-appropriate distress state in the near term.

---

## What It Measures

### Non-Financial Companies (Main Model)

The main model predicts **Z-Score zone transitions** — specifically, the likelihood that a company currently above the Altman Z-Score distress threshold (Z > 1.81) will fall below it within two quarters.

This is distinct from identifying companies that are *already* in distress. Companies already in the Distress Zone are flagged separately and excluded from probability prediction, since the event the model forecasts has already occurred.

Falling into the Z-Score Distress Zone is a warning sign of financial stress, not a prediction of bankruptcy. Because the Z-Score is also one of the model's inputs, part of its accuracy comes from companies already close to the line; scores are most informative for companies further from it (see Model & Validation).

### Financial-Sector Companies (Sector Model)

The Z-Score structurally misclassifies financial companies — banks routinely carry Total Liabilities / Total Assets ratios of ~90%, which the Z-Score interprets as extreme distress even for healthy institutions. A separate model uses **sector-specific distress definitions**:

| Sector | Distress Definition |
|--------|-------------------|
| Banks | ROA < -0.5% OR Loan Loss Provisions/Loans > 0.5% (quarterly) |
| Insurance | 2 consecutive quarters of negative NI/NPE |
| REITs | Interest Coverage < 1.5x AND Debt/Assets > 65% |
| Other Financial | ROA < -1% AND negative net income |

All inputs are our own calculations from reported financials. NPL Ratio, Texas Ratio and Reserve Ratio are shown for banks but are not part of the distress definition; Combined Ratio is not used, and our Combined Ratio calculation does not reconcile with reported values.

### Main Model Indicators

The main model tracks six financial and market indicators per company:

| Indicator | Category | What It Captures |
|-----------|----------|-----------------|
| Altman Z-Score | Composite | Overall financial health (5-component formula) |
| Quick Ratio | Liquidity | Ability to meet short-term obligations without selling inventory |
| EBIT / Total Assets | Profitability | Operating return on assets (EBIT = reported operating income; EBITDA = operating income + D&A) |
| Debt / EBITDA | Leverage | Debt burden relative to earnings |
| Total Liabilities / Total Assets | Leverage | Overall indebtedness |
| Factiva Sentiment Signals | Market Signal | Media and news sentiment |

For each indicator, the model engineers features using a **6-quarter lookback window**: current value, mean, trend slope, minimum, maximum, and volatility — plus two derived features (distance from distress threshold, and Z-Score level × slope interaction). This produces approximately 56 features fed into the ensemble.

### Financial Model Indicators

The financial model uses sector-specific features engineered from a 6-quarter lookback:

| Feature Group | Sectors | What It Captures |
|--------------|---------|-----------------|
| ROA, Net Income trajectory | All | Profitability deterioration and earnings volatility |
| Leverage, Equity ratio | All | Capital adequacy and erosion trends |
| LLP/Loans ratio, NIM | Banks | Credit quality deterioration via loan loss provisioning |
| Loan/Deposit ratio, Efficiency | Banks | Funding stability and cost-to-income |
| Underwriting margin, Reserve leverage | Insurance | Underwriting profitability and reserve adequacy |
| Debt/EBITDA, Debt service coverage | REITs | Leverage relative to cash generation |
| Interaction terms (ROA × leverage, equity erosion) | All | Non-linear distress signals |

The financial model produces approximately 80 features including sector indicators, temporal statistics, and cross-term interactions.

---

## How to Use It

### Main View
- Companies are ranked by distress probability (highest risk first by default)
- Use the **Sort** dropdown to reorder by probability, Z-Score, or alphabetically
- Use the **Taxonomy Filter** to narrow by sector, sub-sector, or industry
- Row tinting reflects the probability tier: red for companies in distress or at high probability (50% or more), amber for elevated probability (30% or more) or a sharp one-quarter rise (10 points or more)

### Reading the Change Columns
All of these are measured in **percentage points of the model's distress probability**, not percent changes. A move from 10% to 15% is +5.0, not +50%.

| Column | What it shows |
|--------|---------------|
| **vs. Expected (pts)** | Our probability minus the distress rate historically seen at the company's current Z-Score. Positive means the model sees more risk than the Z-Score alone implies; negative means less |
| **QoQ (pts)** | Change in probability since the prior quarter. A rise of 10 points or more in one quarter is a sharp jump |
| **Trend (pts/qtr)** | The slope of a straight line fitted through the last six quarters of probability, roughly the average change per quarter. It smooths out a single unusual quarter |
| **Accel. (pts/qtr²)** | How fast the Trend itself is changing, from a curved fit through the same six quarters. Positive means the change is speeding up; negative means it is slowing |

**Reading Trend and Accel. together**:

| Trend | Accel. | Interpretation |
|-------|--------|----------------|
| Rising | Rising | Deterioration is speeding up — the strongest warning |
| Rising | Falling | Still getting worse, but more slowly; the climb may be levelling off |
| Falling | Falling | Improving, and improving faster |
| Falling | Rising | Still improving, but the improvement is slowing |

These describe recent history, not a forecast. Accel. is the noisiest of the four, so small values (roughly under ±2) are best treated as zero. Trend and Accel. need at least three quarters of history, QoQ needs two, and vs. Expected is blank for companies in distress or without a Z-Score.

### Company Detail View
Click any company row to open the detail view, which shows:

- **Probability Score**: The headline number — probability of entering distress within 2 quarters
- **Change Indicator**: Direction and magnitude vs. last quarter
- **Breakdown Bar**: Which indicators are contributing most to the probability (via SHAP values)
- **Projection Chart**: Historical probability trend with a 2-quarter forward projection cone (OLS center line with confidence bands)
- **Indicator Toggles**: Enable/disable individual indicators to see how the probability changes (precomputed for all 64 combinations — instant response)
- **Financial Data Table**: All available financial fields organized by category (9 sections, ~40 fields)

### Interpreting the Probability

| Range | Interpretation |
|-------|---------------|
| < 10% | Low risk — no signs of deterioration |
| 10–30% | Emerging risk — probability trending upward |
| 30–50% | Elevated risk — monitor closely |
| > 50% | High risk — significant probability of entering distress |

### Interpreting the Projection Cone

The shaded cone on the chart shows where the model expects the probability to land over the next two quarters. It is *not* a separate model — it is a trend extrapolation of the model's own output over time.

**Center line**: An Ordinary Least Squares (OLS) regression fitted to the most recent 4–6 quarters of probability values, projected forward 2 quarters. This represents the "most likely" trajectory if current trends continue. The line is dashed to distinguish it from historical actuals. If the trend slope is extreme (>15 percentage points per quarter), it is dampened by 50% to avoid wild extrapolations from short-term noise.

**Confidence band**: The shaded area around the center line represents forecast uncertainty. It widens as you move further into the future because predictions become less certain over time.

- For companies with 4+ quarters of history, the band is computed from that specific company's historical residuals — how much its actual probability deviated from its own trend in the past. The band is ±1.5× the residual standard deviation at Q+1 (one quarter out) and ±2.0× at Q+2 (two quarters out), corresponding roughly to an 80% confidence interval.
- For companies with less history (<4 quarters), the band falls back to the model's overall backtest standard deviation (approximately ±9 percentage points at Q+1, ±12 at Q+2).
- A minimum band width of ±3 percentage points at Q+1 and ±5 at Q+2 is always enforced — even very stable companies have irreducible forecast uncertainty.

**How to read it**:

| Cone Shape | Interpretation |
|-----------|---------------|
| Narrow and flat | Stable risk, low uncertainty — the company's probability has been consistent |
| Narrow and rising | Clear deterioration trend with high confidence |
| Wide | Volatile history — the company's probability has swung significantly between quarters |
| Cone includes 0% | Even the pessimistic projection doesn't reach meaningful risk levels |
| Cone crosses 30% | The upside scenario enters elevated-risk territory — warrants monitoring |

The cone is always clipped to 0–100% since probabilities cannot go negative or exceed certainty. In practice, values above ~70% are rare; 100% would require every indicator to be catastrophically deteriorating simultaneously.

---

## Who This Is For

### Primary Users
- **Financial journalists** covering corporate distress, restructuring, and bankruptcy beats
- **Credit analysts** screening portfolios for emerging risk
- **Research analysts** seeking early signals ahead of rating downgrades or covenant breaches

### Use Cases
- **Early warning screening**: Identify companies whose risk is rising before it becomes headline news
- **Watchlist prioritization**: Focus attention on the companies most likely to deteriorate
- **Trend analysis**: Track how a company's risk profile has evolved over multiple quarters
- **Comparative analysis**: Benchmark companies within an industry or sector
- **Indicator exploration**: Understand which financial factors are driving risk for a specific company

---

## Model & Validation

### Architecture

The system uses two models, one for each population:

| Component | Main Model | Financial Model |
|-----------|-----------|----------------|
| Algorithm | Random Forest + Gradient Boosting ensemble | XGBoost + Random Forest ensemble |
| Lookback | 6 quarters | 6 quarters |
| Universe | ~1,560 non-financial companies scored | ~600 financial companies scored (banks, insurance, REITs, other) |
| Target | Z-Score zone transition (Z > 1.81 → Z ≤ 1.81) | Sector-specific distress entry |
| Cost-sensitive | None (keeps probabilities on the real-world scale) | None (keeps probabilities on the real-world scale) |

Both models average the probability outputs of their constituent classifiers to produce the final score. Financial-sector companies are excluded from the main model's training and scoring, and are scored only by the financial model. SPACs and shell companies are excluded from both, as are companies with a quarter-end market cap below $5M.

### Training Data
- **Source**: LSEG reported financials (Standard Financials) and quarter-end market cap, plus Factiva Sentiment Signals. Every ratio is our own calculation; LSEG's own ratios are used only as cross-checks
- **Period**: calendar quarters from Q4 2019; each company's figures are aligned to the calendar quarter they cover, with trailing-twelve-month flows
- **Universe**: US-listed companies, including companies that delisted during the period (so failures are not silently dropped)

### Validation Method
Both models are validated with **walk-forward temporal backtesting**:

- For each quarter, a model is trained only on outcomes that were already known at that point, then scores that quarter
- Each score is compared with what actually happened over the following two quarters
- The data is never split randomly

The validation was rebuilt in December 2026 after an audit found problems that inflated earlier figures: one quarter of future outcomes in the training window, companies that stopped reporting counted as "healthy", missing delisted companies, full-year figures treated as quarterly, and today's market cap used for past quarters. All are fixed.

### Performance Metrics

**Main Model (non-financial)**: 28,452 company-quarters, Q4 2021 – Q1 2026; 10.8% entered the Distress Zone within two quarters.

| Check | AUC | Interpretation |
|-------|-----|---------------|
| Model | **0.885** | Ranks companies that will enter the Distress Zone well above those that won't |
| Z-Score alone | 0.71 | The model adds substantially to the current Z-Score |
| Z level + Z trend only | 0.69 | The model is much more than "the Z-Score is falling" |
| **Grey zone only (1.81 < Z ≤ 3)** | **0.82** | The harder test, where the outcome is genuinely uncertain. Z-Score alone scores 0.74 here |
| Shuffled-label check | 0.48 | Near chance, confirming no outcome leakage |
| Trained without delisted companies | 0.883 | Survivorship has a negligible effect on accuracy |

**How to read the 0.885:** part of it comes from easy cases, companies already just above 1.81 and falling. The grey-zone result is the fairest single measure of the model's value: where the call is genuinely uncertain, it scores 0.82 against 0.74 for the Z-Score alone, and it beats a Z-Score-plus-trend baseline in every one of the 18 quarters tested. The model predicts entry into the Z-Score Distress Zone, not bankruptcy itself.

Earlier versions of this page reported AUC 0.933. That figure came from the flawed pipeline described above and is withdrawn.

**Financial Model (sector-specific)**: 10,673 company-quarters; 4.3% entered sector-specific distress. AUC **0.82** (ROA alone: 0.57; shuffled-label check: 0.46). Sentiment adds little here (0.82 without it). Earlier figures (AUC 0.884) are withdrawn for the same reasons as above.

### Calibration
The main model's probabilities match observed rates on average: the average prediction was 11.4% against an actual rate of 10.8%. A 20% score corresponds to roughly a 1-in-5 chance on average, though any single company's outcome can differ, and the highest scores run slightly high.

The financial model ranks well but its high scores are overconfident: of companies in the Warning tier (30% or more), about 29% actually entered distress. Treat its scores as a ranking rather than a precise chance. A calibration step to correct this was tested and rejected: it made the ranking worse without making the probabilities more accurate, because the overconfidence changes from year to year.

### Limitations of the Validation
- **Restated data**: LSEG provides the latest restated financials, not what was published at the time. Restatements are uncommon but could flatter results slightly
- **Incomplete delisting coverage**: 271 delisted US companies are included, but LSEG's records of delistings are incomplete, so some failed companies are still missing

---

## What This Is Not

- **Not a bankruptcy predictor**: The model predicts entry into financial distress zones, not bankruptcy filing. Many companies remain in distress for extended periods without filing. Actual bankruptcy involves legal, strategic, and market-access factors beyond financial ratios.

- **Not investment advice**: This tool is for informational and journalistic purposes. It does not constitute a buy, sell, or hold recommendation for any security.

- **Not real-time**: Financial data updates quarterly. The Factiva Sentiment score can update more frequently (weekly), but the model's primary inputs are quarterly fundamentals. Between quarterly updates, probabilities are static.

- **Not infallible**: Many flagged companies will *not* enter distress. The model aims to catch deterioration early and accepts some false alarms. Probabilities are accurate on average, not guaranteed for any single company.

- **Not explanatory**: The model identifies statistical patterns associated with distress transitions. It does not explain *why* a company is deteriorating or what specific business events are driving the risk. The breakdown bar shows which indicators contribute most, but correlation is not causation.

- **Not applicable to all companies**: Companies without sufficient financial history (< 6 quarters for full lookback), companies with no Z-Score data, and micro-caps below $5M market capitalization are excluded from scoring.

- **Not a single model**: Financial-sector companies are scored by a separate model with sector-appropriate targets. The main model's Z-Score-based target is structurally invalid for banks, insurance companies, and REITs due to their high-leverage business models.

---

## What Informed the Model

### Academic Foundation
The model's construction draws on decades of bankruptcy prediction research:

- **Altman (1968)**: Original Z-Score model establishing the discriminant analysis framework and the five financial ratios that remain predictive 50+ years later
- **Ohlson (1980)**: Introduced logistic regression to bankruptcy prediction, demonstrating that probabilistic outputs outperform binary classification
- **Shumway (2001)**: Established that hazard models incorporating time-varying covariates outperform static models — the theoretical basis for our lookback window approach
- **Barboza et al. (2017)**: Comprehensive comparison showing ensemble methods (RF, GB) outperform traditional statistical approaches on modern data
- **Mai et al. (2019)**: Demonstrated that feature engineering from temporal patterns (trends, volatility) adds significant predictive power beyond point-in-time values
- **Carmona et al. (2019)**: Validated CAMEL+ indicators and XGBoost for bank failure prediction; demonstrated cost-sensitive learning improves rare-event detection
- **Ekinci & Sen (2024)**: Showed cost-sensitive ensemble methods achieve 0.985 AUC for financial distress with appropriate feature engineering and class imbalance handling

### Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| Two-model system | Financial companies structurally break Z-Score assumptions; removing them improves the main model (+3.4 pp AUC) while a dedicated model handles them with appropriate targets |
| 6-quarter lookback | Captures medium-term trends; longer windows add noise, shorter miss patterns. Validated: +3.0 pp AUC over 4-quarter for main model |
| RF + GB ensemble (main) | Complementary error profiles; RF handles non-linearity, GB captures residual patterns |
| XGBoost + RF (financial) | Kept from the original financial model |
| No class up-weighting (financial) | Tested against 3× up-weighting of distress cases: same ranking (AUC 0.818 vs 0.819) but the up-weighted version overstated probabilities (mean 7.6% vs a 4.2% base rate), so it was dropped |
| Z ≤ 1.81 target (main) | Best discriminative power across all thresholds tested. Gray zone (2.99) and other alternatives underperform |
| Sector-specific targets (financial) | Bank distress ≠ REIT distress ≠ insurance distress. Combined model with sector indicators outperforms sector-isolated models |
| Walk-forward validation | Only method that prevents temporal leakage in financial time series. Cross-validation would overstate performance |
| Financials excluded from main | 293 financial companies contributed 10.7% of false positives but only 5.5% of samples — noise from Z-Score structural artifacts |

### Data Sources

| Source | Provider | Fields |
|--------|----------|--------|
| Financial statements | LSEG / Capital IQ | Balance sheet, income statement, cash flow (IQ_* fields) |
| Market data | S&P / Capital IQ | Market cap, price high/low/open (SP_* fields) |
| Sentiment | Factiva Sentiment Signals | Article counts, sentiment scores, weekly change (FSS_* fields) |
| Bank-specific | LSEG | Loan loss provisions and allowances, gross loans, deposits, net interest income |
| Insurance-specific | LSEG | Combined ratio, net premiums earned, underwriting metrics |
| REIT-specific | LSEG | EBITDA, interest expense, debt service metrics |
| Derived ratios | Computed | Z-Score, Debt/EBITDA, TL/TA, EBIT/TA, ROA, NIM, LLP ratio, Reserve ratio |
