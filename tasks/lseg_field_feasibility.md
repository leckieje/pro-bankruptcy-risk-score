# LSEG Derived-Field Feasibility

**Question:** If LSEG won't supply these ratios directly, can we calculate them ourselves from the raw financials in the standard guide? What do we gain or lose, and should LSEG's ratios stay as checks?

**Data checked:** 26 quarterly files in `api-data-pull/output/historical/` (7,644 rows each, about 1,500–2,300 with financials), and `model/data/financial_sector_lseg_data.csv` (293 financial companies). No code was changed.

---

## Summary

| Field | Today | Can we self-calc? | Coverage change if self-calc | Verdict |
|---|---|---|---|---|
| Z-Score | **Already self-calculated** (`model/indicators.py`) | Yes | None | No change needed |
| EBIT / Assets | **Already self-calculated** | Yes | None | No change needed |
| Debt / EBITDA | **Already self-calculated** | Yes | None | No change needed |
| Liabilities / Assets | **Already self-calculated** | Yes | None | No change needed |
| Receivables / Revenue | **Already self-calculated** | Yes | None | No change needed |
| Working Capital | LSEG field, falls back to Current Assets − Current Liabilities | Yes | **+~211 companies per quarter** | Self-calc |
| NPL Ratio | Self-calc ratio, but numerator is an LSEG *broker estimate* | Only if the guide has a raw non-performing loans amount | Today 61 of 175 banks | Depends on the guide |
| Combined Ratio | LSEG *broker estimate*, pulled directly | Only if the guide has claims/losses incurred | Today 14 of 36 insurers | Hard. Low impact if dropped |
| Stock Price (open/high/low) | LSEG snapshot (today's value) | No | n/a | Drop. Display only |

**Bottom line:** Five of the nine are already our own calculations. Working Capital is better self-calculated. The model's six indicators are unaffected. The only real gaps are Combined Ratio and possibly NPL Ratio, and both affect the financial-sector distress labels only, not the main model.

---

## Model impact: the six model indicators

| Indicator | Source | Effect of "self-calc only" |
|---|---|---|
| `z_score` | Self-calc from TA, TL, WC, RE, EBIT, Revenue, **Market Cap** | **0 companies lost, 0 gained, 0 zone flips** at Q1_2026. 1,525 have a Z-Score either way (960 active, 565 distressed). 1,501 have all 6 lookback quarters either way. Only 4 company-quarters out of 26 quarters shift by more than 0.01. |
| `ebit_ta` | Self-calc (EBIT × 4 ÷ TA) | No change |
| `debt_ebitda` | Self-calc (Debt ÷ (EBITDA × 4), falls back to EBIT, then Net Income) | No change |
| `tl_ta` | Self-calc (TL ÷ TA) | No change |
| `quick_ratio` | **LSEG `TR.QuickRatio` directly** (not on the engineer's list) | See note below |
| `fss_score` | Factiva, not LSEG | Unaffected |

**Working Capital detail:** where both exist, LSEG's figure equals Current Assets − Current Liabilities in **99.9% of 42,834 company-quarters** (0 sign flips). Self-calculating adds about 211 company-quarters per quarter from Q2_2021 onward. Those companies already got a Z-Score through the existing fallback, so the model doesn't change. The only real gain is in the Financial Data panel (`financials.working_capital` reads the LSEG field without the fallback).

### Things to know

1. **Quick Ratio isn't on the list, but it's the one model input we can't reproduce ourselves.** LSEG's value matches (Cash & ST Investments + Receivables) ÷ Current Liabilities within 5% only 32–41% of the time, so LSEG is using its own definition. Switching would change a model input and need a retrain. Keep pulling it from LSEG.
   - Side note: the code's fallback, (Current Assets − Receivables) ÷ CL in `model/indicators.py:64`, isn't a standard quick-ratio formula. It's only used for 1–3 companies per quarter.
2. **Market Cap is a dependency of Z-Score** (the X4 term and the $5M minimum filter). It isn't on the list, so confirm it's in the guide. If it isn't, Z-Score can't be calculated.
3. **EBITDA** is itself a derived figure. It isn't on the list, so it's presumably in the guide. If not, Debt/EBITDA already falls back to EBIT.
4. **Existing issue, found along the way: historical market cap is a snapshot.** `SP_MARKETCAP_Current` and the price fields are pulled with no date (`SNAPSHOT_FIELDS` in `lseg_financials.py`). Every historical quarter file holds the pull-day value, with at most 2 distinct values per company across the 5 quarters checked, so historical Z-Scores (X4 = MV ÷ TL) use a recent market cap, not the one from that quarter. The existing open/high/low snapshot isn't useful for fixing this. A fix would need **quarter-end close price × shares outstanding** per quarter (or a dated market cap). That's worth asking for in place of open/high/low.

---

## Financial-sector fields

**NPL Ratio (banks: 175 in file)**
- Today: Non-Performing Loans (broker estimate) ÷ Total Gross Loans. Computable for **61 of 175 banks**. Gross loans exist for 146.
- If the guide has a raw (reported) non-performing loans line, self-calculating is simple and could raise coverage toward 146. If it doesn't, NPL Ratio is lost for those 61. Banks still get flagged through ROA, Texas Ratio, and Loan Loss Provisions. Note that the Texas Ratio proxy also uses NPL plus a broker-estimate Tangible Book Value (62 banks), so it would be affected too.

**Combined Ratio (insurance: 36 in file)**
- Today: a broker estimate pulled directly. Available for **14 of 36 insurers**.
- Combined Ratio = (Losses & loss-adjustment expenses + Underwriting expenses) ÷ Net Premiums Earned. We don't pull losses/claims incurred today. Expense Ratio (16) and Net Premiums Earned (14) are in the file, but they only give the expense half.
- **Impact if dropped is small:** none of the 14 is above the 120% distress cutoff (max 105.9%). It only drives the "watch" status (>100%) for a handful. Insurer distress already falls back to negative net income (36 of 36 have it).
- Side note (UI, not changed): `src/App.jsx:230` multiplies `combined_ratio` by 100, but the value is already a percent (e.g. 96.5), while `CompanyDetail.jsx:257` shows it as-is. Confirmed: the Finance tab Results table shows e.g. 97.0 as "9700.00%". Small separate fix.

**Stock Price (open/high/low)**
- Shown only in the company popup's Financial Data panel (`generate_frontend_data.py:597-599`). The model doesn't use it. Safe to drop. See note 4 above for what to ask for instead.

---

## Keep LSEG ratios as checks?

| Field | Recommendation |
|---|---|
| Working Capital | **Not needed.** It matches our calculation 99.9% of the time. If it costs nothing in the same pull, keep it as a cheap QA diff (flag gaps over 5%). Otherwise drop it. |
| Current Ratio | Matches CA ÷ CL 97–98% of the time. Same as above. |
| Quick Ratio | **Keep as the primary source,** not just a check. We can't reproduce it. |
| Interest Coverage (`TR.EBITDAInterestCoverage`) | Not on the list. We have EBITDA and Interest Expense, so we could self-calculate it if needed. Not one of the six model indicators. |
| NPL / Combined Ratio broker estimates | Keep if available. They're the only source unless the guide has the raw lines. |
| Z-Score, EBIT/TA, Debt/EBITDA, TL/TA, Recv/Rev | Nothing to check against. LSEG doesn't supply them to us today. |

## Questions to send back
1. Is **Market Cap** (or shares outstanding + price) in the standard guide? Z-Score depends on it.
2. Is **Quick Ratio** in the guide? It's a model input we can't rebuild exactly.
3. Does the guide have **reported non-performing loans** (banks) and **losses/claims incurred** (insurers)?
4. Instead of open/high/low, can we get **quarter-end close price and shares outstanding** per quarter, so historical market cap is point-in-time?

## Update 2026-12-08
- EBIT / EBITDA: model inputs now our calcs from approved COA items (EBIT = Operating Income SOPI; EBITDA = SOPI + D&A via `TR.F.DeprDeplAmortTot`). `TR.EBIT` / `TR.EBITDA` (normalized; approved only as SBIT/SBDA) pulled as `LSEG_EBIT` / `LSEG_EBITDA` cross-checks only. Agreement: ~64% within 5%, median diff <1%; ~1% of companies would change Z zone.
- NPL: VRUQ (Non-Performing Loans) is approved but its TR field code is still unknown (~28 name variants failed to resolve). Interim: Reserve Ratio = |ALLA Loan Loss Allowances| / ATGL Total Gross Loans (both approved), display only.
- **NPL found (2026-12-08):** `TR.F.LoansNonPerfImpair` ("Loans - Non-Performing & Impaired"). Discovered via `TR.F.BalanceSheet.fieldname` (lists every statement field code) plus naming-pattern guesses. LSEG's derived NPL % = this / gross loans in 99% of 1,151 bank-quarters; 297 of 554 bank RICs have quarterly values. `.coa` modifier returns empty for all fields, so the API can't show the mapping; confirmed separately 2026-12-08 that TR.F.LoansNonPerfImpair = VRUQ (non-accrual, restructured and 90+ days past-due loans). The user's suggested tests as written fail: `TR.F.NonPerfLoans` / `TR.NonPerformingLoans` don't resolve; `ReportingState='Rs'` is invalid (valid: `Orig`, `Rsdt`); `.lineitemname` returns empty (use `.fieldname`).
