#!/usr/bin/env python3
"""
historical.py — Pull 13 quarters of historical FSS + LSEG data.

Produces one CSV per quarter in output/historical/.
Checkpoints per quarter: completed quarters are skipped on re-run.

Usage:
    python historical.py                          # All 13 quarters (skip completed)
    python historical.py --quarters Q1_2026       # Specific quarter(s)
    python historical.py --force                  # Re-run even if output exists
    python historical.py --skip-fss              # LSEG only
    python historical.py --skip-lseg             # FSS only
    python historical.py --batch-size 50         # Limit companies (testing)
"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))

from config import (
    CACHE_DIR,
    FSS_CHUNK_SIZE,
    HISTORICAL_OUTPUT_DIR,
    LSEG_API_DELAY,
    LSEG_BATCH_SIZE,
    LSEG_MODULE_PATH,
    TAXONOMY_CACHE_MAX_AGE_DAYS,
    get_fss_api_key,
    get_lseg_credentials,
    load_env,
)
from filters import exclude_etfs, filter_active_listed_usa
from quarters import ALL_QUARTERS, Quarter, parse_quarter_arg

logger = logging.getLogger(__name__)

sys.path.insert(0, LSEG_MODULE_PATH)
from lseg_client import LSEGClient  # noqa: E402
from lseg_financials import (  # noqa: E402
    detect_display_names,
    fetch_sp_equivalent,
    FUNDAMENTAL_FIELDS,
    SNAPSHOT_FIELDS,
    _NO_PERIOD_SUFFIX,
)

SESSION_CHUNK_SIZE = 500
_US_SUFFIXES = (".O", ".N", ".A", ".K", ".OQ", ".PK", ".NB")


# ---------------------------------------------------------------------------
# Step 1: Company Universe
# ---------------------------------------------------------------------------


def load_universe(batch_size: int | None = None) -> tuple[pd.DataFrame, list[str]]:
    """
    Load and filter the company universe. Returns (taxonomy_df, verified_rics).

    Uses the existing taxonomy cache and match cache.
    """
    import json
    import time

    taxonomy_cache = CACHE_DIR / "fss_companies.json"
    if not taxonomy_cache.exists():
        raise FileNotFoundError(
            "Taxonomy cache missing. Run `python main.py` first to populate it."
        )

    age_days = (time.time() - taxonomy_cache.stat().st_mtime) / 86400
    if age_days > TAXONOMY_CACHE_MAX_AGE_DAYS:
        logger.warning(f"Taxonomy cache is {age_days:.0f} days old — consider refreshing")

    with open(taxonomy_cache, "r", encoding="utf-8") as f:
        all_companies = json.load(f)

    filtered = filter_active_listed_usa(all_companies)
    filtered = exclude_etfs(filtered)
    logger.info(f"Universe: {len(filtered)} Active/Listed/USA non-ETF companies")

    if batch_size and batch_size < len(filtered):
        filtered = filtered[:batch_size]
        logger.info(f"Limited to batch size: {batch_size}")

    taxonomy_df = pd.DataFrame(filtered)

    # Load match cache for verified RICs
    match_cache_file = CACHE_DIR / "match_cache.json"
    if not match_cache_file.exists():
        raise FileNotFoundError(
            "Match cache missing. Run `python main.py` first to populate it."
        )

    with open(match_cache_file, "r", encoding="utf-8") as f:
        match_cache = json.load(f)

    # Build RIC list for the companies in our universe
    codes_in_universe = set(
        c.get("_CompanyCode", "") for c in filtered
    )
    tickers_in_universe = set(
        c.get("ExchangeTicker", "") for c in filtered
    )

    verified_rics = []
    for key, entry in match_cache.items():
        if not entry.get("verified"):
            continue
        ric = entry.get("lseg_ric", "")
        if not ric:
            continue
        # Filter to US RICs only
        if not any(ric.endswith(s) for s in _US_SUFFIXES):
            continue
        if "^" in ric:
            continue
        # Check that this entry belongs to our universe
        fss_id = entry.get("fss_id", "")
        code_part = key.split("_")[0] if "_" in key else ""
        if fss_id in codes_in_universe or code_part in codes_in_universe:
            verified_rics.append(ric)

    verified_rics = list(set(verified_rics))  # deduplicate
    logger.info(f"Verified US RICs: {len(verified_rics)}")

    return taxonomy_df, verified_rics


# ---------------------------------------------------------------------------
# Step 2a: FSS Historical Extraction
# ---------------------------------------------------------------------------


async def _extract_fss_quarter(
    codes: list[str], quarter: Quarter
) -> pd.DataFrame:
    """Extract FSS scores for all companies in a single quarter."""
    from factiva_sentiment import SentimentClient

    api_key = get_fss_api_key()
    start = quarter.fss_start
    end = quarter.fss_end

    logger.info(f"  FSS: extracting {len(codes)} companies for {start} to {end}")

    all_scores = []
    async with SentimentClient(api_key=api_key) as client:
        num_batches = (len(codes) - 1) // FSS_CHUNK_SIZE + 1
        for i in range(0, len(codes), FSS_CHUNK_SIZE):
            chunk = codes[i:i + FSS_CHUNK_SIZE]
            batch_num = i // FSS_CHUNK_SIZE + 1
            logger.info(f"    FSS batch {batch_num}/{num_batches} ({len(chunk)} companies)")
            try:
                records = await client.extract(
                    chunk, start, end, articles=False, format="json"
                )
                all_scores.extend(records)
            except Exception as e:
                logger.warning(f"    FSS batch {batch_num} failed: {e}")

    if not all_scores:
        return pd.DataFrame()

    scores_df = pd.DataFrame(all_scores)
    scores_df["score"] = pd.to_numeric(scores_df["score"], errors="coerce")
    scores_df["weekly_percentage_change"] = pd.to_numeric(
        scores_df["weekly_percentage_change"], errors="coerce"
    )
    scores_df["total_article_count"] = pd.to_numeric(
        scores_df["total_article_count"], errors="coerce"
    )
    scores_df["negative_article_count"] = pd.to_numeric(
        scores_df["negative_article_count"], errors="coerce"
    )
    scores_df["positive_article_count"] = pd.to_numeric(
        scores_df["positive_article_count"], errors="coerce"
    )

    # Aggregate per company
    agg = (
        scores_df.groupby("_company_code")
        .agg(
            FSS_Score_Avg=("score", "mean"),
            FSS_Score_Max=("score", "max"),
            FSS_Weekly_Change_Avg=("weekly_percentage_change", "mean"),
            FSS_Total_Articles=("total_article_count", "last"),
            FSS_Negative_Articles=("negative_article_count", "last"),
            FSS_Positive_Articles=("positive_article_count", "last"),
        )
        .reset_index()
    )

    logger.info(f"  FSS: {len(agg)} companies with scores")
    return agg


# ---------------------------------------------------------------------------
# Step 2b: LSEG Historical Extraction
# ---------------------------------------------------------------------------


def _fetch_lseg_quarter(
    rics: list[str], quarter: Quarter, detected: dict, creds: dict
) -> pd.DataFrame:
    """Fetch LSEG financial data for a single named quarter."""
    period = quarter.lseg_period
    logger.info(f"  LSEG: fetching {len(rics)} RICs for period {period}")

    all_chunks = []
    num_chunks = (len(rics) - 1) // SESSION_CHUNK_SIZE + 1

    for i in range(0, len(rics), SESSION_CHUNK_SIZE):
        chunk = rics[i:i + SESSION_CHUNK_SIZE]
        chunk_num = i // SESSION_CHUNK_SIZE + 1
        logger.info(f"    Session {chunk_num}/{num_chunks}: {len(chunk)} RICs")

        with LSEGClient(
            app_key=creds["app_key"],
            username=creds["username"],
            password=creds["password"],
        ) as client:
            chunk_df = fetch_sp_equivalent(
                chunk, client, period=period,
                batch_size=LSEG_BATCH_SIZE, api_delay=LSEG_API_DELAY,
                _detected=detected,
            )

        if not chunk_df.empty and len(chunk_df.columns) > 1:
            all_chunks.append(chunk_df)

    if not all_chunks:
        return pd.DataFrame()

    merged = pd.concat(all_chunks, ignore_index=True)
    logger.info(f"  LSEG: {len(merged)} rows, {len(merged.columns)} columns")
    return merged


# ---------------------------------------------------------------------------
# Step 2c: Merge Quarter
# ---------------------------------------------------------------------------


def _merge_quarter(
    taxonomy_df: pd.DataFrame,
    fss_agg: pd.DataFrame,
    lseg_df: pd.DataFrame,
    match_cache: dict,
) -> pd.DataFrame:
    """Merge FSS aggregates + LSEG financials for one quarter."""
    # Start with taxonomy
    _DROP_COLS = {
        "Region", "RegionDescriptor", "ListStatus", "Status",
        "RegistrationID", "URL", "Industry",
        "Address1", "Address2", "Address3", "City", "State",
        "Country", "PostalCode",
    }
    df = taxonomy_df.drop(columns=[c for c in _DROP_COLS if c in taxonomy_df.columns]).copy()

    # Add RIC from match cache
    def _get_ric(row):
        code = str(row.get("_CompanyCode", ""))
        ticker = str(row.get("ExchangeTicker", ""))
        key = f"{code}_{ticker}"
        entry = match_cache.get(key, {})
        if entry.get("verified"):
            ric = entry.get("lseg_ric", "")
            if ric and any(ric.endswith(s) for s in _US_SUFFIXES) and "^" not in ric:
                return ric
        return None

    df["LSEG_RIC"] = df.apply(_get_ric, axis=1)

    # Join FSS aggregates
    if not fss_agg.empty:
        df = df.merge(fss_agg, left_on="_CompanyCode", right_on="_company_code", how="left")
        df.drop(columns=["_company_code"], errors="ignore", inplace=True)

    # Join LSEG financials
    if not lseg_df.empty and "Instrument" in lseg_df.columns:
        # Drop address/reference columns from LSEG
        _LSEG_DROP = {"Address1", "Address2", "Address3", "City", "State", "Country", "PostalCode", "URL"}
        lseg_df = lseg_df.drop(columns=[c for c in _LSEG_DROP if c in lseg_df.columns])
        df = df.merge(lseg_df, left_on="LSEG_RIC", right_on="Instrument", how="left")
        df.drop(columns=["Instrument"], errors="ignore", inplace=True)

    # Rename for consistency
    col_rename = {
        "CompanyName": "Company",
        "_CompanyCode": "CompanyCode",
        "ExchangeTicker": "Ticker",
        "IndustryDescriptor": "Industry",
    }
    df.rename(columns={k: v for k, v in col_rename.items() if k in df.columns}, inplace=True)

    # Order columns
    _ID_COLS = ["Company", "CompanyCode", "Ticker", "LSEG_RIC", "Industry"]
    _FSS_COLS = [
        "FSS_Score_Avg", "FSS_Score_Max", "FSS_Weekly_Change_Avg",
        "FSS_Total_Articles", "FSS_Negative_Articles", "FSS_Positive_Articles",
    ]
    ordered = []
    for col in _ID_COLS + _FSS_COLS:
        if col in df.columns:
            ordered.append(col)
    remaining = sorted(c for c in df.columns if c not in ordered)
    ordered.extend(remaining)

    return df[ordered]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def parse_args():
    parser = argparse.ArgumentParser(
        description="Historical quarterly data pipeline: FSS + LSEG"
    )
    parser.add_argument(
        "--quarters", type=str, default=None,
        help="Comma-separated quarter labels (e.g. Q1_2026,Q4_2025)"
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Re-run even if output already exists"
    )
    parser.add_argument(
        "--skip-fss", action="store_true",
        help="Skip FSS extraction"
    )
    parser.add_argument(
        "--skip-lseg", action="store_true",
        help="Skip LSEG financial pull"
    )
    parser.add_argument(
        "--batch-size", type=int, default=None,
        help="Limit number of companies (for testing)"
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

    # Determine which quarters to process
    if args.quarters:
        quarters = parse_quarter_arg(args.quarters)
    else:
        quarters = ALL_QUARTERS

    # Load universe
    logger.info("=" * 60)
    logger.info("Loading company universe...")
    logger.info("=" * 60)
    taxonomy_df, verified_rics = load_universe(batch_size=args.batch_size)

    codes = taxonomy_df["_CompanyCode"].tolist()

    # Load match cache for merge step
    import json
    match_cache_file = CACHE_DIR / "match_cache.json"
    with open(match_cache_file, "r", encoding="utf-8") as f:
        match_cache = json.load(f)

    # Detect LSEG display names once (if doing LSEG pulls)
    detected = None
    if not args.skip_lseg and verified_rics:
        logger.info("Detecting LSEG display names...")
        creds = get_lseg_credentials()
        with LSEGClient(
            app_key=creds["app_key"],
            username=creds["username"],
            password=creds["password"],
        ) as client:
            detected = detect_display_names(client, probe_ric="AAPL.O")
        logger.info(f"Detected {len(detected)} field mappings")

    # Process each quarter
    HISTORICAL_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    completed = 0
    skipped = 0

    for quarter in quarters:
        output_file = HISTORICAL_OUTPUT_DIR / f"{quarter.label}.csv"

        if output_file.exists() and not args.force:
            logger.info(f"[SKIP] {quarter.label} — already exists")
            skipped += 1
            continue

        logger.info("=" * 60)
        logger.info(f"Processing {quarter.label} ({quarter.fss_start} to {quarter.fss_end})")
        logger.info("=" * 60)

        # FSS extraction
        if args.skip_fss:
            fss_agg = pd.DataFrame()
        else:
            fss_agg = asyncio.run(_extract_fss_quarter(codes, quarter))

        # LSEG extraction
        if args.skip_lseg or not verified_rics or detected is None:
            lseg_df = pd.DataFrame()
        else:
            creds = get_lseg_credentials()
            lseg_df = _fetch_lseg_quarter(verified_rics, quarter, detected, creds)

        # Merge and write
        output_df = _merge_quarter(taxonomy_df, fss_agg, lseg_df, match_cache)
        output_df.to_csv(output_file, index=False)

        fss_count = output_df["FSS_Score_Avg"].notna().sum() if "FSS_Score_Avg" in output_df.columns else 0
        lseg_count = output_df["LSEG_RIC"].notna().sum() if "LSEG_RIC" in output_df.columns else 0
        logger.info(
            f"[DONE] {quarter.label}: {len(output_df)} rows, "
            f"{fss_count} with FSS, {lseg_count} with LSEG → {output_file.name}"
        )
        completed += 1

    logger.info("=" * 60)
    logger.info(f"Historical pipeline complete: {completed} processed, {skipped} skipped")
    logger.info("=" * 60)


if __name__ == "__main__":
    main()
