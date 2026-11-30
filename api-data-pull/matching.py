"""Step 2: Match FSS companies to LSEG RICs, with JSON caching."""

import json
import logging
import sys
from pathlib import Path

import pandas as pd

from config import CACHE_DIR, LSEG_MODULE_PATH, get_lseg_credentials

logger = logging.getLogger(__name__)

MATCH_CACHE_FILE = CACHE_DIR / "match_cache.json"

sys.path.insert(0, LSEG_MODULE_PATH)
from lseg_client import LSEGClient  # noqa: E402
from lseg_financials import match_companies  # noqa: E402


def _load_cache() -> dict:
    if MATCH_CACHE_FILE.exists():
        with open(MATCH_CACHE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_cache(cache: dict):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(MATCH_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)


def _cache_key(company: dict) -> str:
    code = company.get("CompanyCode-fss") or company.get("_CompanyCode") or ""
    ticker = company.get("Ticker") or company.get("ExchangeTicker") or ""
    return f"{code}_{ticker}"


def run_matching(
    fss_df: pd.DataFrame,
    refresh_cache: bool = False,
) -> pd.DataFrame:
    """
    Match FSS companies to LSEG RICs.

    Parameters
    ----------
    fss_df : DataFrame
        Must have columns: _CompanyCode (or CompanyCode-fss), CompanyName,
        ExchangeTicker (or Ticker).
    refresh_cache : bool
        If True, ignore existing cache and re-match everything.

    Returns
    -------
    DataFrame with columns: fss_id, ticker, lseg_ric, lseg_name,
    match_method, confidence, verified.
    """
    # Build company dicts in the format match_companies expects
    def _str(val):
        """Convert to string, treating NaN/None as empty."""
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return ""
        return str(val).strip()

    companies = []
    for _, row in fss_df.iterrows():
        companies.append({
            "CompanyName-fss": _str(row.get("CompanyName")) or _str(row.get("company_name")),
            "Ticker": _str(row.get("ExchangeTicker")) or _str(row.get("Ticker")),
            "CompanyCode-fss": _str(row.get("_CompanyCode")) or _str(row.get("_company_code")),
        })

    # Split into cached vs uncached
    cache = {} if refresh_cache else _load_cache()
    uncached = []
    cached_rows = []

    for comp in companies:
        key = _cache_key(comp)
        if key in cache:
            cached_rows.append(cache[key])
        else:
            uncached.append(comp)

    logger.info(
        f"Matching: {len(cached_rows)} cached, {len(uncached)} to resolve"
    )

    # Resolve uncached via LSEG API
    new_rows = []
    if uncached:
        creds = get_lseg_credentials()
        with LSEGClient(
            app_key=creds["app_key"],
            username=creds["username"],
            password=creds["password"],
        ) as client:
            result_df = match_companies(uncached, client)
            new_rows = result_df.to_dict("records")

        # Update cache
        for comp, row in zip(uncached, new_rows):
            key = _cache_key(comp)
            cache[key] = row
        _save_cache(cache)
        logger.info(f"Resolved {len(new_rows)} companies, cache updated")

    all_rows = cached_rows + new_rows
    df = pd.DataFrame(all_rows)

    verified_count = df["verified"].sum() if "verified" in df.columns else 0
    logger.info(
        f"Match results: {len(df)} total, {verified_count} verified"
    )
    return df
