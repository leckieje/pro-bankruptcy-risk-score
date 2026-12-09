"""
Sector-specific health metrics for financial companies (banks, insurers, REITs).

All metrics are OUR calculations from reported LSEG Standard Financials items
in the quarterly panel files — no broker estimates, no LSEG-derived ratios.

Reserve Ratio (banks) = |loan loss allowance| / gross loans (COA ALLA / ATGL).
It is shown as a labelled stand-in for credit quality, NOT as an NPL ratio:
it measures what the bank has set aside, not what is actually non-performing.

NPL Ratio (banks) = non-performing loans / gross loans (FIN_NPL / FIN_GROSS_LOANS).
Texas Ratio proxy (banks) = non-performing loans /
    (equity - goodwill - intangibles + loan loss allowance).
FIN_NPL is LSEG "Loans - Non-Performing & Impaired" (TR.F.LoansNonPerfImpair),
= COA VRUQ Non-Performing Loans (approved; mapping confirmed 2026-12-08).

Not published (set to None):
  * Combined Ratio — our calculation from reported items does not reconcile with
    reported combined ratios, so it is not shown.

"Distressed" uses the same definitions as the financial model
(model/financial_model.py), evaluated at the latest quarter.
"""

import numpy as np
import pandas as pd

TEXAS_MIN_DENOM_SHARE = 0.01   # Texas denominator must be >= 1% of total assets
BANK_MIN_LOAN_SHARE = 0.10     # bank gross loans below 10% of assets = bad loan data

EXCLUDED_SECTOR_KEYWORDS = ['bank', 'saving', 'insur', 'reit', 'mortgage', 'trust', 'investment']


def is_excluded_sector(industry: str) -> bool:
    if not industry or not isinstance(industry, str):
        return False
    lower = industry.lower()
    return any(k in lower for k in EXCLUDED_SECTOR_KEYWORDS)


def get_sector_type(industry: str) -> str:
    if not industry or not isinstance(industry, str):
        return "other_financial"
    lower = industry.lower()
    if "bank" in lower or "saving" in lower:
        return "bank"
    if "insur" in lower:
        return "insurance"
    if "reit" in lower or "mortgage" in lower:
        return "reit"
    return "other_financial"


def _r(v, nd):
    return None if v is None or pd.isna(v) or np.isinf(v) else round(float(v), nd)


def build_sector_metrics(raw_latest, flags_latest, codes):
    """
    raw_latest: latest-quarter panel rows indexed by CompanyCode.
    flags_latest: Series of distress flags (1/0/NaN) from financial_model.distress_flags.
    Returns {CompanyCode: metrics dict}.
    """
    from .financial_model import quarter_metrics
    from .indicators import annual_flow

    df = raw_latest[raw_latest.index.isin(codes)]
    m = quarter_metrics(df)
    ta = df["IQ_TOTAL_ASSETS_Q"].where(df["IQ_TOTAL_ASSETS_Q"] > 0)
    ni_ttm = annual_flow(df, "IQ_NET_INC_PARENT")
    roa_annual = ni_ttm / ta
    nan = pd.Series(np.nan, index=df.index)
    gl = df.get("FIN_GROSS_LOANS", nan)
    allow = df.get("FIN_LOAN_LOSS_ALLOW", nan).abs()
    # Data-quality guards (bad source values at a few small banks):
    #   gross loans > total assets, or < 10% of total assets (a bank's loan book
    #   is normally most of its assets) -> loan data unusable: no NPL / Reserve / Texas
    #   tangible equity + reserves < 1% of assets -> Texas denominator unusable
    loans_ok = (m["sector"] == "bank") & gl.gt(0) & ~(gl > ta) & ~(gl < BANK_MIN_LOAN_SHARE * ta)
    reserve = (allow / gl).where(loans_ok)
    npl = df.get("FIN_NPL", nan)
    npl_ratio = (npl / gl).where(loans_ok)
    tang = (df.get("IQ_TOTAL_EQUITY_Q", nan) - df.get("IQ_GOODWILL_Q", nan).fillna(0)
            - df.get("IQ_INTANGIBLES_Q", nan).fillna(0) + allow.fillna(0))
    texas = (npl / tang).where(loans_ok & (tang >= TEXAS_MIN_DENOM_SHARE * ta))

    out = {}
    for code in df.index:
        flag = flags_latest.get(code, np.nan)
        out[code] = {
            "sector_type": m.at[code, "sector"],
            "roa": _r(roa_annual.get(code), 4),
            "interest_coverage": _r(m.at[code, "interest_cov"], 2),
            "debt_assets": _r(m.at[code, "debt_assets"], 4),
            "npl_ratio": _r(npl_ratio.get(code), 4),
            "reserve_ratio": _r(reserve.get(code), 4),
            "texas_ratio_proxy": _r(texas.get(code), 4),
            "combined_ratio": None,
            "net_income": _r(ni_ttm.get(code), 0),
            "distressed_by_sector": bool(flag == 1),
            "status": "distressed" if flag == 1 else ("healthy" if flag == 0 else "unknown"),
            "data_available": any(pd.notna(x) for x in (
                roa_annual.get(code), m.at[code, "interest_cov"], m.at[code, "debt_assets"])),
        }
    return out
