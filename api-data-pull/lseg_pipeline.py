"""Step 3: Pull LSEG financial data for current and prior quarters."""

import logging
import sys

import pandas as pd

from config import LSEG_BATCH_SIZE, LSEG_API_DELAY, LSEG_MODULE_PATH, get_lseg_credentials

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

# Columns that should NOT get _Current/_Prior suffix (they're already complete names)
_SNAPSHOT_COLS = {f[2] for f in SNAPSHOT_FIELDS}
_RATIO_COLS = _NO_PERIOD_SUFFIX

# Max RICs per session to avoid timeout (LSEG sessions die after ~5 min)
SESSION_CHUNK_SIZE = 500


def _rename_for_period(df: pd.DataFrame, period_label: str) -> pd.DataFrame:
    """
    Rename columns to add _Current or _Prior suffix where appropriate.

    - Snapshot columns (SP_MARKETCAP_Current, etc.) keep their names (Current only)
    - Ratio columns (IQ_CURRENT_RATIO, IQ_QUICK_RATIO) keep bare name for Current,
      get _Prior suffix for prior period
    - All other columns get _{period_label} suffix
    """
    rename = {}
    for col in df.columns:
        if col == "Instrument":
            continue
        if col in _SNAPSHOT_COLS:
            continue
        if col in _RATIO_COLS:
            if period_label == "Prior":
                rename[col] = f"{col}_Prior"
        else:
            rename[col] = f"{col}_{period_label}"
    return df.rename(columns=rename)


def _fetch_chunk(rics: list[str], creds: dict, detected: dict) -> pd.DataFrame:
    """Fetch current + prior quarter for a chunk of RICs in a single session."""
    with LSEGClient(
        app_key=creds["app_key"],
        username=creds["username"],
        password=creds["password"],
    ) as client:
        current_df = fetch_sp_equivalent(
            rics, client, period="0FQ",
            batch_size=LSEG_BATCH_SIZE, api_delay=LSEG_API_DELAY,
            _detected=detected,
        )

        prior_df = fetch_sp_equivalent(
            rics, client, period="-1FQ",
            batch_size=LSEG_BATCH_SIZE, api_delay=LSEG_API_DELAY,
            _detected=detected,
        )

    # Rename columns for period labels
    current_df = _rename_for_period(current_df, "Current")
    snapshot_cols_in_prior = [c for c in prior_df.columns if c in _SNAPSHOT_COLS]
    prior_df = prior_df.drop(columns=snapshot_cols_in_prior, errors="ignore")
    prior_df = _rename_for_period(prior_df, "Prior")

    # Merge current + prior
    if "Instrument" in prior_df.columns and "Instrument" in current_df.columns:
        return current_df.merge(prior_df, on="Instrument", how="outer")
    return current_df


def run_lseg_pipeline(rics: list[str]) -> pd.DataFrame:
    """
    Fetch LSEG financial data for current and prior quarters.

    Opens a fresh LSEG session for each chunk of RICs to avoid session timeouts.
    Returns a DataFrame with one row per RIC, columns suffixed with
    _Current/_Prior for period-specific data.
    """
    if not rics:
        logger.warning("No RICs to fetch — returning empty DataFrame")
        return pd.DataFrame()

    logger.info(f"Fetching LSEG data for {len(rics)} RICs...")

    creds = get_lseg_credentials()

    # Detect display names in a short-lived session
    with LSEGClient(
        app_key=creds["app_key"],
        username=creds["username"],
        password=creds["password"],
    ) as client:
        detected = detect_display_names(client, probe_ric="AAPL.O")

    # Process in chunks, each with its own session
    all_chunks = []
    num_chunks = (len(rics) - 1) // SESSION_CHUNK_SIZE + 1

    for i in range(0, len(rics), SESSION_CHUNK_SIZE):
        chunk = rics[i:i + SESSION_CHUNK_SIZE]
        chunk_num = i // SESSION_CHUNK_SIZE + 1
        logger.info(
            f"  Session {chunk_num}/{num_chunks}: "
            f"{len(chunk)} RICs (current + prior quarter)..."
        )
        chunk_df = _fetch_chunk(chunk, creds, detected)
        if not chunk_df.empty and len(chunk_df.columns) > 1:
            all_chunks.append(chunk_df)

    if not all_chunks:
        logger.warning("No LSEG data retrieved")
        return pd.DataFrame()

    merged = pd.concat(all_chunks, ignore_index=True)
    logger.info(f"LSEG pipeline complete: {len(merged)} rows, {len(merged.columns)} columns")
    return merged
