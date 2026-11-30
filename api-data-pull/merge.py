"""Step 4: Merge FSS + LSEG data into the final output CSV."""

import logging
import shutil
from datetime import date
from pathlib import Path

import pandas as pd

from config import OUTPUT_DIR

logger = logging.getLogger(__name__)

# Column ordering for the final output
_ID_COLS = ["Company", "CompanyCode", "Ticker", "LSEG_RIC"]
_TAXONOMY_COLS = ["Sector", "SubSector", "Industry"]
_FSS_COLS = [
    "FSS_Score", "FSS_Signal", "FSS_Confidence", "FSS_Score_Date",
    "FSS_Daily_Change", "FSS_Weekly_Change",
    "FSS_Total_Articles", "FSS_Negative_Articles", "FSS_Positive_Articles",
]


def merge_and_output(
    fss_df: pd.DataFrame,
    match_df: pd.DataFrame,
    lseg_df: pd.DataFrame,
) -> Path:
    """
    Merge FSS, match, and LSEG DataFrames into a single output CSV.

    Returns the path to the output file.
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # --- Drop extra taxonomy/reference columns before merging ---
    _DROP_COLS = {
        "Region", "RegionDescriptor", "ListStatus", "Status",
        "RegistrationID", "URL", "Industry",
        "Address1", "Address2", "Address3", "City", "State",
        "Country", "PostalCode",
    }
    fss_df = fss_df.drop(columns=[c for c in _DROP_COLS if c in fss_df.columns])

    # Drop LSEG reference/address columns that leak through get_data
    _LSEG_REF_COLS = {
        "Address1", "Address2", "Address3", "City", "State",
        "Country", "PostalCode", "URL",
    }
    if not lseg_df.empty:
        lseg_df = lseg_df.drop(
            columns=[c for c in _LSEG_REF_COLS if c in lseg_df.columns]
        )

    # Drop any remaining score-extract duplicates (if not already handled)
    _SCORE_DUPES = {"company_name", "_company_code"}
    fss_df = fss_df.drop(columns=[c for c in _SCORE_DUPES if c in fss_df.columns])

    # --- Join FSS with match results ---
    fss_key = "_CompanyCode" if "_CompanyCode" in fss_df.columns else "CompanyCode"
    merged = fss_df.merge(
        match_df[["fss_id", "lseg_ric", "lseg_name", "verified"]],
        left_on=fss_key,
        right_on="fss_id",
        how="left",
    )

    # --- Join with LSEG financial data ---
    if not lseg_df.empty and "Instrument" in lseg_df.columns:
        merged = merged.merge(
            lseg_df,
            left_on="lseg_ric",
            right_on="Instrument",
            how="left",
        )
        merged.drop(columns=["Instrument"], errors="ignore", inplace=True)

    # --- Deduplicate: multiple FSS companies can map to the same RIC ---
    # Prefer rows that have an FSS score; keep all rows without a RIC
    has_ric = merged["lseg_ric"].notna() & (merged["lseg_ric"] != "")
    with_ric = merged[has_ric].copy()
    without_ric = merged[~has_ric]

    with_ric["_has_score"] = with_ric["score"].notna() if "score" in with_ric.columns else False
    with_ric = (
        with_ric
        .sort_values("_has_score", ascending=False)
        .drop_duplicates(subset=["lseg_ric"], keep="first")
        .drop(columns=["_has_score"])
    )
    merged = pd.concat([with_ric, without_ric], ignore_index=True)

    # --- Normalize column names for output ---
    col_rename = {
        "CompanyName": "Company",
        "_CompanyCode": "CompanyCode",
        "ExchangeTicker": "Ticker",
        "lseg_ric": "LSEG_RIC",
        "IndustryDescriptor": "Industry",
        # FSS score fields
        "score": "FSS_Score",
        "signal": "FSS_Signal",
        "confidence": "FSS_Confidence",
        "score_date": "FSS_Score_Date",
        "daily_percentage_change": "FSS_Daily_Change",
        "weekly_percentage_change": "FSS_Weekly_Change",
        "total_article_count": "FSS_Total_Articles",
        "negative_article_count": "FSS_Negative_Articles",
        "positive_article_count": "FSS_Positive_Articles",
    }
    merged.rename(columns=col_rename, inplace=True)

    # --- Order columns ---
    ordered_cols = []
    for col in _ID_COLS + _TAXONOMY_COLS + _FSS_COLS:
        if col in merged.columns:
            ordered_cols.append(col)

    # Add all LSEG columns (everything not yet included)
    _EXCLUDE_FROM_OUTPUT = {"fss_id", "verified", "lseg_name"}
    lseg_cols = sorted([
        c for c in merged.columns
        if c not in ordered_cols and c not in _EXCLUDE_FROM_OUTPUT
    ])
    ordered_cols.extend(lseg_cols)

    # Keep only columns that exist
    final_cols = [c for c in ordered_cols if c in merged.columns]
    output_df = merged[final_cols]

    # --- Write output ---
    today_str = date.today().isoformat()
    output_file = OUTPUT_DIR / f"bankruptcy_risk_data_{today_str}.csv"
    output_df.to_csv(output_file, index=False)
    logger.info(f"Wrote {len(output_df)} rows to {output_file}")

    # Copy as latest.csv
    latest_file = OUTPUT_DIR / "latest.csv"
    shutil.copy2(output_file, latest_file)
    logger.info(f"Copied to {latest_file}")

    # Summary
    logger.info(
        f"Summary: {len(output_df)} companies, "
        f"{output_df['FSS_Score'].notna().sum() if 'FSS_Score' in output_df.columns else 0} with FSS scores, "
        f"{output_df['LSEG_RIC'].notna().sum() if 'LSEG_RIC' in output_df.columns else 0} with LSEG data"
    )

    return output_file
