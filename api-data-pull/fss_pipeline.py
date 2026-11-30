"""Step 1: Fetch FSS company taxonomy and sentiment scores."""

import asyncio
import json
import logging
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from config import (
    CACHE_DIR,
    FSS_CHUNK_SIZE,
    TAXONOMY_CACHE_MAX_AGE_DAYS,
    get_fss_api_key,
)
from filters import exclude_etfs, filter_active_listed_usa

logger = logging.getLogger(__name__)

TAXONOMY_CACHE_FILE = CACHE_DIR / "fss_companies.json"


def _taxonomy_cache_valid() -> bool:
    if not TAXONOMY_CACHE_FILE.exists():
        return False
    age_days = (time.time() - TAXONOMY_CACHE_FILE.stat().st_mtime) / 86400
    return age_days < TAXONOMY_CACHE_MAX_AGE_DAYS


def _load_taxonomy_cache() -> list[dict]:
    with open(TAXONOMY_CACHE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_taxonomy_cache(companies: list[dict]):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(TAXONOMY_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(companies, f)


async def _fetch_taxonomy_and_scores(
    batch_size: int,
    lookback_days: int,
    refresh_cache: bool,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Async inner: fetch taxonomy + extract scores. Returns (taxonomy_df, scores_df)."""
    from factiva_sentiment import SentimentClient

    api_key = get_fss_api_key()

    async with SentimentClient(api_key=api_key) as client:
        # --- Taxonomy ---
        if not refresh_cache and _taxonomy_cache_valid():
            logger.info("Loading FSS taxonomy from cache")
            all_companies = _load_taxonomy_cache()
        else:
            logger.info("Fetching FSS company taxonomy from API...")
            all_companies = await client.get_companies()
            _save_taxonomy_cache(all_companies)
            logger.info(f"Cached {len(all_companies)} companies")

        # --- Filter ---
        filtered = filter_active_listed_usa(all_companies)
        logger.info(f"Active/Listed/USA: {len(filtered)} companies")

        filtered = exclude_etfs(filtered)
        logger.info(f"After ETF exclusion: {len(filtered)} companies")

        # --- Apply batch size limit ---
        if batch_size and batch_size < len(filtered):
            filtered = filtered[:batch_size]
            logger.info(f"Limited to batch size: {batch_size}")

        # --- Extract sentiment scores ---
        end_date = date.today().isoformat()
        start_date = (date.today() - timedelta(days=lookback_days)).isoformat()
        logger.info(f"Extracting FSS scores from {start_date} to {end_date}")

        codes = [c["_CompanyCode"] for c in filtered]
        all_scores = []

        for i in range(0, len(codes), FSS_CHUNK_SIZE):
            chunk = codes[i:i + FSS_CHUNK_SIZE]
            logger.info(
                f"  FSS batch {i // FSS_CHUNK_SIZE + 1}"
                f"/{(len(codes) - 1) // FSS_CHUNK_SIZE + 1}"
                f" ({len(chunk)} companies)"
            )
            try:
                records = await client.extract(
                    chunk, start_date, end_date, articles=False, format="json"
                )
                all_scores.extend(records)
            except Exception as e:
                logger.warning(f"  FSS batch failed: {e}")

    taxonomy_df = pd.DataFrame(filtered)
    scores_df = pd.DataFrame(all_scores) if all_scores else pd.DataFrame()
    return taxonomy_df, scores_df


def run_fss_pipeline(
    batch_size: int,
    lookback_days: int,
    refresh_cache: bool = False,
) -> pd.DataFrame:
    """Run the FSS pipeline. Returns a DataFrame with one row per company (latest score)."""
    taxonomy_df, scores_df = asyncio.run(
        _fetch_taxonomy_and_scores(batch_size, lookback_days, refresh_cache)
    )

    if scores_df.empty:
        logger.warning("No FSS scores retrieved — returning taxonomy only")
        return taxonomy_df

    # Keep latest score per company
    scores_df["score_date"] = pd.to_datetime(scores_df["score_date"])
    latest_scores = (
        scores_df
        .sort_values("score_date", ascending=False)
        .drop_duplicates(subset=["_company_code"], keep="first")
    )
    latest_scores["score_date"] = latest_scores["score_date"].dt.strftime("%Y-%m-%d")

    # Drop columns from scores that duplicate taxonomy columns
    latest_scores = latest_scores.drop(columns=["company_name"], errors="ignore")

    # Merge taxonomy with scores
    merged = taxonomy_df.merge(
        latest_scores,
        left_on="_CompanyCode",
        right_on="_company_code",
        how="left",
    )
    merged.drop(columns=["_company_code"], errors="ignore", inplace=True)

    logger.info(
        f"FSS pipeline complete: {len(merged)} companies, "
        f"{latest_scores.shape[0]} with scores"
    )
    return merged
