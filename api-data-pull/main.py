#!/usr/bin/env python3
"""
main.py — CLI entrypoint for the bankruptcy risk data pipeline.

Orchestrates: FSS taxonomy/scores → LSEG matching → LSEG financials → merged output.

Usage:
    python main.py                      # Default: 500 companies
    python main.py --batch-size 50      # Small test run
    python main.py --full               # All Active/Listed/USA companies
    python main.py --skip-lseg          # FSS-only output
    python main.py --verbose            # Debug logging
"""

import argparse
import logging
import sys
from pathlib import Path

# Ensure this directory is on path for local imports
sys.path.insert(0, str(Path(__file__).parent))

from config import load_env, DEFAULT_BATCH_SIZE, DEFAULT_LOOKBACK_DAYS


def parse_args():
    parser = argparse.ArgumentParser(
        description="Bankruptcy risk data pipeline: FSS + LSEG"
    )
    parser.add_argument(
        "--batch-size", type=int, default=DEFAULT_BATCH_SIZE,
        help=f"Number of companies to process (default: {DEFAULT_BATCH_SIZE})"
    )
    parser.add_argument(
        "--full", action="store_true",
        help="Process all matching companies (overrides --batch-size)"
    )
    parser.add_argument(
        "--days", type=int, default=DEFAULT_LOOKBACK_DAYS,
        help=f"FSS lookback days for scoring (default: {DEFAULT_LOOKBACK_DAYS})"
    )
    parser.add_argument(
        "--skip-fss", action="store_true",
        help="Skip FSS scoring (use taxonomy only for matching)"
    )
    parser.add_argument(
        "--skip-match", action="store_true",
        help="Skip matching — use cached match results only"
    )
    parser.add_argument(
        "--skip-lseg", action="store_true",
        help="Skip LSEG financial pull — output FSS-only data"
    )
    parser.add_argument(
        "--refresh-cache", action="store_true",
        help="Force refresh of taxonomy and match caches"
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
    logger = logging.getLogger(__name__)

    load_env()

    batch_size = None if args.full else args.batch_size

    # --- Step 1: FSS ---
    logger.info("=" * 60)
    logger.info("STEP 1: FSS Company Taxonomy + Sentiment Scores")
    logger.info("=" * 60)

    from fss_pipeline import run_fss_pipeline

    fss_df = run_fss_pipeline(
        batch_size=batch_size,
        lookback_days=args.days,
        refresh_cache=args.refresh_cache,
    )
    logger.info(f"FSS result: {len(fss_df)} companies")

    if fss_df.empty:
        logger.error("No FSS data — cannot continue")
        sys.exit(1)

    # --- Step 2: Match to LSEG ---
    logger.info("=" * 60)
    logger.info("STEP 2: Match FSS Companies to LSEG RICs")
    logger.info("=" * 60)

    if args.skip_match:
        logger.info("Skipping matching (--skip-match), using cache only")

    from matching import run_matching

    match_df = run_matching(
        fss_df,
        refresh_cache=args.refresh_cache,
    )

    # --- Step 3: LSEG Financials ---
    import pandas as pd

    if args.skip_lseg:
        logger.info("Skipping LSEG pull (--skip-lseg)")
        lseg_df = pd.DataFrame()
    else:
        logger.info("=" * 60)
        logger.info("STEP 3: LSEG Financial Data (Current + Prior Quarter)")
        logger.info("=" * 60)

        verified_rics = match_df.loc[
            match_df["verified"] == True, "lseg_ric"
        ].tolist() if "verified" in match_df.columns else []

        # Filter to US-listed RICs only (strict: must end with known US suffix,
        # exclude known non-US and expired/defunct RICs)
        _US_SUFFIXES = (".O", ".N", ".A", ".K", ".OQ", ".PK", ".NB")
        verified_rics = [
            r for r in verified_rics
            if r and any(r.endswith(s) for s in _US_SUFFIXES) and "^" not in r
        ]

        if not verified_rics:
            logger.warning("No verified RICs — skipping LSEG pull")
            lseg_df = pd.DataFrame()
        else:
            from lseg_pipeline import run_lseg_pipeline
            lseg_df = run_lseg_pipeline(verified_rics)

    # --- Step 4: Merge and Output ---
    logger.info("=" * 60)
    logger.info("STEP 4: Merge and Write Output")
    logger.info("=" * 60)

    from merge import merge_and_output

    output_path = merge_and_output(fss_df, match_df, lseg_df)
    logger.info(f"Done! Output: {output_path}")


if __name__ == "__main__":
    main()
