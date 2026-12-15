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
    monitor     — Quarterly: walk-forward backtest (--quick) + monitoring alerts
                  (model/monitor.py). Alerts are logged and emailed.

Usage:
    python orchestrator.py --mode sentiment
    python orchestrator.py --mode financial --full
    python orchestrator.py --mode model-regen
    python orchestrator.py --mode validate
    python orchestrator.py --mode monitor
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


def run_financial(batch_size=None, full=False, dry_run=False, recent=3):
    """
    Mode: financial — rebuild the latest completed calendar quarters from LSEG.

    Uses build_quarterly_panel.py so ongoing pulls are built exactly like the
    backfill: calendar-quarter alignment, TTM flows, quarter-end market cap,
    delisted companies kept. The latest `recent` quarters are rewritten because
    late filers and restatements keep landing for ~2 quarters after quarter end.
    `--full` rewrites every quarter since the study start.
    (batch_size is ignored; kept for CLI compatibility.)
    """
    logger.info("=" * 60)
    logger.info("MODE: FINANCIAL SWEEP (calendar-quarter panel)")
    logger.info("=" * 60)

    argv = [] if full else ["--recent", str(recent)]
    if dry_run:
        logger.info(f"[DRY RUN] Would run build_quarterly_panel.py {' '.join(argv)}")
        _log_run("financial", "dry_run", {"args": argv})
        return

    import gcs_sync
    if not full:
        gcs_sync.pull_panel()          # --recent keeps older quarters + saved FSS
    import build_quarterly_panel
    build_quarterly_panel.main(argv)
    gcs_sync.push_panel()

    import sanity_check
    warnings, _ = sanity_check.run(HISTORICAL_OUTPUT_DIR, n_quarters=min(recent, 2))

    _log_run("financial", "success", {
        "args": argv,
        "sanity_warnings": warnings,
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


def _push_to_hatch(model_path: Path):
    """Send model_data.json to the website on Hatch (site/app.py, POST /api/model_data).

    Needs HATCH_SITE_URL, HATCH_SITE_KEY (Hatch API key: gets past Hatch's login) and SITE_PUSH_TOKEN (the
    site's own upload token). None of them is ever logged. Returns True/False, or None when not configured.
    """
    import httpx

    url, key, token = (os.environ.get(k) for k in ("HATCH_SITE_URL", "HATCH_SITE_KEY", "SITE_PUSH_TOKEN"))
    if not (url and key and token):
        logger.warning("HATCH_SITE_URL / HATCH_SITE_KEY / SITE_PUSH_TOKEN not set — skipping Hatch push")
        return None
    try:
        resp = httpx.post(url.rstrip("/") + "/api/model_data", content=model_path.read_bytes(),
                          headers={"X-API-Key": key, "X-Site-Token": token,
                                   "Content-Type": "application/json"},
                          timeout=120, follow_redirects=False)
    except httpx.HTTPError as e:
        logger.error(f"Hatch push failed: {type(e).__name__}")
        return False
    if resp.status_code == 200:
        logger.info(f"Pushed model_data.json to Hatch ({resp.json().get('companies')} companies)")
        return True
    logger.error(f"Hatch push failed: HTTP {resp.status_code} {resp.text[:200]}")
    return False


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
    import gcs_sync
    gcs_sync.pull_panel()
    gcs_sync.pull_state(["model_data_previous.json"])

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

    # Input drift: does the latest quarter look like the training data? (warn only)
    from model import drift
    drift_warnings, drift_report = drift.run(HISTORICAL_DATA_DIR)
    for w in drift_warnings:
        logger.warning(f"Drift: {w}")

    # Run validation
    from validation import validate_model_data
    model_path = FRONTEND_DATA_DIR / "model_data.json"

    # Compare with the previously published version (if there is one). Never
    # seed "previous" from the new file — that would compare it with itself.
    previous_path = FRONTEND_DATA_DIR / "model_data_previous.json"
    is_valid, issues = validate_model_data(
        model_path, previous_path if previous_path.exists() else None)

    if not is_valid:
        logger.error(f"Validation FAILED: {issues}")
        _log_run("model-regen", "validation_failed", {
            "elapsed_seconds": elapsed,
            "issues": issues,
            "drift_warnings": drift_warnings,
        })
        return

    logger.info("Validation PASSED")

    # Generate and send change report
    from report import generate_change_report, send_email_report
    report = generate_change_report(model_path, previous_path if previous_path.exists() else None)
    report += "\n\nINPUT DRIFT (latest quarter vs previous 8):\n" + (
        "\n".join(f"  - {w}" for w in drift_warnings) if drift_warnings else "  none")
    logger.info("Change report:\n" + report)
    send_email_report(report)

    # Publish: the website on Hatch. The GitHub push (GitHub Pages) runs only if GITHUB_TOKEN is set.
    published = _push_to_hatch(model_path)
    if os.environ.get("GITHUB_TOKEN"):
        _push_to_github(model_path)
    if published is False:
        # keep "previous" = what the site still shows, so the next run compares with that
        _log_run("model-regen", "publish_failed", {"elapsed_seconds": elapsed})
        return

    # Rotate: current becomes previous for next run
    import shutil
    shutil.copy2(model_path, previous_path)
    gcs_sync.push_state(["model_data_previous.json"])

    _log_run("model-regen", "success", {
        "elapsed_seconds": elapsed,
        "output": str(model_path),
        "drift_warnings": drift_warnings,
    })


def run_monitor(dry_run=False):
    """
    Mode: monitor — quarterly health check of both models.
    Re-runs the honest walk-forward backtest (quick: no shuffled / survivorship /
    leak reruns) and checks it against fixed floors and the previous backtest.
    """
    logger.info("=" * 60)
    logger.info("MODE: MONITOR")
    logger.info("=" * 60)
    if dry_run:
        logger.info("[DRY RUN] Would run model.backtest --quick and model.monitor")
        _log_run("monitor", "dry_run", {})
        return

    from model import backtest, monitor
    import gcs_sync
    gcs_sync.pull_panel()
    gcs_sync.pull_state(["backtest_metrics.json"])   # becomes "previous" for the drop checks
    start = time.time()
    results = backtest.main(quick=True)
    alerts = monitor.run()
    gcs_sync.push_state(["backtest_metrics.json", "backtest_metrics_previous.json"])
    status = "alerts" if alerts else "ok"
    for a in alerts:
        logger.warning(f"Monitor: {a}")
    summary = {
        "main_auc": results.get("main", {}).get("auc"),
        "grey_zone_auc": results.get("main_grey_zone", {}).get("auc"),
        "financial_auc": results.get("financial", {}).get("auc"),
    }
    from report import send_email_report
    send_email_report(
        "MODEL MONITOR — " + ("ALERTS" if alerts else "all metrics within bounds") + "\n\n"
        + "\n".join(f"{k}: {v}" for k, v in summary.items()) + "\n\n"
        + ("\n".join(f"  - {a}" for a in alerts) if alerts else ""))
    _log_run("monitor", status, {"elapsed_seconds": round(time.time() - start), "alerts": alerts, **summary})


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
        choices=["sentiment", "financial", "model-regen", "validate", "monitor"],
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
    elif args.mode == "monitor":
        run_monitor(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
