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
