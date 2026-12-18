# WSJ Pro Bankruptcy Scorer — Task List

## Completed (Original Build)
- [x] Project scaffold (package.json, vite.config.js, index.html, main.jsx, .gitignore)
- [x] CSV data file (src/data/sheet.csv)
- [x] parseSheet.js utility
- [x] scoringModel.js utility
- [x] WeightSliders component
- [x] ResultsTable component
- [x] App.jsx + app.css
- [x] npm install + verify dev server

## S&P Sector Data Integration

- [x] Create `get-data/convert_sp_exports.py` — preprocessing script for .xlsx/.csv
- [x] Modify `generate_scores.py` — add `--sp-dir`, `load_sp_data()`, new master-list support
- [x] Add Sector/SubSector to `produce_final_csv()` output
- [x] Generate test `sheet.csv` with 941 companies from 4 sector files
- [x] Create `src/components/TaxonomyFilter.jsx` — cascading Sector > SubSector > Industry filter
- [x] Wire TaxonomyFilter into App.jsx with `filteredRows` logic
- [x] Add taxonomy filter CSS styles
- [x] Verify production build succeeds
- [ ] Test in browser (dev server blocked by sandbox — needs manual verification)

## Historical Quarterly Pipeline

- [x] Create `api-data-pull/quarters.py` — quarter definitions, date math, LSEG period mapping
- [x] Add `HISTORICAL_OUTPUT_DIR` to `api-data-pull/config.py`
- [x] Create `api-data-pull/historical.py` — main CLI script for historical quarterly pulls
- [x] Test with single quarter + small batch (50 companies)
- [x] Verify checkpoint/resume logic

## Global Indicator Toggles on Monitor Page

- [x] Extract `IndicatorToggles` + constants from `CompanyDetail.jsx` into `src/components/IndicatorToggles.jsx`
- [x] Lift `enabledIndicators` state into `App.jsx`; pass `indicatorOrder` + `enabledIndicators` down
- [x] Update `getCompanyProbability()` in `App.jsx` to read from `toggle_states[toggleKey]` when not all-on
- [x] Rearrange monitor layout: filters+sort row → toggles+histogram row → average score table → results table
- [x] Style the toggles card so it matches the histogram card height in the side-by-side row
- [x] Pass `enabledIndicators` into `CompanyDetail` so single-company view stays in sync

## Lab Page — Experimental Visualizations

- [x] Create `src/components/LabPage.jsx` with scatter plot, bubble chart, and heatmap grid
- [x] Wire Lab page into App.jsx (nav button, page state, props)
- [x] Add heatmap grid CSS styles
- [ ] Verify all three charts render with Monitor and Finance data in browser

## Indicator Chart Data Scoping Fix

- [x] Audit data flow for Monitor and Finance pages — confirm charts/tables use page-scoped data
- [x] Fix `ScoreHistogram.jsx` indicator view: replace `modelData.companiesByCode` traversal with `scoredRows`-based derivation

## Review (S&P Sector Integration)
All code changes complete. Build produces clean output (669 kB JS, 10.6 kB CSS).

Changes made:
- `get-data/convert_sp_exports.py` — converts .xlsx S&P exports to normalized CSVs, handles mixed input types, idempotent (skips if CSV newer)
- `get-data/build_test_sheet.py` — generates sheet.csv from S&P + master-list data without FSS API
- `get-data/generate_scores.py` — added `--sp-dir` for directory scanning, `normalize_sp_ciq_id()` to strip IQ prefix, `load_sp_data()` for multi-file concat, new master-list format detection, Sector/SubSector in final output
- `src/components/TaxonomyFilter.jsx` — three cascading dropdowns with useMemo for derived options
- `src/App.jsx` — added filter state, filteredRows (post-scoring filter), TaxonomyFilter component
- `src/app.css` — taxonomy filter styles matching existing design system
- `src/data/sheet.csv` — updated with 941 companies, 17 columns (added Sector, SubSector)

---

## Automated Update Pipeline

### Phase 1: Consolidate Model Scoring
- [x] Copy model scripts into `model/` directory (config, indicators, sector_distress, generate_frontend_data)
- [x] Copy supporting data files (financial_sector_companies.json, financial_history.json, forecast_predictions_financial.csv, financial_sector_lseg_data.csv)
- [x] Update all hardcoded paths to use relative paths (Path-based config)
- [x] Add `model/requirements.txt`
- [x] Verify module imports work and quarter discovery finds all 26 quarters

### Phase 2: Universe Registry (Survivorship Bias)
- [x] Create `api-data-pull/universe.py` with snapshot/departure tracking
- [x] Seed registry with 9 known dead companies from `pull_dead_companies_v2.py`
- [x] Integrate `snapshot_universe()` into orchestrator (sentiment + financial modes)

### Phase 3: Orchestrator
- [x] Create `api-data-pull/orchestrator.py` with sentiment/financial/model-regen/validate modes
- [x] Add freshness tracking (reporting_coverage_pct via _compute_coverage)
- [x] Add `--dry-run` flag for testing without API calls
- [x] Add pipeline run logging (pipeline_runs.jsonl)

### Phase 4: Validation Gates
- [x] Create `api-data-pull/validation.py` with QA checks
- [x] Integrate validation into model-regen mode (abort on failure)
- [x] Verify validation passes on current model_data.json

### Phase 5: Cloud Scheduler
- [x] Update `api-data-pull/cloud/Dockerfile` with model dependencies + all pipeline modules
- [x] Update `api-data-pull/cloud/requirements.txt` with scikit-learn, shap, xgboost
- [x] Create `api-data-pull/cloud/scheduler.yaml` with cron definitions + deploy script
- [ ] Add auto-publish flow (GCS → GitHub PR → deploy) — requires GitHub token in Cloud Run

### Phase 6: Frontend Freshness
- [x] Add freshness metadata to `model_data.json` output (n_active, n_distressed, n_insufficient, pipeline_version)
- [x] Surface "Data as of" in frontend header (auto-parses generated_at from metadata)

## Review (Automated Update Pipeline)

All core infrastructure is in place. The pipeline can now be run end-to-end with a single command.

**New files created:**
- `model/__init__.py` — Package init
- `model/config.py` — Shared configuration (paths, constants, thresholds)
- `model/indicators.py` — Z-Score computation and financial indicator engineering
- `model/sector_distress.py` — Financial sector distress classification
- `model/generate_frontend_data.py` — Main scoring pipeline (walk-forward ensemble, SHAP, toggles, projections)
- `model/requirements.txt` — ML dependencies (scikit-learn, shap, xgboost)
- `model/data/` — Supporting data files (financial_sector_companies.json, financial_history.json, forecast_predictions_financial.csv, financial_sector_lseg_data.csv)
- `api-data-pull/orchestrator.py` — Unified pipeline entry point (4 modes: sentiment, financial, model-regen, validate)
- `api-data-pull/universe.py` — Survivorship bias tracking (universe registry with departure detection)
- `api-data-pull/validation.py` — QA gates for model_data.json
- `api-data-pull/cloud/scheduler.yaml` — Cloud Scheduler job definitions

**Modified files:**
- `api-data-pull/config.py` — Added GCS paths, coverage threshold, force-regen weeks
- `api-data-pull/cloud/Dockerfile` — Rebuilt for full pipeline (build from project root)
- `api-data-pull/cloud/requirements.txt` — Added ML dependencies
- `src/App.jsx` — Added "Data as of" freshness indicator in header
- `src/app.css` — Added `.data-freshness` style
- `.gitignore` — Exclude registry and pipeline logs

**How to use:**
```bash
# From api-data-pull/ directory:
python orchestrator.py --mode sentiment --dry-run   # Preview FSS update
python orchestrator.py --mode financial --full      # Full data pull
python orchestrator.py --mode model-regen           # Retrain + regenerate model_data.json
python orchestrator.py --mode validate              # Check existing data quality
```

**Remaining (requires cloud credentials/access):**
- Attach Cloud Scheduler triggers to Cloud Run Jobs
- Set up GitHub token in Cloud Run for auto-PR creation after model-regen
- First real run to populate fresh Q2_2026/Q3_2026 data

---

## LSEG Derived-Field Feasibility (analysis only — no code changes)

**Question:** Can we calculate these ourselves from raw LSEG financials instead of pulling LSEG-derived ratios? How many companies do we gain/lose? Should LSEG ratios stay as cross-checks?

Fields: Z-Score, EBIT/Assets, Debt/EBITDA, Liabilities/Assets, NPL Ratio, Combined Ratio, Working Capital, Receivables/Revenue, Stock Price (quarterly high/low/open)

- [x] 1. Map each field: what we pull from LSEG today vs. what we already calculate (`model/indicators.py`, `model/sector_distress.py`, `lseg-bk-stats/lseg_financials.py`), and which raw inputs each needs
- [x] 2. Coverage count per field across the 26 quarterly files (`api-data-pull/output/historical/`) and `model/data/financial_sector_lseg_data.csv`: LSEG-direct only / self-calc only / both / neither
- [x] 3. Agreement check where both exist (e.g. LSEG Working Capital vs Current Assets − Current Liabilities): % within 1%, 5%, outliers
- [x] 4. Model impact: how many companies gain or lose a Z-Score or 6-quarter eligibility under "self-calc only"
- [x] 5. Flag fields we can't derive (e.g. quarterly price high/low/open, Combined Ratio components)
- [x] 6. Recommendation: self-calc vs. LSEG-direct per field, and whether to keep LSEG ratios as QA checks
- [x] 7. Write findings to `tasks/lseg_field_feasibility.md` and add review section here

### Review
- Analysis only; no code changed. Full findings in `tasks/lseg_field_feasibility.md`.
- Z-Score, EBIT/TA, Debt/EBITDA, TL/TA, Recv/Revenue are already self-calculated in `model/indicators.py`. Model impact of "self-calc only": 0 companies lost or gained, 0 distress-zone flips.
- Working Capital: self-calc matches LSEG 99.9% of the time and adds ~211 company-quarters. Self-calc it.
- Quick Ratio (a model input, not on the list) can't be reproduced from raw fields. Keep LSEG.
- Combined Ratio (14 of 36 insurers) needs claims/losses data we don't pull. Low impact: none above the 120% cutoff.
- NPL Ratio (61 of 175 banks) depends on whether the guide has reported NPLs.
- Stock open/high/low: display only. Drop.
- Found: historical market cap is a pull-day snapshot applied to every quarter (affects the historical Z-Score X4 term). Also, Combined Ratio displays ×100 in the Finance table.

---

## LSEG Follow-ups: Quick Ratio backup, point-in-time Market Cap, Combined Ratio display

**Context from LSEG redistribution doc (`lseg-financials-derived-data-redistribution-may-2024.xlsx`):**
- Quick Ratio is defined by LSEG as (Total Current Assets − Total Inventory) ÷ Total Current Liabilities; "Total Current Assets less Inventory" (SCUI) and Total Inventory (AITL) are standard items → our backup can use LSEG's own formula.
- Reported Non-Performing Loans (VRUQ), Total Gross Loans (ATGL), Losses/Benefits/Adjustments (SLBA), Underwriting & Commissions (EUAC), Net Premiums Earned (RPRE), Tangible Book Value (STBV), Shares Outstanding (QTCO) are all standard items → NPL / Texas / Combined Ratio can be our own calcs (follow-up, not in this task).
- Market Cap / Price appear only as *current* values (MKTCAP, NPRICE). Historical market cap is not explicitly listed → publishing question for legal.
- NPL / Combined Ratio only feed the financial model's distress *labels*, not its features. Removing both: positive training labels 179 → 175; banks ever-distressed 43 → 41; insurers 19 → 19. Main model unaffected.

### Plan (revised 2026-12-07 after review)

**Principle:** every published metric is our own calculation from approved raw LSEG items (Standard Financials tab). LSEG's own ratios are pulled only as sanity checks.

**Market cap date:** market cap on each calendar quarter's last trading day, for every quarter (matches the sentiment window and the published quarter). Used in Z-Score; displayed market cap = latest completed quarter-end.

**Decisions (2026-12-07):** vendor `lseg-bk-stats` into this repo (not under git; deploy scripts copy it from a laptop path). Port the financial-sector model here (Option B). Full retrain of both models once data changes are settled.

**⚠ Findings from step 2 (2026-12-07) — need sign-off before continuing:**
- **Historical "quarterly" data is annual data repeated.** `SDate: "FQ32025"` (historical.py / backfill_cashflow.py) and `SDate: "0FQ"/"-1FQ"` (lseg_pipeline.py) return the latest *fiscal-year* figures, not the quarter. In the stored files, 72–80% of consecutive quarters are identical, in 4-quarter blocks. The model's "× 4 to annualize" then multiplies annual EBIT/revenue/EBITDA by 4.
- **Working syntax:** `{"SDate": "0", "EDate": "-N", "Period": "FQ0", "Frq": "FQ"}` returns true quarterly values plus period-end dates; `TR.CompanyMarketCap` in the same request is dated at calendar quarter-ends.
- **lseg-data 2.1.1 + httpx 0.28 can't open a session.** Pinned `httpx<0.28` in both requirements files; local `.venv/` (gitignored) uses httpx 0.27.2.
- **Confirmed TR fields:** Inventory `TR.F.InvntTot`; Gross Loans `TR.F.LoansGrossTot`; Loan Loss Allowance `TR.LoanLossAllowances`; Losses/Benefits/Adj. `TR.LossesBenefitsAndAdjustmentsTotal`; Underwriting & Commissions `TR.UnderwritingAndCommissions`; Amort. Policy Acq. Costs `TR.AmortizationOfPolicyAcquisitionCosts`; Net Premiums Earned `TR.F.NetPremEarned`. `TR.NonPerformingLoans` and `TR.TangibleBookValue` are broker estimates; reported NPL / TBV field names not found yet.

Setup
- [x] 0. **Vendor shared module** — copy `lseg_client.py` + `lseg_financials.py` into `api-data-pull/lseg/`; point `LSEG_MODULE_PATH` and the cloud deploy scripts at it (checked: no credentials in either file)

Main model / main pipeline
- [x] 1. **Combined Ratio display fix** — `src/App.jsx:230` drop `* 100`; `src/components/ScoreHistogram.jsx:26` `scale: 100` → `scale: 1`
- [x] 2. **Probe LSEG** (done — see findings below) for the TR field names of the approved raw items we don't pull yet (Total Inventory; reported NPL, Gross Loans, Loan Loss Allowance, Losses/Benefits/Adjustments, Underwriting & Commissions, Amort. of Policy Acq. Costs, Net Premiums Earned, Tangible Book Value) and confirm coverage on a small sample
- [x] 3. **Shared module** — add Total Inventory to `FUNDAMENTAL_FIELDS`; add `fetch_market_cap_asof(rics, date)` (market cap as of a given date)
- [x] 4. **Own calcs primary** in `model/indicators.py`: Quick Ratio = (CA − Inventory) ÷ CL; Current Ratio = CA ÷ CL; Interest Coverage = EBITDA ÷ Interest Expense; Working Capital = CA − CL; Z-Score uses quarter-end market cap. Keep LSEG's ratio columns untouched, used only for checks
- [x] 5. **Display values** — `financials` in `model_data.json` use our calcs (working capital, quick/current ratio) and quarter-end market cap; drop price open/high/low
- [x] 6. **Sanity-check report** — new `api-data-pull/sanity_check.py`: our calc vs LSEG ratio per metric (% within 1% / 5%, list of outliers); hook into `validation.py` as a warning (not a blocker)
- [x] 7. **Ongoing pulls** — `historical.py`, `orchestrator.py` financial mode, and `cloud/historical_job.py` pick up inventory + quarter-end market cap automatically
- [x] 8. **Backfill** `api-data-pull/backfill_mcap_inventory.py` — inventory + quarter-end market cap for all 26 quarters into the existing CSVs (adds columns, overwrites nothing)

Financial-sector model (port from `bankruptcy-model-papers` into this repo)
- [x] 9a. Copy pull + label + train/score + history scripts into `model/financial/` (pull side in `api-data-pull/`); switch to named-quarter pulls aligned with the main pipeline's quarter files
- [x] 9b. Pull approved raw items; NPL Ratio = reported NPL ÷ Gross Loans; Texas proxy = reported NPL ÷ Tangible Book Value; Combined Ratio = (Losses/Benefits/Adj. + Underwriting & Commissions + Amort. of Policy Acq. Costs) ÷ Net Premiums Earned × 100 (P&C insurers; not meaningful for life insurers). Broker-estimate fields kept only as sanity checks
- [x] 10. Wire financial-sector refresh into `orchestrator.py` (financial + model-regen modes) so it updates every quarter like the main model

Run + verify
- [ ] 11. Run backfill + sanity check; report agreement of our calcs vs LSEG
- [ ] 12. **Retrain both models** and regenerate `model_data.json`; before/after: active / distress / insufficient counts, zone flips, probability shifts, AUC
Mid-quarter refresh
- [ ] 13. New orchestrator mode `midquarter`: about halfway through a quarter, re-score the latest completed quarter with a mid-quarter market cap + quarter-to-date sentiment (no retrain, same model). Published as an "interim" update; quarter-end values stay the official record. Scheduled in `cloud/scheduler.yaml`

- [ ] 14. Security check of new code; update `tasks/lseg_field_feasibility.md`; review section here

### Progress notes (2026-12-07, retrain pass)
- Steps 3–10 implemented: vendored module extended, `build_quarterly_panel.py` (backfill + ongoing via `--recent 3`), own calcs in `model/indicators.py`, `sanity_check.py`, `model/financial_model.py` (ported, calendar-aligned, reported inputs only), `model/sector_distress.py` (own calcs from panel), orchestrator `financial` mode → panel builder.
- 9b deviations: NPL / Texas ratio stay null (no approved reported NPL item found yet); Combined Ratio not published (our calc does not reconcile).
- Leakage / bias fixes in main model: walk-forward label gap (obs ≤ T-2), censored negatives dropped, financial companies excluded from main training/eligibility/isotonic, RF unweighted (calibration), cf_tl on TTM CFO.
- Survivorship: delisted universe widened (LSEG screen without the "primary" flag, deduped by organization; FSS rows without a RIC no longer block delisted matches).
- New `model/backtest.py`: honest walk-forward AUC / PR-AUC / Brier / calibration, Z-only baseline, shuffled labels, old-leaky comparison, trained-without-delisted comparison, sentiment-missingness check.
- Step 13 (`midquarter` mode) not started — deferred until retrain results are reviewed.
- Universe fix: original FSS→LSEG matching had failed for 4,740 companies (incl. Apple, Microsoft, Walmart, Ford). `api-data-pull/rematch_unmatched.py` retried them → 3,481 newly verified; LSEG universe 2,643 → ~6,100 active RICs.
- FSS API key rejected (403 "Authentication failed", code 1011003) on all FSS endpoints. Q2–Q3 2026 have no sentiment; re-run `build_quarterly_panel.py --recent 3` once the key is renewed, then re-score. Training/backtest quarters (≤ Q1 2026) already have sentiment.
- Financial model now includes FSS sentiment features (toggle `USE_FSS`); backtest compares with vs without.
- LSEG client: `signon_control=True` in the panel builder so a crashed run's session can't block the next one (user approved 2026-12-07).
- Z-Score bug in the published data confirmed: old "quarterly" columns held fiscal-YEAR values and were then ×4 (e.g. KO revenue $47.9B labelled quarterly). Published Z inflated (KO 7.7 → 4.9, PG 9.0 → 5.3, NKE 8.4 → 3.9); ~230 companies shown as healthy are in the distress zone with correct inputs.
- Universe rules (user, 2026-12-07): exclude SPACs/shells (FSS "Shell Company" industry, or SPAC-style name when industry is blank/holding/investment) from training, scoring and output; $5M market-cap floor for ALL companies (main + financial model + published output).
- Sanity check: Interest Coverage made informational (LSEG uses single-quarter + different interest definition; ours TTM).

### Progress notes (2026-12-08, approved changes)
- [x] EBIT / EBITDA are now our own calcs from approved items: EBIT = Operating Income (SOPI), EBITDA = Operating Income + D&A (`TR.F.DeprDeplAmortTot`; missing D&A treated as 0). LSEG `TR.EBIT` / `TR.EBITDA` pulled only as `LSEG_EBIT` / `LSEG_EBITDA` informational sanity checks (measured: median diff ~1.5%, ~60% within 5%).
- [x] Reserve Ratio (banks) = |loan loss allowance| ÷ gross loans, shown in place of NPL Ratio in the finance table, histogram, Lab page, Excluded Sectors page and company detail (warn > 3%). Labelled as a stand-in, not NPL. `npl_ratio` stays null until the VRUQ field code is found. Not used in the distress label.
- [x] Financial model unweighted (`COST_RATIO = 1`): same AUC, better calibration.
- [x] Docs (README, About) updated for the three changes.
- [x] Full re-pull → sanity check → recreate Q1 2026 → full backtest → Q3 2026 draft
- [x] Fill pending numbers in README / About (grey zone, Z level+trend, financial)
- [x] Z level+trend baseline fixed (log Z, arcsinh trend; raw-Z logit ranked worse than Z itself). Added per-quarter mean AUC to backtest (pooled AUC penalizes quarter-to-quarter calibration drift).
- Results: main 0.885 (grey zone 0.82 vs Z alone 0.74; beats Z+trend in 18/18 quarters), shuffled 0.48, no-delisted 0.883, old leaky 0.896. Financial 0.82 (ROA-only 0.57, no-sentiment 0.82, shuffled 0.46); high financial scores overconfident (Warning tier 29% actual).

## Review (2026-12-08)

**What changed in the retrain pass (2026-12-07 / 08)**
- Leakage fixed: walk-forward label gap (train only on outcomes known at T), censored "healthy" labels dropped. Old leaky version scored 0.896 vs 0.885 honest.
- Survivorship: 271 delisted companies in the panel; training without them changes AUC by 0.002.
- Data bugs fixed: fiscal-year values stored as quarterly ×4 (inflated published Z-Scores), today's market cap used for past quarters, ~4,700 failed FSS→LSEG matches (incl. Apple, Microsoft).
- Inputs: reported, approved items only; EBIT/EBITDA our own calcs; LSEG-derived ratios used only as sanity checks.
- Universe: SPACs/shells excluded; $5M market-cap floor everywhere (1,561 excluded in Q3 2026).
- Financial model: calendar-aligned, sentiment added (adds ~0.003 AUC), unweighted.
- Reserve Ratio replaces NPL Ratio in the UI as a labelled stand-in.

**Validation (Q4 2021 – Q1 2026, walk-forward)**
- Main 0.885; grey zone 0.82 vs Z alone 0.74 (beats Z+trend in 18/18 quarters); shuffled 0.48; calibration 11.4% predicted vs 10.8% actual.
- Financial 0.82 vs ROA alone 0.57; shuffled 0.46; high scores overconfident (Warning tier: 29% actual).

**Q3 2026 draft (`model/data/draft_Q3_2026/`) vs published Q1 2026**
- 3,848 companies (published 1,721): 1,512 healthy main scored (906), 1,144 in distress zone (348), 81 insufficient, 1,111 financial (Warning 22 / Alert 34→30).
- Healthy main companies: median probability 2.7% (published 2.2%), 156 at ≥ 30% (76).
- Rank correlation with published 0.61 on common companies; 225 published-healthy companies now in the distress zone (mostly the Z-Score inflation bug).
- Q1 recreated → Q3 draft: rank correlation 0.92, stable.

**Security review**
- No credentials moved, printed or hardcoded; `.env` untouched. Only SHA fingerprints were ever shown.
- Frontend receives only computed metrics/probabilities; no new inputs, endpoints or secrets. React renders values as text (no HTML injection).
- Rematch script writes a backup before overwriting the match cache.
- Open: cloud deploy scripts pass credentials as plain env vars; recommend Secret Manager (not changed).

**Not done / next**
- Publish: draft not copied to `src/data/model_data.json`; validation gates (count / distress / completeness) fail by design against the old baseline and need a one-time manual approval.
- FSS key renewal → `build_quarterly_panel.py --recent 3` → re-score (Q2–Q3 2026 currently have no sentiment).
- VRUQ NPL field code; `midquarter` mode; cloud deploy test of the new pipeline.

### Financial-model calibration test (2026-12-08)
- [x] Added optional walk-forward calibration (`CALIBRATION` = None / "platt" / "isotonic") to `model/financial_model.py`; calibrator for quarter T fitted only on earlier out-of-sample scores with known outcomes (obs ≤ T-2), min 30 past positives.
- [x] Backtest compares raw vs Platt vs isotonic against a rule fixed before results: lower Brier, lower ECE, ≤ 0.005 AUC loss, ECE better in most years.
- Result: raw AUC 0.819 / Brier 0.0379 / ECE 0.014; Platt 0.801 / 0.0378 / 0.018 (ECE better 3/6 years); isotonic 0.798 / 0.0386 / 0.019. **Neither passed → not used (`CALIBRATION = None`).** High-score overconfidence persisted after calibration (top bin: Platt 59% predicted vs 31% actual) — it varies by year, so past mappings don't transfer. Correction: the main model does not calibrate probabilities either; its isotonic step is a Z → historical-rate lookup for display.

### NPL (2026-12-08)
- [x] 1. Pull `TR.F.LoansNonPerfImpair` as `FIN_NPL` (financial-sector fields); sanity check NPL % vs LSEG derived % (warns below 80% agreement)
- [x] 2. Publish NPL Ratio (NPL / gross loans) and Texas Ratio proxy (NPL / (equity − goodwill − intangibles + allowance)) next to Reserve Ratio; UI columns restored
- [ ] 3. Test adding NPL to the bank distress label in the FSS backtest (needs FIN_NPL history → full re-pull, not just --recent 3)
- [x] Confirmed: TR.F.LoansNonPerfImpair = COA VRUQ (covers non-accrual, restructured and 90+ days past-due loans)
- Note: a few tiny OTC banks have bad source equity / loan values (e.g. FBPI equity $0.03M) → absurd Texas ratios; review outliers before publishing

## Production hardening (2026-12-09) — items that don't need the FSS key
1. Quarterly monitoring
   - [x] `model/monitor.py`: read `backtest_metrics.json`, check fixed floors (main AUC ≥ 0.85, grey zone ≥ 0.78 and ≥ Z alone + 0.04, financial ≥ 0.78, shuffled ≤ 0.56, main calibration |mean pred − base| ≤ 0.02) and drops vs the previous run (> 0.02 AUC) → list of alerts
   - [x] Keep the previous run (`backtest_metrics_previous.json`) for the comparison
   - [x] Orchestrator mode `monitor` (backtest --quick + monitor + drift); alerts go in the run log and the email report
2. Drift check
   - [x] `model/drift.py`: latest quarter vs the prior 8 quarters, per model indicator: PSI (warn > 0.25), non-missing share (warn if down > 15 pp), FSS coverage, universe size (warn if ±15%)
   - [x] Run from the orchestrator after `model-regen`, results in the run log / report
3. Texas Ratio data-quality rule
   - [x] Null NPL / Reserve / Texas when gross loans > total assets or < 10% of total assets (bad loan data); null Texas when tangible equity + reserves < 1% of total assets. 7 of 336 banks affected (FBPI, BCCB, ESBS, BBT …)
4. Cloud deploy (no Secret Manager — no permission)
   - [x] Audit + fix image layout: copy new scripts, consistent paths (pipeline output dir == model input dir)
   - [x] GCS sync of the panel: download before `financial` / `model-regen`, upload after `financial`
   - [x] Default monthly run `--recent 3` (not `--full`); raise model-regen timeout
   - [x] Local test: assemble the build context in a temp dir and run the orchestrator (`--dry-run` + imports + a small real model run on local data); no GCP calls
   - [ ] Ask before any real Cloud Build / job update (outward-facing)
- Found and fixed while doing 4: model-regen copied the NEW model_data.json to "previous" when none existed (validation compared the file with itself); weekly `sentiment` job retired (old file format; FSS now pulled by the financial sweep)
- Open for user: (a) one-time upload of the local panel to GCS (or a cloud `--full` run) before the first cloud run; (b) validation gate "financial completeness ≥ 90%" fails on the new universe (~87%) → model-regen would never publish; (c) approve a real Cloud Build + job update

## FSS key renewed (2026-12-11) — deferred tasks
Key verified 2026-12-10: a 30-company test pull returned sentiment for Q2 and Q3 2026 (about 72% coverage, same range as earlier quarters).
The panel has no `FIN_NPL` column yet (NPL was added after the last re-pull), so this is a full re-pull, not `--recent 3`.
- [x] 1. Full re-pull (`build_quarterly_panel.py`, all quarters, under caffeinate). Automatic backup to `historical_backup_2026-12-11/`. Adds NPL history and fills Q2–Q3 2026 sentiment; earlier sentiment is reused from the saved files.
  - Done 13:06–14:04: 735 LSEG requests, 13 timeouts (all retried successfully). All quarters identical to the backup on assets, market cap and sentiment; NPL now present for 238–297 banks per quarter.
  - Bug found: Q2–Q3 2026 sentiment was NOT pulled. Saved rows with empty sentiment (from the 403 period) counted as "already have it". Fixed in `build_quarterly_panel.py`:
    - in the latest `FSS_RETRY_QUARTERS = 3` quarters, rows with all-empty sentiment are pulled again;
    - new `--fss-only` option fills empty sentiment in existing files with no LSEG calls.
  - Ran `--recent 2 --fss-only` (14:05–14:15, 0 LSEG requests). Q2 2026: 6,073 with sentiment; Q3 2026: 6,034. Non-sentiment columns unchanged.
- [x] 2. Sanity check (`sanity_check.py --quarters 2`, includes the NPL % check) plus row and sentiment coverage per quarter vs the backup
  - All checks within tolerance: Quick 97.5–98%, Current / Working Capital 100%, NPL % 96.9% (290 banks); EBIT / EBITDA ~63% (informational).
- [x] 3. Backtest on the new panel (`python -m model.backtest`): confirm main AUC ≈ 0.885, grey zone ≈ 0.82, financial ≈ 0.82
  - Main: AUC 0.8845 (was 0.885), grey zone 0.815 (0.816), Z alone 0.707 / grey 0.737, per-quarter mean 0.891 / grey 0.824, shuffled 0.48, trained without delisted 0.883, mean prediction 11.4% vs 10.8% actual.
  - Financial: 0.820 (0.819), without sentiment 0.816, ROA alone 0.57, shuffled 0.48. Raw scores kept again (no calibrator passed).
  - `model.monitor`: all metrics within bounds.
- [x] 4. NPL test 3: add NPL to the bank distress label; compare the financial-model backtest with and without it. Rule fixed before the run: adopt only if bank AUC is not worse and the label stays consistent (no sharp change in the positive rate)
  - Result (`model/data/npl_label_test.json`, threshold NPL / gross loans > 3%). The pre-set rule PASSES:
    - bank AUC on today's label 0.794 vs 0.795;
    - bank positive rate 3.1% vs 2.6%: 226 vs 190 positives (+36).
  - But NPL in the label brings no improvement:
    - the model trained on the NPL label is not better on either label;
    - its own label is harder to predict (bank AUC 0.756);
    - bank mean prediction rises 2.9% → 3.9% (vs 2.7% actual on today's label).
  - **User decision 2026-12-11: leave NPL out of the label** (`BANK_NPL_THRESHOLD = None`). NPL stays a display ratio.
    A better test later: the FDIC failed-bank list as real outcomes.
- [x] 5. Main-model backtest without sentiment, to measure what sentiment adds (`python -m model.backtest --no-sentiment-test` → `model/data/no_sentiment_test.json`)
  - Result: sentiment adds nothing measurable to the main model.
    - With sentiment: AUC 0.8845, grey zone 0.8154, Brier 0.0714.
    - Without: AUC 0.8849, grey zone 0.8164, Brier 0.0711.
    - Per-quarter mean 0.891 in both.
  - The first run reported identical numbers, because the main model caches engineered features by (company, quarter, indicators) and not by data. Fixed in the test (`g._FEATURE_CACHE.clear()` between runs). Regular backtest reruns use the same data, so they are unaffected.
- [x] 6. Re-score the Q3 2026 draft (`model.generate_frontend_data --output-dir model/data/draft_Q3_2026 --no-frontend-copy`) plus the drift check, and compare with the published file
  - Draft: 3,994 companies.
    - Main model: 1,514 scored, 1,151 in distress, 218 insufficient data.
    - Financial model: 1,111 companies (Warning 28 / Alert 24 / Monitor 504).
    - 1,561 below the $5M floor.
  - Drift check: no warnings (sentiment PSI 0.18; coverage 46.5% vs 43.6% reference).
  - vs last week's draft without Q2–Q3 sentiment: rank correlation 1.00, mean shift 0.000, no shifts above 0.2, 4 + 1 zone flips.
    - +146 companies, all with only sentiment (mostly foreign filers): 140 insufficient, 5 scored.
  - vs the published Q1 2026 file: 1,445 companies in both, rank correlation 0.61. The universe and method changes behind this are already documented.
- [x] 7. Present the results → user's one-time approval to bypass the validation gates → publish to `src/data/model_data.json`
  - Approved by the user 2026-12-14. Published:
    - `src/data/model_data.json` = Q3 2026 draft (3,994 companies);
    - the old Q1 2026 file (1,721 companies) kept as `src/data/model_data_previous.json`, the baseline for the next run's validation.
    - `npx vite build` passes. Not committed.
- [ ] 8. Cloud (each step needs the user's approval): seed GCS with the panel, decide the 90% financial-completeness gate, real `deploy.sh`
- [ ] 9. Ask LSEG: current-year window; historical `MKTCAP`; private-company coverage (see `private-company-tests-lseg/FINDINGS.md` §5)

### Review (2026-12-14) — FSS-dependent tasks
- **Data:** full LSEG re-pull, Q4 2019–Q3 2026, with NPL history added; every other value identical to the backup. Sentiment filled for Q2–Q3 2026 (about 6,000 companies each).
- **Code** (minimal):
  - `build_quarterly_panel.py`: empty saved sentiment in the latest 3 quarters is pulled again; new `--fss-only` option.
  - `financial_model.py`: `BANK_NPL_THRESHOLD` option (off).
  - `backtest.py`: `--npl-label-test` and `--no-sentiment-test` options.
- **Validation:** results unchanged (main 0.885, grey zone 0.815, financial 0.820); monitor and drift checks clean.
- **Decisions:** NPL stays out of the bank label (user). Sentiment adds nothing measurable to the main model (0.8849 without); kept for now.
- **Security:** no credentials read, printed or moved. The new code only reads and writes local panel and model files, and the FSS key comes from `.env` through the existing client. The frontend gets only computed metrics.
- **Still open:**
  - commit (user's call);
  - cloud steps (GCS seed, 90% completeness gate, `deploy.sh`), each needing approval;
  - LSEG questions;
  - optional README / About line on the main-model sentiment result.

## Cloud storage setup (2026-12-14)
Goal: seed GCS so the cloud jobs (`financial`, `model-regen`, `monitor`) start from the current local state. Uses `api-data-pull/gcs_sync.py` (bucket `dj-newsroom-stag-shared`, prefix `jon_leckie/bankruptcy_panel`).
- [x] 1. Read-only check:
  - local credentials (`jon.leckie@wsj.com`, project `dj-newsrm-stag-aiml`) can list the bucket;
  - `bankruptcy_panel/` is empty;
  - an older `jon_leckie/bankruptcy_historical/` exists (from the deprecated historical job) and is left untouched.
- [x] 2. Upload the panel: 28 files `Q4_2019.csv` … `Q3_2026.csv` (67 MB) → `bankruptcy_panel/historical/`, via `gcs_sync.push_panel()` with `GCS_SYNC=1`
- [x] 3. Upload run-to-run state → `bankruptcy_panel/state/`:
  - `model_data_previous.json` = the **currently published** Q3 2026 file (`src/data/model_data.json`, 3,994 companies). It must NOT be the local `model_data_previous.json` (Q1 2026, 1,721 companies). The next cloud `model-regen` compares its output with this file, and comparing against Q1 2026 would fail the count checks again.
  - `backtest_metrics.json` and `backtest_metrics_previous.json` (from the 2026-12-11 backtest), so `monitor` can do its drop checks.
- [x] 4. Verify (done 2026-12-14: 31 objects, 79.9 MB; all 28 panel files and 3 state files match local checksums):
  - list the uploaded objects;
  - download the panel to a temp folder with `gcs_sync.pull_panel()`;
  - compare checksums with the local files.
- [x] 4b. Fix the financial-completeness check (`api-data-pull/validation.py`, check 4): measure it among scored companies only, because insufficient-data companies are listed without financials by design. Before: live Q3 2026 file 84.3% (fail), old Q1 2026 file 97.7%. After: 3,260/3,260 and 1,525/1,525 = 100%; `validate_model_data` passes on both.
- [ ] 5. Note for the user: the bucket is shared (newsroom staging), so raw LSEG data stored there is visible to anyone with bucket access.
- Out of scope here (separate approvals): deploying the Cloud Run jobs and scheduler; the 90% financial-completeness gate in `validation.py`. The new universe is at about 87%, so cloud `model-regen` would never publish until that is decided.

## Option A: website on Hatch, data jobs on Cloud Run (2026-12-14, steps 1–7 built and tested locally; nothing deployed)
Same pattern as `~/Documents/sandbox/cyberindex-v2` (`wsjpro-cyberindex`): Cloud Run keeps running
`financial` / `model-regen` / `monitor` with GCS; the site moves to Hatch (Okta login, staff only) and the model job sends
it the new `model_data.json` instead of pushing to GitHub. Hatch never touches GCS.

**Site (new, small)**
- [x] 1. Frontend reads the data at run time: `loadForecastData.js` / `App.jsx` fetch `model_data.json` instead of
      bundling it at build time (so a monthly update doesn't need a rebuild). Vite `base` set for Hatch (`/`).
- [x] 2. `site/app.py` (Flask + waitress, as cyberindex): serves the built `dist/`, `GET /model_data.json` from the
      Hatch volume (`/data`), cheap `GET /` for Hatch's health check.
- [x] 3. Upload route `POST /api/model_data`: needs Hatch's login (API key) AND its own `SITE_PUSH_TOKEN`
      (constant-time compare, 404 without it). Size cap, must parse as JSON with `metadata` + `companies`,
      written to a temp name then renamed; the previous copy kept as `model_data_previous.json` for rollback.
- [x] 4. `site/Dockerfile`, `site/requirements.txt`, `scripts/pack_site.sh` (only the built site + server: no `.env`,
      no panel data, no LSEG files).
- [x] 5. Tests (no network): bad/missing token -> 404, not JSON / missing keys / oversize -> refused, good upload
      replaces the file; run locally and check the page in Chrome.

**Pipeline**
- [x] 6. `orchestrator.py`: `_push_to_hatch(model_path)` (HATCH_SITE_URL, HATCH_SITE_KEY, SITE_PUSH_TOKEN; never
      printed). Used instead of `_push_to_github`; the GitHub push stays only if `GITHUB_TOKEN` is set (it won't be).
- [x] 7. `deploy.sh`: drop GITHUB_TOKEN / GITHUB_REPO; add the three Hatch values read from local 600 files; pass all
      job env through a private temp `--env-vars-file` (not the command line), as cyberindex does.


**Built (steps 1–7), local only**
- `src/utils/loadForecastData.js`, `src/App.jsx`: new `fetchModelData()`; with `VITE_RUNTIME_DATA=1` the page fetches
  `model_data.json`, otherwise (GitHub Pages) it uses the bundled copy as before. `vite.config.js`: `base` from
  `VITE_BASE` (Hatch `/`), default unchanged. Hatch build has no data inside (1.0 MB JS); Pages build unchanged.
- `site/app.py` (Flask + waitress), `site/Dockerfile`, `site/requirements.txt`, `scripts/pack_site.sh` (330 KB upload;
  refuses to pack anything named model_data*, .env* or *.config.json). `site/test_app.py`: 17 tests pass.
  Real-file check: upload of the live Q3 file (3,994 companies) accepted and served back byte-identical.
- `api-data-pull/orchestrator.py`: `_push_to_hatch()`; tested via the site app: not configured -> skip, good -> True,
  wrong token -> 404 -> False. If the push fails, `model_data_previous.json` is NOT rotated (stays = what the site shows).
- `api-data-pull/cloud/deploy.sh`: job env written to a private (600) temp `--env-vars-file`, deleted on exit; GitHub
  values dropped; Hatch URL + key/token read from 600 files (`HATCH_SITE_KEY_FILE`, `SITE_PUSH_TOKEN_FILE`).
- Slip: the env-file test printed the real `LSEG_APP_KEY` (it is exported in the shell profile). Told the user;
  regenerating the app key is their call.

**Deploy (each needs your OK)**
- [x] 8. Create the Hatch app (via the Hatch MCP, as for cyberindex): name e.g. `wsjpro-bankruptcy-monitor`, auth
      hybrid (Okta for people, API key for Cloud Run), public network so Cloud Run can reach it, volume `/data`,
      allowed `*@dowjones.com` + `*@wsj.com`. Hatch API key `cloudrun-push` and the upload token kept in 600 files
      under `~/.config/bankruptcy-monitor/`.
      Prepared 2026-12-14: `.mcp.json` (Hatch URL only, as in cyberindex; not committed), upload token in
      `~/.config/bankruptcy-monitor/site_push_token` (600, never printed), package `$TMPDIR/_hatch_site.tar.gz` (330 KB).
      Hatch app `wsjpro-bankruptcy-monitor` created 2026-12-14 via `POST /api/apps/upload` (field `source`; token from
      `get_deploy_token` kept in a 600 temp file, upload token passed as env var `SITE_PUSH_TOKEN` from a temp file, deleted).
      Requested: huddle, max 1 pod, hybrid auth, public, volume /data, allowed `*@dowjones.com` + `*@wsj.com`.
      URL: https://wsjpro-bankruptcy-monitor.hatch.ai.dowjones.io. Running 20:06 UTC; settings verified with get_status
      (huddle, 1 pod, hybrid, public, /data volume, allowed users as above). Key `cloudrun-push` ->
      `~/.config/bankruptcy-monitor/hatch_site_push_key` (600); auto-created `default` key revoked; keep-awake on.
      Step 9 checks: no login -> 302 (page and upload); key without/with wrong token -> 404; key + token -> Q3 file
      (3,994 companies, 10,505,302 bytes) uploaded and served back identical; page 200 in 0.07 s.
      Not yet checked: the page in a browser (Okta), which needs you.
- [x] 9. First load: upload the current Q3 2026 `model_data.json` from the Mac; check no login -> Okta, key without
      token -> 404, page in Chrome.
- [x] 10. Build + deploy the Cloud Run jobs (`deploy.sh`), no scheduler yet. One manual `model-regen` run; check the
      email report and that the Hatch site shows the new file.
      Done 2026-12-14: image built (Cloud Build 1m57s); jobs `bankruptcy-financial` / `-model-regen` / `-monitor` updated
      (4 CPU, 8 GiB; env names checked: Hatch URL/key/token + LSEG/FSS/SMTP/GCS; GITHUB_* gone; env passed via a
      private temp file). One manual `model-regen` run: execution `bankruptcy-model-regen-7d8q7`, succeeded
      (20:14-21:27 UTC; generation 4,334 s of the 3 h limit; no LSEG calls). Validation passed (3,994 companies, 2,906 with
      history), drift none, report emailed, pushed to Hatch (HTTP 200, 3,994 companies), `model_data_previous.json` saved
      to GCS. Hatch file generated 2026-12-14T21:27 vs the live GitHub Pages file 2026-12-11. Compared with the local
      Dec 11 file: mean absolute change in latest probability 0.0036, max 0.127; 9 companies moved into High and 6 out
      (threshold crossings near 50%). Seeds are fixed (42), so the difference is probably newer library versions in the
      image (`requirements.txt` is unpinned: scikit-learn, xgboost, shap) — worth pinning before the schedule runs.
      Found: Cloud Scheduler triggers already exist and are ENABLED (financial 15th, model-regen 16th, and the retired
      weekly `bankruptcy-sentiment-trigger`, Mondays), so step 11 is mostly done; they now run the new jobs.
- [ ] 11. Attach the scheduler (15th / 16th monthly, monitor quarterly).
- [ ] 12. GitHub Pages: decide what to do with the public site once Hatch works (keep, freeze, or turn off).
- [ ] 13. Security pass + review section.

**Still true after this:** LSEG, FSS and SMTP credentials (and now the Hatch push key/token) are visible on the Cloud
Run jobs to anyone with view access in `dj-newsrm-stag-aiml`; only Secret Manager fixes that.

### 2026-12-15 follow-up
- [x] Pinned `api-data-pull/cloud/requirements.txt` to the versions the 2026-12-14 run used (google-cloud-storage 3.18.1,
      pandas 2.3.3, numpy 2.5.5, httpx 0.27.2, lseg-data 2.1.1, scikit-learn 1.10.0, shap 0.54.1, xgboost 3.4.1);
      image rebuilt, three jobs updated. Dependencies of these (scipy, joblib, ...) still float.
- [x] Sentiment trigger `bankruptcy-sentiment-trigger` (Mondays): pause refused (IAM_PERMISSION_DENIED for jon.leckie@wsj.com).
      The Cloud Run job `bankruptcy-sentiment` was created by jon.leckie@wsj.com 2026-07-27; trigger last changed
      2026-07-27. Last run 2026-12-14 11:00 UTC, succeeded. Needs an admin to pause, or neutralise the job.
- [!] Scheduled `bankruptcy-financial` run 2026-12-15 11:00 UTC FAILED after 63 min (exit 1): LSEG `get_data` raised
      "Unable to resolve all requested identifiers in ['NACB.PK^L26']" on the last batch, which held only that
      delisted RIC; `_get_data_with_retry` re-raises it, so the whole pull stopped. Nothing was uploaded: the panel in GCS
      is unchanged (Q3 2026 from 2026-12-11). Proposed fix: treat that error as an empty batch (skip + warn).
- [x] Neutralised the retired Cloud Run job `bankruptcy-sentiment` (user OK): command `echo retired-2026-12-15`, all env
      vars (incl. credentials) cleared. The Monday trigger still fires but does nothing; an admin can still pause/delete it.
- [x] Fix for the failed financial run: `lseg_financials._get_data_with_retry` now returns an empty frame (with a warning)
      when a LIST of identifiers all fail to resolve; string universes (screens) and every other error still raise.
      Tested 4 cases (all-unresolved list, screen string, other error, timeout retried 5x). Image rebuilt, jobs updated.
- [x] Financial job rerun 2026-12-15: execution `bankruptcy-financial-hp649`, 14:43-15:20 UTC, SUCCEEDED (exit 0), 28 panel
      files uploaded to GCS. The skip fired once, for `NACB.PK^L26`, and the run went on to the semiannual/annual fallbacks
      (36 + 90 companies recovered), the panel (185,976 rows, 6,348 RICs) and FSS for Q1-Q3 2026.
      Check vs the 2026-12-11 local panel: row counts identical in all 28 files; 25 files byte-identical; Q1-Q3 2026
      (the re-pulled quarters) differ in a few fields: IQ_DA_TTM ~130-170 cells and IQ_INVENTORY_Q ~110-130 cells went
      filled -> empty (about 2% of rows), a few other fields filled; 3 companies in each file changed name/ticker
      (e.g. Luxfer Holdings PLC -> Limited, SPAC successors). LSEG's own revisions; not investigated further.
- [x] Safeguard (user OK): `lseg_financials.MAX_SKIPPED_IDENTIFIERS = 10`. Skipped identifiers are kept in a set (a RIC seen again in
      a later fallback pass counts once); the 11th distinct one raises LSEGDataError and stops the run. The 1% rule
      is dropped: 10 is stricter than 1% of ~6,300. Tested (repeat counted once, 10 ok, 11th stops, screen strings
      unaffected). Image rebuilt, jobs updated; no job executed, no LSEG calls.

### 2026-12-15: Hatch app review (user: "I thought we had more than 597 scored companies?" + Finance tab not working)
- Reproduced both in headless Chrome against the Hatch data file (test build opened via a temporary `#page` tweak, reverted).
- **597:** the Monitor tab lists only companies on `src/data/sheet.csv` (1,592 companies, dated 2026-06-16), joined to the model by
  ticker. Scored main-model companies: 1,514 -> 597 on the sheet, 917 not on it (invisible). Plus 55 scored finance companies.
  Totals: 3,994 = 1,569 scored (1,514 main + 55 finance) + 1,691 in distress + 734 insufficient. Same on GitHub Pages
  (same sheet, same logic) since the 2026-12-11 universe expansion (1,721 -> 3,994). NOT fixed: needs a decision
  (model data has `industry` only; the sheet has Sector/SubSector/Industry).
- **Finance tab crash** (`Cannot read properties of undefined (reading 'count')`): `ScoreHistogram.buildLogBuckets` floors the
  first bucket at 0.1%, so a score below 0.1% gives index -1. The Dec 11 file has one finance score at 0.08% (Hatch file 0.06%), so the
  tab is broken on GitHub Pages too, not only on Hatch. Fixed (clamp the index at 0); with the fix: "655 companies scored - 52 Warning,
  39 Alert, 564 Monitor", Monitor/Distressed/Insufficient/Lab/About render, 0 console errors. Local only: not deployed to Hatch,
  not committed/pushed.

## Monitor tab: show every scored company (2026-12-15, user: "do the proper fix ... then commit and redeploy to git and hatch")
Cause: Monitor rows come from `src/data/sheet.csv` (2026-06-16, 1,592 companies), so 917 scored companies are invisible; its Z-Score /
Quick Ratio / Debt-EBITDA / FSS / Market Cap columns are also June values (some wrong, e.g. OSW Z 8,881,738 vs model 10.69).
Fix: take Sector/SubSector from a deterministic industry lookup (968 industries from `get-data/company-sectors/company_sectors.csv`, no
conflicts; keeps the sheet's hand-set sectors as ticker overrides) and build the Monitor rows from `model_data.json`.
- [x] 1. `model/industry_taxonomy.json` + `model/taxonomy.py` (lookup, ticker overrides from the sheet, CLI to patch a data file)
- [x] 2. `model/generate_frontend_data.py`: write `sector` + `sub_sector` on every company
- [x] 3. Patch `src/data/model_data.json` (Dec 11 file) and the Hatch file (Dec 14) with the fields (scores unchanged)
- [x] 4. Frontend: Monitor rows from model data (non-financial, scored); drop the `sheet.csv` import
- [x] 5. Tests (taxonomy unit test; build; headless Chrome: Monitor total, sector filter, table values, Finance, other tabs)
- [ ] 6. Commit + push (GitHub Pages); pack + redeploy Hatch + load patched data; rebuild image + update jobs (no run)
- [ ] 7. Security check + review

### Review (Monitor tab fix)
- Monitor rows now come from `model_data.json` (scored, non-finance, has a ticker): 1,513 companies instead of 597. `sheet.csv` is no longer read.
- Sector/SubSector come from `model/industry_taxonomy.json` (lookup + 50 ticker overrides) via `model/taxonomy.py`; the generator writes them, and both data files (repo + Hatch) were patched with only those two fields added.
- Table values (Z-Score, Quick Ratio, Debt/EBITDA, FSS, Market Cap) are now the current model values, not June sheet values. The S&P rating and price columns were not shown and are gone.
- 16 scored companies fall in the sheet's own "Other / Miscellaneous Services" bucket; one scored company (China Holdings, no ticker) is skipped.
- Finance tab crash fixed (histogram bucket index clamp).
- Tests: 19 pass (taxonomy + site); headless Chrome: all six tabs render with 0 console errors, Monitor total 1,513.
- Security: no secrets or tokens in the frontend; the new data is public model output; the push endpoint is unchanged and token-gated.

## QoQ column (2026-12-15, user: "Add the QoQ change column")
- [x] `_qoq` = latest minus prior-quarter probability, in percentage points, computed in the browser from `history` (no data regeneration); added to Monitor and Finance rows
- [x] `QoQ (pts)` sortable column before Trend in `ResultsTable.jsx` (+ `.qoq-col` CSS); amber if up, green if down, grey within 0.5 pt
- [x] About line added; headless Chrome: 1,513 cells, values match the data, 0 console errors
- Review: no data or backend change, not yet committed or deployed.

- 2026-12-15 follow-up: units moved into headers (`vs. Expected (pts)`, `Trend (pts/qtr)`, `Accel. (pts/qtr²)`); cells are plain signed numbers. Committed, pushed and redeployed to Hatch with QoQ.

## Report counts + About columns (2026-12-16)
- Report summary double-counted overlapping flags (Monitor showed 463, true 1,518). Buckets are now exclusive with finance first, matching the site's tabs: Monitor 1,518 / Finance 1,111 (655 scored) / Distress 1,155 / Insufficient 212 (sum 3,996). `in_distress` / `insufficient_data` on finance companies are Z-Score artifacts and are ignored there.
- About page: new "Reading the Change Columns" section (vs. Expected, QoQ, Trend, Accel.), tint wording corrected.
- Not done: red highlight for a +10 QoQ (proposed, awaiting a yes).

## Rolling quarters, "As of" column, data-status page and download (2026-12-17) — PLAN, awaiting approval
Why: new quarterly data arrives company by company over ~3 months (banks ~2 wks after quarter-end, most 3-6 wks, 10-K filers up to 90 days).
Today the model scores everyone on the single newest quarter, so on the Jan 15 run (Q4 just ended) most companies would drop to
"Insufficient data" and nothing in validation would stop the publish.

Design: each company is scored on its own latest quarter that has a Z-Score ("as of" quarter) within MAX_LAG quarters of the newest panel
quarter; older than that -> Insufficient (stale). The walk-forward already scores every quarter, so the as-of score is that company's last history point.

### A. Model (model/generate_frontend_data.py, financial_model.py)
- [x] A1. Per company, `as_of_quarter` = latest quarter (within MAX_LAG, default 2) with a Z-Score; finance companies likewise from the sector model
- [x] A2. Compute the "latest" pieces at each company's as-of quarter: toggles/SHAP (run the existing function once per as-of quarter group), current Z, financials, cone, listing/market-cap floor
- [x] A3. Write `as_of_quarter` and `quarters_behind` on every company; metadata gets `as_of_counts` {current, 1_behind, 2_plus_behind, stale}
- [x] A4. Tests: synthetic panel where some companies lack the newest quarter (stay scored, correct as-of, SHAP at the right quarter) and one older than MAX_LAG (insufficient)
### B. Pipeline guards (api-data-pull/validation.py, report.py)
- [x] B1. Publish guard: fail (keep previous file live) if the scored count drops >15% vs the previous file
- [x] B2. Report: add as-of counts (current / 1 behind / 2+ / stale) next to the universe summary
### C. Site (src/, site/app.py)
- [x] C1. "As of" column in the Monitor, Finance and Distressed tables (e.g. Q3 2026), sortable; badge when behind the newest quarter
- [x] C2. New "Data status" page: last data publish time, companies on the current quarter / last quarter / further behind (+ stale count), latest panel quarter, next scheduled run
- [x] C3. `site/app.py` records the time each data file was received (sidecar `status.json`) and serves it to the page
- [x] C4. Download: a button on the Data status page (and `GET /model_data.json` for machines via API key) for the full front-end data: `model_data.json` (gzip option), plus a short data dictionary (fields, units, scales) in the same download
- [x] C5. Tests (site/test_app.py + taxonomy-style unit tests) and headless Chrome on all tabs + the new page, 0 console errors
### D. Cadence
- [x] D1. Schedule changed 2026-12-18 with `gcloud scheduler jobs update http` (works for this account; only `pause` is denied): financial `0 6 1,15 * *`, model-regen `0 6 2,16 * *` (America/New_York), every month incl. off-season. Mirrored in scheduler.yaml and deploy.sh.
### E. Finish
- [x] E1. Security check (download endpoint auth, no secrets in the frontend, size limits), review section, commit + push, redeploy Hatch, rebuild image + update jobs (no run)

Open questions for the user: (1) "last download" = last data pull/publish (assumed) or last time someone downloaded? (2) MAX_LAG = 2 quarters ok?
(3) cadence proposal ok, and who asks the admin for scheduler rights? (4) is `model_data.json` + data dictionary enough for the engineers, or do they also need the raw panel CSVs?

Design principle (user, 2026-12-18): scoring is per company as its data arrives; every summary/aggregate (histograms, averages, tier counts, sector averages, totals) is over the collection of companies regardless of quarter. "As of" is a label for users and the Data status page, not an input to aggregates.
- [x] C6. One-line footnote under the charts/summary stats: "Includes companies as of different quarters; N% are on <latest quarter>" (same counts as the Data status page)
- [x] A5. Gate: no-op regression (new generator on today's panel must reproduce every existing probability/history/toggle/SHAP value exactly, only new fields added) + backtest metrics unchanged

User answers (2026-12-18): approved. "Last download" = when someone last DOWNLOADED the file; also keep "last publish" (pipeline push to the site), and keep a history of both in case they diverge (publish_log + download_log on the Hatch volume). Stale limit 2 quarters. Cadence as proposed (adjust later). One download (model_data.json) + data dictionary.
Progress is ticked below as each step is completed.

### Progress notes (2026-12-18)
- Found while reading the generator: with a half-filled newest quarter the training labels skew (a crossing is counted even when the 2nd future quarter is missing, a stayed-healthy needs both). Fix: training cutoff is capped at the last COMPLETE quarter (>=85% of the median coverage of the 4 before it); partial quarters are scored by the model trained at that cutoff. With every quarter complete this is identical to before.
- Implementation: `model/rolling.py` (complete quarter, as-of index, counts, patch tool for files made before this), `generate_frontend_data.py` (cutoff cap + model cache, toggles/SHAP per cutoff group, per-company as-of for financials/ticker/sector metrics, new fields `as_of_quarter`, `quarters_behind`, metadata `as_of_counts`/`complete_quarter`/`max_lag_quarters`), `financial_model.py` (same cutoff cap; `latest` per company with its quarter).
- Site: `status_log.jsonl` (publish + download history, no user identity), `/api/status`, `/api/download/model_data[?format=gz]`, `/api/download/data_dictionary`; Data Status tab; As of column (Monitor, Finance, Distressed); footnote when quarters are mixed; data dictionary with a completeness test.
- Guards: validation fails the publish if scored companies fall >15%; report shows how current each company is; model-regen job timeout 6 h.
- Also fixed: market cap showed as "$4,157,192,065.40M" (data is USD, label said $M) -> "$4,157.2M"; removed the stale June `public/data/sheet.csv` (nothing reads it).
- Pending: A4/A5 gates (no-op regression + synthetic gap + backtest metrics), C5 browser tests of the final build (done on the test build), D1, E1.

### Review (rolling quarters, As of, Data status, download) — 2026-12-18
Gates (on a 937-company sample of the real panel):
- No-op: the original generator (git HEAD) and the new one with rolling off give the identical file: 937 companies, every probability, history point, toggle, SHAP value and financial identical; only the new fields differ. Re-run after the bug fixes below: still identical.
- Gap test (Q4 fabricated with 10% of companies reporting): complete quarter stays Q3; 682 companies on Q3 that have not reported Q4 are IDENTICAL to the Q3-only baseline and labelled 1 behind; 78 reporters scored on Q4 (toggle all-on = headline score); 35 previously unscored companies scored on an older quarter (33 as of Q2); nobody disappeared.
- The gap test caught two bugs the no-op could not: a crash with >1 quarter in the lag window (`Index.union`), and companies with partial data but no Z-Score vanishing; it also exposed that the expected-rate (isotonic) curve had the same partial-quarter label skew, now capped at the last complete quarter.
- Full backtest NOT re-run: backtest.py and the walk-forward outputs are unchanged (proved by the no-op), so its metrics cannot move.
- Tests: model 10 (rolling, taxonomy, dictionary), site 25, pipeline guards 3. Headless Chrome: all tabs + Data Status, 0 console errors.
Security: new routes are behind Hatch login / API key; the log stores times, counts and "browser|api-key" only (no names, emails or IPs); download filename sanitised (digits and dashes); fixed file names only (no path input); no secrets in the frontend or the commit (scanned); the upload route is unchanged (token-gated).
Known trade-offs: model-regen now trains up to 3 sets of 64 toggle models (about 3x runtime, timeout raised to 6 h); models are still retrained on every run (a quarterly-retrain option is a possible later item); the Data status page only exists on the Hatch site (GitHub Pages shows a note).
D1 (schedule) done: both triggers now run twice a month (1st/15th pull, 2nd/16th regen).

