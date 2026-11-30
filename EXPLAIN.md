# WSJ Pro Distress Monitor — Explainer

## What It Does

The Distress Monitor estimates the probability that a publicly traded company will enter financial distress within the next two quarters (6 months). It covers ~1,160 US-listed companies split into two populations:

- **Non-financial companies (~906)**: Scored by a main model predicting Z-Score zone transitions
- **Financial companies (~258)**: Scored by a sector-specific model using bank/insurance/REIT distress definitions

The output is a single number per company: **Distress Probability (0–100%)**.

## What It Measures

**For non-financial companies**, the model predicts whether a company currently above the Altman Z-Score distress threshold (Z > 1.81) will fall below it within two quarters. Companies already below 1.81 are flagged as "In Distress" and excluded from prediction — the event has already occurred.

**For financial companies**, standard Z-Scores don't work (banks normally carry 90% liabilities/assets). Instead, the model predicts sector-specific distress:

| Sector | Distress Definition |
|--------|-------------------|
| Banks | NPL Ratio > 5% (loans going bad), Texas Ratio > 100% (bad loans exceed reserves), or ROA < -0.5% (losing money on assets) |
| Insurance | Combined Ratio > 120% (paying out more in claims + expenses than collecting in premiums) or consecutive negative earnings |
| REITs | Interest Coverage < 1.5x (barely earning enough to cover debt payments) and Debt/Assets > 65% (highly leveraged) |

**Metric definitions:**

- **NPL Ratio** = Non-Performing Loans / Total Gross Loans — the share of a bank's loan book that borrowers have stopped paying on
- **Texas Ratio** = Non-Performing Assets / (Tangible Common Equity + Loan Loss Reserves) — whether a bank has enough capital to absorb its bad loans; above 100% means losses exceed the safety buffer
- **ROA** = Net Income / Total Assets — how much profit a company generates per dollar of assets
- **Combined Ratio** = (Claims Paid + Operating Expenses) / Net Premiums Earned — an insurer's total cost of doing business; above 100% means it's losing money on underwriting
- **Interest Coverage** = EBITDA / Interest Expense — how many times over a company can pay its debt interest from earnings; below 1.5x means it's close to not being able to service debt
- **Debt/Assets** = Total Debt / Total Assets — the proportion of a company's assets financed by debt

## How It Works

The model is an ensemble of Random Forest + Gradient Boosting trained on 26 quarters of financial data (Q4 2019 – Q1 2026). For each company, it tracks six indicators over a 6-quarter lookback window:

1. **Z-Score** — Composite financial health (Altman 5-factor)
2. **Quick Ratio** — Near-term liquidity
3. **EBIT / Total Assets** — Operating profitability
4. **Debt / EBITDA** — Leverage sustainability
5. **Total Liabilities / Total Assets** — Overall indebtedness
6. **Factiva Sentiment Score** — News and media sentiment

For each indicator, the model uses six temporal features: current value, mean, trend slope, minimum, maximum, and volatility. This produces ~66 features that capture not just where a company is, but where it's heading.

**Why not a simple weighted average?** A weighted average of today's indicator values scores 0.436 AUC — barely better than random. The ensemble achieves 0.922 because distress isn't about any single bad number; it's about *patterns of deterioration over time*. A company with a low Z-Score that's been stable for years is very different from one whose Z-Score dropped 40% in two quarters. The temporal features (slopes, volatility, min/max over 6 quarters) capture these dynamics, and the tree-based ensemble learns non-linear interactions between them — like "declining profitability combined with rising leverage" — that a linear weighted sum cannot express.

## How to Interpret the Probability

| Range | Meaning |
|-------|---------|
| < 10% | Low risk — no signs of deterioration |
| 10–30% | Emerging risk — monitor for trend continuation |
| 30–50% | Elevated risk — significant and rising probability |
| > 50% | High risk — more likely than not to enter distress |

At a 30% threshold, the model catches ~56% of companies that will actually enter distress (recall), with ~32% of flagged companies proving correct (precision). This is deliberately recall-biased — it's an early-warning tool that prioritizes not missing deterioration.

## What the Indicator Toggles Do

The toggle panel lets you turn individual indicators on or off. When you disable an indicator, the app shows what the model's probability would be *without that signal*. All 64 combinations (2^6) were pre-computed during model training — this is not an approximation.

**How to use them**: If a company shows 45% probability with all indicators on, and it drops to 20% when you turn off Debt/EBITDA, then leverage is the primary driver. This answers "what's causing this score?" without needing to read SHAP charts.

## The Four Pages

| Page | What's Shown | Why It's Separate |
|------|-------------|-------------------|
| **Monitor** | Non-financial companies ranked by distress probability | Core prediction population |
| **Finance** | Financial companies with sector-specific model | Z-Score is structurally invalid for banks/insurers |
| **In Distress** | Companies with Z-Score ≤ 1.81 | Already in distress — nothing to predict |
| **Insufficient Data** | Companies lacking 6 quarters of financial history | Can't populate temporal features reliably |

## Model Performance

| Metric | Main Model | Financial Model |
|--------|-----------|----------------|
| AUC (discrimination) | 0.922 | 0.884 |
| Brier Score (calibration) | 0.029 | 0.033 |
| Validation method | Walk-forward temporal (no future leakage) | Walk-forward temporal |

A 20% prediction genuinely corresponds to roughly 1-in-5 odds. The probabilities are calibrated, not arbitrary scores.

## What It Is Not

- **Not a bankruptcy predictor** — It predicts entry into distress zones, not bankruptcy filing
- **Not real-time** — Financial data updates quarterly; between updates, probabilities are static
- **Not infallible** — ~2 out of 3 flagged companies will not actually enter distress (false positives are the cost of early warning)
- **Not investment advice** — Informational and journalistic use only

## Data Sources

- **Financial statements**: S&P Global Capital IQ (quarterly)
- **Market data**: S&P Global (market cap, pricing)
- **Sentiment**: Dow Jones Factiva Sentiment Signals (rolling)
- **Bank/insurance metrics**: LSEG (NPL, combined ratio, etc.)

## Open Questions

1. **Sector calibration** — Biotech/pharma dominate the watch list due to structurally negative sentiment and pre-revenue burn rates. Should thresholds be sector-adjusted, or is that the model working correctly?

2. **Debt/EBITDA edge cases** — Negative EBITDA is treated as maximum risk. This is empirically validated in the backtest, but could over-flag cyclical companies in weak quarters vs. structurally insolvent ones.

3. **Projection methodology** — The 2-quarter forward cone uses OLS trend extrapolation with company-specific confidence bands. Should this be replaced with actual model re-inference as new data arrives?

⏺ The confidence bands are intervals between the OLS trend line ± a multiple of that
   company's historical residual standard deviation. Specifically:

  - Center line: OLS linear regression fit to the last 4–6 quarters of probability
  values, projected forward
  - Q+1 band: center ± 1.5 × residual_std
  - Q+2 band: center ± 2.0 × residual_std

  Where residual_std = standard deviation of how much the company's actual
  probability deviated from its own trend line in the past. This corresponds roughly
   to an 80% confidence interval.
  
  In plain English: the band shows "given how volatile this company's probability
  has been historically, here's the range we'd expect it to land in." A company
  that's been stable (small residuals) gets a narrow cone. A company that's been
  erratic gets a wide one.

  Guardrails:
  - Minimum band width enforced: ±3 pp at Q+1, ±5 pp at Q+2 (even stable companies
  have irreducible uncertainty)
  - If <4 quarters of history, falls back to model-wide average residual (~6 pp)
  - Extreme slopes (>15 pp/quarter) are dampened by 50% to avoid wild extrapolation
  - Clipped to 0–100%

4. **Financial model sample size** — Only 258 companies with ~4% positive rate means roughly 10 distress events per training fold. Insurance (AUC 0.801) has wider uncertainty than REITs (AUC 0.944).

5. **Data freshness visibility** — Users currently can't see when the underlying data was last updated. A stale dataset could mislead if a quarter has passed without refresh.

6. **Gray zone companies** — The Z-Score "gray zone" (1.81–2.99) contains companies that are neither safe nor distressed. These are currently in the Monitor population but might warrant a separate visual indicator.
