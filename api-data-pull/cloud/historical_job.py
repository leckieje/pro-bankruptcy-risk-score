"""
DEPRECATED (2026-12-07): superseded by build_quarterly_panel.py, which builds
calendar-quarter-aligned files with TTM flows, quarter-end market cap and
delisted companies. This job still uses fiscal-year period strings and the
current market-cap snapshot; do not use it to rebuild model inputs.

Cloud Run Job entry point for historical quarterly data pipeline.

Environment variables:
    FACTIVA_SENTIMENT_API_KEY, LSEG_APP_KEY, LSEG_USERNAME, LSEG_PASSWORD
    GCS_BUCKET (default: dj-newsroom-stag-shared)
    GCS_PREFIX (default: jon_leckie/bankruptcy_historical)
    QUARTERS   (optional: comma-separated, e.g. "Q4_2025,Q3_2025")
    FORCE      (optional: "true" to re-run completed quarters)
    BATCH_SIZE (optional: limit companies for testing)
    SKIP_FSS   (optional: "true")
    SKIP_LSEG  (optional: "true")
"""

import asyncio
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

import pandas as pd
from google.cloud import storage

from config import CACHE_DIR, FSS_CHUNK_SIZE, LSEG_BATCH_SIZE, LSEG_API_DELAY
from filters import exclude_etfs, filter_active_listed_usa
from quarters import ALL_QUARTERS, Quarter, parse_quarter_arg

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

GCS_BUCKET = os.environ.get("GCS_BUCKET", "dj-newsroom-stag-shared")
GCS_PREFIX = os.environ.get("GCS_PREFIX", "jon_leckie/bankruptcy_historical")

SESSION_CHUNK_SIZE = 500
_US_SUFFIXES = (".O", ".N", ".A", ".K", ".OQ", ".PK", ".NB")


def _get_fss_api_key() -> str:
    key = os.environ.get("FACTIVA_SENTIMENT_API_KEY")
    if not key:
        raise EnvironmentError("FACTIVA_SENTIMENT_API_KEY not set")
    return key


def _get_lseg_credentials() -> dict:
    app_key = os.environ.get("LSEG_APP_KEY")
    username = os.environ.get("LSEG_USERNAME")
    password = os.environ.get("LSEG_PASSWORD")
    if not all([app_key, username, password]):
        raise EnvironmentError("LSEG credentials not set")
    return {"app_key": app_key, "username": username, "password": password}


def _gcs_file_exists(bucket_name: str, blob_path: str) -> bool:
    client = storage.Client()
    bucket = client.bucket(bucket_name)
    return bucket.blob(blob_path).exists()


def _upload_to_gcs(local_path: str, bucket_name: str, blob_path: str):
    client = storage.Client()
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(blob_path)
    blob.upload_from_filename(local_path)
    logger.info(f"Uploaded to gs://{bucket_name}/{blob_path}")


def _load_universe(batch_size: int | None = None) -> tuple[pd.DataFrame, list[str]]:
    taxonomy_file = CACHE_DIR / "fss_companies.json"
    match_file = CACHE_DIR / "match_cache.json"

    with open(taxonomy_file, "r", encoding="utf-8") as f:
        all_companies = json.load(f)

    filtered = filter_active_listed_usa(all_companies)
    filtered = exclude_etfs(filtered)
    logger.info(f"Universe: {len(filtered)} Active/Listed/USA non-ETF companies")

    if batch_size and batch_size < len(filtered):
        filtered = filtered[:batch_size]
        logger.info(f"Limited to batch size: {batch_size}")

    taxonomy_df = pd.DataFrame(filtered)

    with open(match_file, "r", encoding="utf-8") as f:
        match_cache = json.load(f)

    codes_in_universe = set(c.get("_CompanyCode", "") for c in filtered)

    verified_rics = []
    for key, entry in match_cache.items():
        if not entry.get("verified"):
            continue
        ric = entry.get("lseg_ric", "")
        if not ric or not any(ric.endswith(s) for s in _US_SUFFIXES) or "^" in ric:
            continue
        code_part = key.split("_")[0] if "_" in key else ""
        fss_id = entry.get("fss_id", "")
        if fss_id in codes_in_universe or code_part in codes_in_universe:
            verified_rics.append(ric)

    verified_rics = list(set(verified_rics))
    logger.info(f"Verified US RICs: {len(verified_rics)}")
    return taxonomy_df, verified_rics


async def _extract_fss_quarter(codes: list[str], quarter: Quarter) -> pd.DataFrame:
    from factiva_sentiment import SentimentClient

    api_key = _get_fss_api_key()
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
    for col in ["score", "weekly_percentage_change", "total_article_count",
                "negative_article_count", "positive_article_count"]:
        scores_df[col] = pd.to_numeric(scores_df[col], errors="coerce")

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


def _fetch_lseg_quarter(
    rics: list[str], quarter: Quarter, detected: dict, creds: dict
) -> pd.DataFrame:
    from lseg_client import LSEGClient
    from lseg_financials import fetch_sp_equivalent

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


def _merge_quarter(
    taxonomy_df: pd.DataFrame,
    fss_agg: pd.DataFrame,
    lseg_df: pd.DataFrame,
    match_cache: dict,
) -> pd.DataFrame:
    _DROP_COLS = {
        "Region", "RegionDescriptor", "ListStatus", "Status",
        "RegistrationID", "URL", "Industry",
        "Address1", "Address2", "Address3", "City", "State",
        "Country", "PostalCode",
    }
    df = taxonomy_df.drop(columns=[c for c in _DROP_COLS if c in taxonomy_df.columns]).copy()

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

    if not fss_agg.empty:
        df = df.merge(fss_agg, left_on="_CompanyCode", right_on="_company_code", how="left")
        df.drop(columns=["_company_code"], errors="ignore", inplace=True)

    if not lseg_df.empty and "Instrument" in lseg_df.columns:
        _LSEG_DROP = {"Address1", "Address2", "Address3", "City", "State", "Country", "PostalCode", "URL"}
        lseg_df = lseg_df.drop(columns=[c for c in _LSEG_DROP if c in lseg_df.columns])
        df = df.merge(lseg_df, left_on="LSEG_RIC", right_on="Instrument", how="left")
        df.drop(columns=["Instrument"], errors="ignore", inplace=True)

    col_rename = {
        "CompanyName": "Company",
        "_CompanyCode": "CompanyCode",
        "ExchangeTicker": "Ticker",
        "IndustryDescriptor": "Industry",
    }
    df.rename(columns={k: v for k, v in col_rename.items() if k in df.columns}, inplace=True)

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


def main():
    # Read config from env vars
    quarters_arg = os.environ.get("QUARTERS")
    force = os.environ.get("FORCE", "").lower() == "true"
    skip_fss = os.environ.get("SKIP_FSS", "").lower() == "true"
    skip_lseg = os.environ.get("SKIP_LSEG", "").lower() == "true"
    batch_size_str = os.environ.get("BATCH_SIZE")
    batch_size = int(batch_size_str) if batch_size_str else None

    if quarters_arg:
        quarters = parse_quarter_arg(quarters_arg)
    else:
        quarters = ALL_QUARTERS

    logger.info("=" * 60)
    logger.info(f"Historical Pipeline: {len(quarters)} quarters")
    logger.info("=" * 60)

    # Load universe
    taxonomy_df, verified_rics = _load_universe(batch_size=batch_size)
    codes = taxonomy_df["_CompanyCode"].tolist()

    # Load match cache
    match_file = CACHE_DIR / "match_cache.json"
    with open(match_file, "r", encoding="utf-8") as f:
        match_cache = json.load(f)

    # Detect LSEG display names
    detected = None
    creds = None
    if not skip_lseg and verified_rics:
        from lseg_client import LSEGClient
        from lseg_financials import detect_display_names

        creds = _get_lseg_credentials()
        logger.info("Detecting LSEG display names...")
        with LSEGClient(
            app_key=creds["app_key"],
            username=creds["username"],
            password=creds["password"],
        ) as client:
            detected = detect_display_names(client, probe_ric="AAPL.O")
        logger.info(f"Detected {len(detected)} field mappings")

    # Process quarters
    completed = 0
    skipped = 0
    failed = 0

    for quarter in quarters:
        blob_path = f"{GCS_PREFIX}/{quarter.label}.csv"

        if not force and _gcs_file_exists(GCS_BUCKET, blob_path):
            logger.info(f"[SKIP] {quarter.label} — already in GCS")
            skipped += 1
            continue

        logger.info("=" * 60)
        logger.info(f"Processing {quarter.label} ({quarter.fss_start} to {quarter.fss_end})")
        logger.info("=" * 60)

        try:
            # FSS
            if skip_fss:
                fss_agg = pd.DataFrame()
            else:
                fss_agg = asyncio.run(_extract_fss_quarter(codes, quarter))

            # LSEG
            if skip_lseg or not verified_rics or detected is None:
                lseg_df = pd.DataFrame()
            else:
                lseg_df = _fetch_lseg_quarter(verified_rics, quarter, detected, creds)

            # Merge and upload
            output_df = _merge_quarter(taxonomy_df, fss_agg, lseg_df, match_cache)

            with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
                output_df.to_csv(tmp.name, index=False)
                _upload_to_gcs(tmp.name, GCS_BUCKET, blob_path)
                Path(tmp.name).unlink()

            fss_count = output_df["FSS_Score_Avg"].notna().sum() if "FSS_Score_Avg" in output_df.columns else 0
            lseg_count = output_df["LSEG_RIC"].notna().sum() if "LSEG_RIC" in output_df.columns else 0
            logger.info(
                f"[DONE] {quarter.label}: {len(output_df)} rows, "
                f"{fss_count} FSS, {lseg_count} LSEG"
            )
            completed += 1

        except Exception as e:
            logger.error(f"[FAIL] {quarter.label}: {e}")
            failed += 1

    logger.info("=" * 60)
    logger.info(f"Pipeline finished: {completed} completed, {skipped} skipped, {failed} failed")
    logger.info("=" * 60)

    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
