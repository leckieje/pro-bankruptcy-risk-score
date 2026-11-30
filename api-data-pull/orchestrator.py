#!/usr/bin/env python3
"""
orchestrator.py — Unified pipeline entry point for automated updates.

Modes:
    sentiment   — FSS scores only, current quarter (~2 min). Run weekly.
    financial   — FSS + LSEG full pull, current quarter (~20 min). Run monthly.
                  Financial data is quarterly (10-Q/10-K filings); companies report
                  over a 6-8 week window after quarter end. Monthly pulls catch
                  newly-filed reports as they appear.
    model-regen — Full scoring pipeline → model_data.json (~20 min).
                  Only triggers when >=80% of companies have fresh quarter data.
    validate    — Run QA checks on existing model_data.json

Usage:
    python orchestrator.py --mode sentiment
    python orchestrator.py --mode financial --full
    python orchestrator.py --mode model-regen
    python orchestrator.py --mode validate
    python orchestrator.py --mode sentiment --dry-run
"""

import argparse
import json
import logging
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import (
    load_env, CACHE_DIR, OUTPUT_DIR, HISTORICAL_OUTPUT_DIR,
    DEFAULT_BATCH_SIZE, DEFAULT_LOOKBACK_DAYS,
)

logger = logging.getLogger(__name__)

PIPELINE_LOG_PATH = OUTPUT_DIR / "pipeline_runs.jsonl"


def _current_quarter_label() -> str:
    today = date.today()
    q = (today.month - 1) // 3 + 1
    return f"Q{q}_{today.year}"


def _log_run(mode: str, status: str, metrics: dict):
    """Append a run record to the pipeline log."""
    record = {
        "timestamp": datetime.now().isoformat(),
        "mode": mode,
        "status": status,
        "metrics": metrics,
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(PIPELINE_LOG_PATH, "a") as f:
        f.write(json.dumps(record) + "\n")
    logger.info(f"Run logged: {mode} — {status}")


def run_sentiment(batch_size=None, dry_run=False):
    """
    Mode: sentiment — FSS scores only for the current quarter.
    Fast update (~2 min) that refreshes sentiment signals without touching financials.
    """
    logger.info("=" * 60)
    logger.info("MODE: SENTIMENT REFRESH")
    logger.info("=" * 60)

    from universe import snapshot_universe, load_registry

    # Step 1: Update universe registry
    taxonomy_cache = CACHE_DIR / "fss_companies.json"
    if taxonomy_cache.exists():
        with open(taxonomy_cache) as f:
            taxonomy = json.load(f)
        from filters import filter_active_listed_usa, exclude_etfs
        filtered = exclude_etfs(filter_active_listed_usa(taxonomy))
        registry = snapshot_universe(filtered)
        logger.info(f"Universe: {len(filtered)} companies")
    else:
        logger.warning("No taxonomy cache — run `python main.py` first")
        filtered = []

    if dry_run:
        logger.info("[DRY RUN] Would pull FSS scores for current quarter")
        _log_run("sentiment", "dry_run", {"companies": len(filtered)})
        return

    # Step 2: Pull FSS scores only
    from fss_pipeline import run_fss_pipeline

    fss_df = run_fss_pipeline(
        batch_size=batch_size,
        lookback_days=DEFAULT_LOOKBACK_DAYS,
        refresh_cache=False,
    )
    logger.info(f"FSS result: {len(fss_df)} companies with scores")

    # Step 3: Update current quarter CSV (FSS columns only)
    quarter = _current_quarter_label()
    quarter_path = HISTORICAL_OUTPUT_DIR / f"{quarter}.csv"

    if quarter_path.exists():
        import pandas as pd
        existing = pd.read_csv(quarter_path)
        fss_cols = ["FSS_Score_Avg", "FSS_Score_Max", "FSS_Weekly_Change_Avg",
                    "FSS_Total_Articles", "FSS_Negative_Articles", "FSS_Positive_Articles"]

        if "_CompanyCode" in fss_df.columns and "CompanyCode" in existing.columns:
            fss_update = fss_df.rename(columns={"_CompanyCode": "CompanyCode"})
            fss_update = fss_update[["CompanyCode"] + [c for c in fss_cols if c in fss_update.columns]]
            existing = existing.drop(columns=[c for c in fss_cols if c in existing.columns], errors="ignore")
            merged = existing.merge(fss_update, on="CompanyCode", how="left")
            merged.to_csv(quarter_path, index=False)
            logger.info(f"Updated FSS columns in {quarter_path}")
    else:
        logger.warning(f"No existing CSV for {quarter} — run 'financial' mode first")

    _log_run("sentiment", "success", {
        "companies_scored": len(fss_df),
        "quarter": quarter,
    })


def run_financial(batch_size=None, full=False, dry_run=False):
    """
    Mode: financial — Full FSS + LSEG pull for the current quarter.
    Catches newly-filed 10-Q/10-K financials.
    """
    logger.info("=" * 60)
    logger.info("MODE: FINANCIAL SWEEP")
    logger.info("=" * 60)

    from universe import snapshot_universe

    # Step 1: Update universe
    taxonomy_cache = CACHE_DIR / "fss_companies.json"
    if taxonomy_cache.exists():
        with open(taxonomy_cache) as f:
            taxonomy = json.load(f)
        from filters import filter_active_listed_usa, exclude_etfs
        filtered = exclude_etfs(filter_active_listed_usa(taxonomy))
        snapshot_universe(filtered)
    else:
        filtered = []

    effective_batch = None if full else (batch_size or DEFAULT_BATCH_SIZE)

    if dry_run:
        logger.info(f"[DRY RUN] Would pull FSS + LSEG for {len(filtered)} companies")
        _log_run("financial", "dry_run", {"companies": len(filtered)})
        return

    # Step 2: Run full pipeline (reuse main.py logic)
    from fss_pipeline import run_fss_pipeline
    from matching import run_matching
    from lseg_pipeline import run_lseg_pipeline
    from merge import merge_and_output

    fss_df = run_fss_pipeline(
        batch_size=effective_batch,
        lookback_days=DEFAULT_LOOKBACK_DAYS,
        refresh_cache=False,
    )
    logger.info(f"FSS: {len(fss_df)} companies")

    if fss_df.empty:
        logger.error("No FSS data — aborting")
        _log_run("financial", "failed", {"reason": "no_fss_data"})
        return

    match_df = run_matching(fss_df, refresh_cache=False)

    _US_SUFFIXES = (".O", ".N", ".A", ".K", ".OQ", ".PK", ".NB")
    verified_rics = match_df.loc[
        match_df["verified"] == True, "lseg_ric"
    ].tolist() if "verified" in match_df.columns else []
    verified_rics = [
        r for r in verified_rics
        if r and any(r.endswith(s) for s in _US_SUFFIXES) and "^" not in r
    ]

    if verified_rics:
        lseg_df = run_lseg_pipeline(verified_rics)
    else:
        import pandas as pd
        lseg_df = pd.DataFrame()

    output_path = merge_and_output(fss_df, match_df, lseg_df)
    logger.info(f"Output: {output_path}")

    # Step 3: Copy to historical directory as current quarter
    quarter = _current_quarter_label()
    hist_path = HISTORICAL_OUTPUT_DIR / f"{quarter}.csv"
    HISTORICAL_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    import shutil
    shutil.copy2(output_path, hist_path)
    logger.info(f"Copied to historical: {hist_path}")

    _log_run("financial", "success", {
        "companies_total": len(fss_df),
        "lseg_rics": len(verified_rics),
        "quarter": quarter,
    })



def _push_to_github(model_path: Path):
    """Push model_data.json to GitHub repo via the Contents API."""
    import base64
    import httpx

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        logger.warning("GITHUB_TOKEN not set — skipping GitHub push")
        return

    repo = os.environ.get("GITHUB_REPO", "leckieje/wsjpro-bankruptcy-monitor")
    file_path_in_repo = "src/data/model_data.json"
    api_url = f"https://api.github.com/repos/{repo}/contents/{file_path_in_repo}"

    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }

    # Get current file SHA (required for update)
    resp = httpx.get(api_url, headers=headers)
    sha = resp.json().get("sha") if resp.status_code == 200 else None

    content = model_path.read_bytes()
    payload = {
        "message": "Update model_data.json (automated pipeline)",
        "content": base64.b64encode(content).decode(),
        "branch": "main",
    }
    if sha:
        payload["sha"] = sha

    resp = httpx.put(api_url, headers=headers, json=payload)
    if resp.status_code in (200, 201):
        logger.info(f"Pushed model_data.json to GitHub ({repo})")
    else:
        logger.error(f"GitHub push failed ({resp.status_code}): {resp.text}")


def run_model_regen(dry_run=False):
    """
    Mode: model-regen — Retrain models and regenerate model_data.json.
    Runs unconditionally — the model handles per-company data staleness
    gracefully via its 6-quarter lookback window.
    """
    logger.info("=" * 60)
    logger.info("MODE: MODEL REGENERATION")
    logger.info("=" * 60)

    if dry_run:
        logger.info("[DRY RUN] Would retrain models and generate model_data.json")
        _log_run("model-regen", "dry_run", {})
        return

    from model.generate_frontend_data import main as generate_main
    from model.config import HISTORICAL_DATA_DIR, FRONTEND_DATA_DIR

    if not HISTORICAL_DATA_DIR.exists():
        logger.error(f"Historical data directory not found: {HISTORICAL_DATA_DIR}")
        _log_run("model-regen", "failed", {"reason": "no_historical_data"})
        return

    start_time = time.time()
    try:
        generate_main(data_dir=HISTORICAL_DATA_DIR, output_dir=FRONTEND_DATA_DIR)
    except Exception as e:
        logger.error(f"Model generation failed: {e}")
        _log_run("model-regen", "failed", {"reason": str(e)})
        raise

    elapsed = time.time() - start_time
    logger.info(f"Model generation completed in {elapsed:.0f}s")

    # Run validation
    from validation import validate_model_data
    model_path = FRONTEND_DATA_DIR / "model_data.json"

    # Save previous version for comparison
    previous_path = FRONTEND_DATA_DIR / "model_data_previous.json"
    if model_path.exists() and not previous_path.exists():
        import shutil
        shutil.copy2(model_path, previous_path)

    is_valid, issues = validate_model_data(model_path, previous_path)

    if not is_valid:
        logger.error(f"Validation FAILED: {issues}")
        _log_run("model-regen", "validation_failed", {
            "elapsed_seconds": elapsed,
            "issues": issues,
        })
        return

    logger.info("Validation PASSED")

    # Generate and send change report
    from report import generate_change_report, send_email_report
    report = generate_change_report(model_path, previous_path)
    logger.info("Change report:\n" + report)
    send_email_report(report)

    # Push to GitHub (triggers deploy via existing deploy.yml)
    _push_to_github(model_path)

    # Rotate: current becomes previous for next run
    import shutil
    shutil.copy2(model_path, previous_path)

    _log_run("model-regen", "success", {
        "elapsed_seconds": elapsed,
        "output": str(model_path),
    })


def run_validate():
    """Mode: validate — Check existing model_data.json without regenerating."""
    logger.info("=" * 60)
    logger.info("MODE: VALIDATE")
    logger.info("=" * 60)

    from validation import validate_model_data
    from model.config import FRONTEND_DATA_DIR

    model_path = FRONTEND_DATA_DIR / "model_data.json"
    if not model_path.exists():
        logger.error(f"model_data.json not found at {model_path}")
        return

    is_valid, issues = validate_model_data(model_path)
    if is_valid:
        logger.info("Validation PASSED — all checks OK")
    else:
        logger.error(f"Validation FAILED:")
        for issue in issues:
            logger.error(f"  - {issue}")


def parse_args():
    parser = argparse.ArgumentParser(description="Bankruptcy monitor pipeline orchestrator")
    parser.add_argument(
        "--mode", required=True,
        choices=["sentiment", "financial", "model-regen", "validate"],
        help="Pipeline mode to run"
    )
    parser.add_argument(
        "--batch-size", type=int, default=None,
        help="Limit number of companies (for testing)"
    )
    parser.add_argument(
        "--full", action="store_true",
        help="Process all companies (overrides --batch-size)"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Log what would happen without making API calls"
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Enable debug logging"
    )
    return parser.parse_args()


def main():
    args = parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    load_env()

    if args.mode == "sentiment":
        run_sentiment(batch_size=args.batch_size, dry_run=args.dry_run)
    elif args.mode == "financial":
        run_financial(batch_size=args.batch_size, full=args.full, dry_run=args.dry_run)
    elif args.mode == "model-regen":
        run_model_regen(dry_run=args.dry_run)
    elif args.mode == "validate":
        run_validate()


if __name__ == "__main__":
    main()
