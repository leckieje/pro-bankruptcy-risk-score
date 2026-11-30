"""
Sector-specific distress classification for financial companies.

Loads LSEG data and computes sector-appropriate health metrics + distress flags
for banks, insurance, REITs, and other financial companies.

Thresholds:
- Banks: NPL > 5% OR Texas Ratio proxy > 100% OR ROA < -0.5%
- Insurance: Combined Ratio > 120% OR negative net income
- REITs: Interest Coverage < 1.5x AND Debt/Assets > 65%
- Other financial: ROA < -1% AND negative net income
"""

import json
import pandas as pd
import numpy as np
from pathlib import Path

from .config import MODEL_DATA_DIR

LSEG_DATA_PATH = MODEL_DATA_DIR / "financial_sector_lseg_data.csv"
COMPANIES_PATH = MODEL_DATA_DIR / "financial_sector_companies.json"

EXCLUDED_SECTOR_KEYWORDS = ['bank', 'saving', 'insur', 'reit', 'mortgage', 'trust', 'investment']


def is_excluded_sector(industry: str) -> bool:
    if not industry:
        return False
    lower = industry.lower()
    return any(k in lower for k in EXCLUDED_SECTOR_KEYWORDS)


def get_sector_type(industry: str) -> str:
    if not industry:
        return "other_financial"
    lower = industry.lower()
    if "bank" in lower or "saving" in lower:
        return "bank"
    if "insur" in lower:
        return "insurance"
    if "reit" in lower or "mortgage" in lower:
        return "reit"
    return "other_financial"


def load_sector_data():
    """Load and process LSEG sector data. Returns dict keyed by RIC."""
    if not LSEG_DATA_PATH.exists():
        print(f"  [sector_distress] No LSEG data at {LSEG_DATA_PATH}")
        return {}

    df = pd.read_csv(LSEG_DATA_PATH)
    df = df.drop_duplicates(subset=["Instrument"], keep="first")

    results = {}
    for _, row in df.iterrows():
        ric = row["Instrument"]
        sector = row.get("sector_group", "other_financial")

        def num(col):
            val = row.get(col)
            if pd.isna(val):
                return None
            try:
                return float(val)
            except (ValueError, TypeError):
                return None

        total_assets = num("Total Assets")
        total_equity = num("Total Equity")
        total_liabilities = num("Total Liabilities")
        total_debt = num("Total Debt")
        net_income = num("Net Income Incl Extra Before Distributions")
        interest_expense = num("Interest Expense")
        npl = num("Non-Performing Loans - Broker Estimate")
        gross_loans = num("Total Gross Loans")
        tangible_bv = num("Tangible Book Value - Broker Estimate")
        combined_ratio = num("Combined Ratio - Broker Estimate")
        ebitda = num("EBITDA")

        npl_ratio = (npl / gross_loans) if npl is not None and gross_loans and gross_loans > 0 else None
        texas_ratio_proxy = (npl / tangible_bv) if npl is not None and tangible_bv and tangible_bv > 0 else None
        roa = (net_income / total_assets) if net_income is not None and total_assets and total_assets > 0 else None
        debt_assets = (total_debt / total_assets) if total_debt is not None and total_assets and total_assets > 0 else None

        net_interest_income = num("Net Interest Income")
        if sector == "reit" and ebitda is not None and interest_expense and interest_expense > 0:
            interest_coverage = ebitda / interest_expense
        elif sector == "bank" and net_interest_income is not None and interest_expense and interest_expense > 0:
            interest_coverage = net_interest_income / interest_expense
        elif interest_expense and interest_expense > 0 and net_income is not None:
            interest_coverage = (net_income + interest_expense) / interest_expense
        else:
            interest_coverage = None

        distressed = False
        status = "healthy"

        if sector == "bank":
            if npl_ratio is not None and npl_ratio > 0.05:
                distressed = True
            elif texas_ratio_proxy is not None and texas_ratio_proxy > 1.0:
                distressed = True
            elif roa is not None and roa < -0.005:
                distressed = True
            elif roa is not None and roa < 0.003:
                status = "watch"
            elif npl_ratio is not None and npl_ratio > 0.03:
                status = "watch"

        elif sector == "insurance":
            if combined_ratio is not None and combined_ratio > 120:
                distressed = True
            elif net_income is not None and net_income < 0:
                distressed = True
            elif combined_ratio is not None and combined_ratio > 100:
                status = "watch"

        elif sector == "reit":
            if (interest_coverage is not None and interest_coverage < 1.5 and
                    debt_assets is not None and debt_assets > 0.65):
                distressed = True
            elif interest_coverage is not None and interest_coverage < 1.5:
                status = "watch"
            elif debt_assets is not None and debt_assets > 0.75:
                status = "watch"

        else:
            if (roa is not None and roa < -0.01 and
                    net_income is not None and net_income < 0):
                distressed = True
            elif roa is not None and roa < 0:
                status = "watch"

        if distressed:
            status = "distressed"

        results[ric] = {
            "sector_type": sector,
            "npl_ratio": round(npl_ratio, 4) if npl_ratio is not None else None,
            "texas_ratio_proxy": round(texas_ratio_proxy, 4) if texas_ratio_proxy is not None else None,
            "roa": round(roa, 4) if roa is not None else None,
            "interest_coverage": round(interest_coverage, 2) if interest_coverage is not None else None,
            "combined_ratio": round(combined_ratio, 1) if combined_ratio is not None else None,
            "debt_assets": round(debt_assets, 4) if debt_assets is not None else None,
            "net_income": round(net_income) if net_income is not None else None,
            "distressed_by_sector": distressed,
            "status": status,
            "data_available": any(v is not None for v in [npl_ratio, texas_ratio_proxy, roa, combined_ratio, interest_coverage, debt_assets]),
        }

    return results


def build_sector_metrics_by_ticker(sector_data: dict, companies_json_path=None) -> dict:
    """Map sector data from RIC-keyed to ticker-keyed for frontend integration."""
    if companies_json_path is None:
        companies_json_path = COMPANIES_PATH

    with open(companies_json_path) as f:
        companies = json.load(f)

    ticker_map = {}
    for group in companies.values():
        for c in group:
            ric = c.get("ric")
            ticker = c.get("ticker")
            if ric and ticker and ric in sector_data:
                ticker_map[ticker] = sector_data[ric]

    return ticker_map
