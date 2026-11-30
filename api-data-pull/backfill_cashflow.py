#!/usr/bin/env python3
"""
backfill_cashflow.py — Pull TR.F.NetCashFlowOp for all quarters and merge into existing CSVs.

One-off script to add IQ_NET_CASHFLOW_OP_Q column to the historical dataset.

Usage:
    python backfill_cashflow.py                     # All 26 quarters
    python backfill_cashflow.py --quarters Q1_2026  # Specific quarter(s)
    python backfill_cashflow.py --verbose           # Debug logging
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))

from config import (
    CACHE_DIR,
    HISTORICAL_OUTPUT_DIR,
    LSEG_API_DELAY,
    LSEG_BATCH_SIZE,
    LSEG_MODULE_PATH,
    get_lseg_credentials,
    load_env,
)
from quarters import ALL_QUARTERS, parse_quarter_arg

sys.path.insert(0, LSEG_MODULE_PATH)
from lseg_client import LSEGClient  # noqa: E402

logger = logging.getLogger(__name__)

SESSION_CHUNK_SIZE = 500
_US_SUFFIXES = (".O", ".N", ".A", ".K", ".OQ", ".PK", ".NB")
FIELD = "TR.F.NetCashFlowOp"
COLUMN_NAME = "IQ_NET_CASHFLOW_OP_Q"


def _load_verified_rics() -> list[str]:
    match_file = CACHE_DIR / "match_cache.json"
    with open(match_file, "r", encoding="utf-8") as f:
        match_cache = json.load(f)

    rics = []
    for key, entry in match_cache.items():
        if not entry.get("verified"):
            continue
        ric = entry.get("lseg_ric", "")
        if not ric or not any(ric.endswith(s) for s in _US_SUFFIXES) or "^" in ric:
            continue
        rics.append(ric)

    return list(set(rics))


def _fetch_cashflow_for_quarter(
    rics: list[str], period: str, creds: dict
) -> pd.DataFrame:
    """Fetch TR.F.NetCashFlowOp for all RICs in a single quarter."""
    all_rows = []

    with LSEGClient(
        app_key=creds["app_key"],
        username=creds["username"],
        password=creds["password"],
    ) as client:
        params = {"SDate": period, "EDate": period, "FRQ": "FQ", "Scale": "6"}
        num_batches = (len(rics) - 1) // LSEG_BATCH_SIZE + 1

        for i in range(0, len(rics), LSEG_BATCH_SIZE):
            batch = rics[i:i + LSEG_BATCH_SIZE]
            batch_num = i // LSEG_BATCH_SIZE + 1

            if batch_num % 20 == 0 or batch_num == 1:
                logger.info(f"    Batch {batch_num}/{num_batches}")

            try:
                df = client.get_data(
                    universe=batch,
                    fields=[FIELD],
                    parameters=params,
                )
                if df is not None and not df.empty:
                    all_rows.append(df)
            except Exception as e:
                logger.warning(f"    Batch {batch_num} failed: {e}")

            time.sleep(LSEG_API_DELAY)

    if not all_rows:
        return pd.DataFrame()

    result = pd.concat(all_rows, ignore_index=True)

    # Rename the cash flow column
    # The LSEG API returns a display name; find it
    non_instrument_cols = [c for c in result.columns if c != "Instrument"]
    if non_instrument_cols:
        result = result.rename(columns={non_instrument_cols[0]: COLUMN_NAME})

    # Keep only Instrument + the new column
    cols_to_keep = ["Instrument", COLUMN_NAME] if COLUMN_NAME in result.columns else ["Instrument"]
    result = result[[c for c in cols_to_keep if c in result.columns]]

    return result


def main():
    parser = argparse.ArgumentParser(description="Backfill IQ_NET_CASHFLOW_OP_Q")
    parser.add_argument("--quarters", type=str, default=None)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    load_env()

    quarters = parse_quarter_arg(args.quarters) if args.quarters else ALL_QUARTERS
    creds = get_lseg_credentials()
    rics = _load_verified_rics()
    logger.info(f"Backfilling {COLUMN_NAME} for {len(rics)} RICs across {len(quarters)} quarters")

    for quarter in quarters:
        csv_path = HISTORICAL_OUTPUT_DIR / f"{quarter.label}.csv"
        if not csv_path.exists():
            logger.warning(f"[SKIP] {quarter.label} — CSV not found at {csv_path}")
            continue

        # Check if column already exists
        existing = pd.read_csv(csv_path, nrows=0)
        if COLUMN_NAME in existing.columns:
            logger.info(f"[SKIP] {quarter.label} — {COLUMN_NAME} already present")
            continue

        logger.info(f"[PULL] {quarter.label} ({quarter.lseg_period})")
        cashflow_df = _fetch_cashflow_for_quarter(rics, quarter.lseg_period, creds)

        if cashflow_df.empty or COLUMN_NAME not in cashflow_df.columns:
            logger.warning(f"  No data returned for {quarter.label}")
            continue

        # Merge into existing CSV
        df = pd.read_csv(csv_path)
        df = df.merge(
            cashflow_df,
            left_on="LSEG_RIC",
            right_on="Instrument",
            how="left",
        )
        df.drop(columns=["Instrument"], errors="ignore", inplace=True)

        df.to_csv(csv_path, index=False)
        non_null = df[COLUMN_NAME].notna().sum()
        logger.info(f"  Wrote {COLUMN_NAME}: {non_null}/{len(df)} non-null values")

    logger.info("Backfill complete.")


if __name__ == "__main__":
    main()
