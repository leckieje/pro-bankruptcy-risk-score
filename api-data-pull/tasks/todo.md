# API Data Pull Pipeline — Todo

## Implementation

- [x] Create `config.py` — env var loading, paths, constants
- [x] Create `filters.py` — ETF/fund exclusion logic
- [x] Create `fss_pipeline.py` — FSS taxonomy + sentiment scoring
- [x] Create `matching.py` — FSS-to-LSEG RIC matching with cache
- [x] Create `lseg_pipeline.py` — LSEG financial data (current + prior)
- [x] Create `merge.py` — combine FSS + LSEG into final CSV
- [x] Create `main.py` — CLI entrypoint orchestrating all steps
- [x] Create `requirements.txt`
- [x] Create `.env.example`
- [x] Create `.gitignore`
- [x] Add `.gitkeep` files to output/ and cache/
- [x] Verify imports and config loading work

## Review

All pipeline files created and verified:
- `config.py` loads .env from both project root and local directory
- `filters.py` correctly excludes ETFs/Funds/Trusts and non-Active/Listed/USA companies
- `fss_pipeline.py` uses async SentimentClient, caches taxonomy, batches extractions
- `matching.py` wraps lseg_financials.match_companies with JSON caching
- `lseg_pipeline.py` pulls current+prior quarter data, renames with _Current/_Prior suffixes, fetches credit ratings
- `merge.py` joins all three datasets and outputs dated + latest CSVs
- `main.py` orchestrates all steps with CLI flags for batch size, skip steps, caching

No credentials are hardcoded. All sensitive values come from .env files.
