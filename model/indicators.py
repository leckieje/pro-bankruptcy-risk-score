"""
Z-Score computation and absolute indicator engineering.

Every indicator is OUR calculation from approved LSEG "Standard Financials"
raw items. LSEG's own ratio columns (LSEG_*) are never used here — they are
only compared against these values in api-data-pull/sanity_check.py.

Flow items (EBIT, revenue, EBITDA, interest, cash flow) use trailing-twelve-
month sums (*_TTM, built by build_quarterly_panel.py). If a TTM value is not
available (fewer than 4 consecutive quarters), the single quarter × 4 is used.

Market value uses market cap on the last trading day of the calendar quarter
(SP_MARKETCAP_Q) — never today's value.
"""

import numpy as np
import pandas as pd

from .config import (
    MIN_MARKET_CAP, MIN_TOTAL_ASSETS, FSS_MIN_ARTICLES,
    X3_CAP, X4_CAP, X5_CAP, Z_CAP,
)


def _col(df, name):
    return df[name] if name in df.columns else pd.Series(np.nan, index=df.index)


def annual_flow(df, base):
    """TTM value for a flow item; falls back to the single quarter × 4."""
    return _col(df, f"{base}_TTM").fillna(_col(df, f"{base}_Q") * 4)


def market_cap(df):
    """Quarter-end market cap (raw units). Old files only have the snapshot column."""
    return _col(df, "SP_MARKETCAP_Q").fillna(_col(df, "SP_MARKETCAP_Current"))


def working_capital(df):
    """Current assets − current liabilities (our calc)."""
    return _col(df, "SP_CURRENT_ASSETS_Q") - _col(df, "IQ_TOTAL_CL_Q")


def quick_ratio(df):
    """(Current assets − inventory) ÷ current liabilities — LSEG's own definition."""
    cl = _col(df, "IQ_TOTAL_CL_Q").replace(0, np.nan)
    inv = _col(df, "IQ_INVENTORY_Q").fillna(0)
    return (_col(df, "SP_CURRENT_ASSETS_Q") - inv) / cl


def current_ratio(df):
    cl = _col(df, "IQ_TOTAL_CL_Q").replace(0, np.nan)
    return _col(df, "SP_CURRENT_ASSETS_Q") / cl


def interest_coverage(df):
    """EBITDA ÷ interest expense, both trailing twelve months."""
    ie = annual_flow(df, "IQ_INT_EXP").abs().replace(0, np.nan)
    return annual_flow(df, "IQ_EBITDA") / ie


def compute_z_score_capped(df):
    """Altman Z-Score (public manufacturer form) with component caps."""
    ta = _col(df, "IQ_TOTAL_ASSETS_Q").replace(0, np.nan)
    tl = _col(df, "IQ_TOTAL_LIAB_Q").replace(0, np.nan)
    has_base = ta.notna() & tl.notna() & (ta >= MIN_TOTAL_ASSETS) & (tl > 0)

    ebit = annual_flow(df, "IQ_EBIT").fillna(annual_flow(df, "IQ_NET_INC_PARENT"))
    re = _col(df, "IQ_RETAINED_EARNINGS_Q").fillna(0)
    wc = working_capital(df)
    mcap = market_cap(df)
    mv = mcap / 1_000_000                      # fundamentals are in millions
    rev = annual_flow(df, "IQ_TOTAL_REV").fillna(annual_flow(df, "IQ_GP"))

    x1 = wc / ta
    x2 = re / ta
    x3 = (ebit / ta).clip(*X3_CAP)
    x4 = (mv / tl).clip(*X4_CAP)
    x5 = (rev / ta).clip(*X5_CAP)

    components = pd.DataFrame({"x1": x1, "x2": x2, "x3": x3, "x4": x4, "x5": x5})
    valid_count = components.notna().sum(axis=1)

    z = (
        1.2 * x1.fillna(0) + 1.4 * x2.fillna(0) + 3.3 * x3.fillna(0)
        + 0.6 * x4.fillna(0) + 1.0 * x5.fillna(0)
    )
    z[~has_base | (valid_count < 3)] = np.nan
    z = z.clip(*Z_CAP)

    valid_mcap = mcap.notna() & (mcap >= MIN_MARKET_CAP)
    z[~valid_mcap] = np.nan
    return z


def compute_absolute_indicators(df):
    """Compute all absolute-level financial indicators for one quarter."""
    ta = _col(df, "IQ_TOTAL_ASSETS_Q").replace(0, np.nan)
    tl = _col(df, "IQ_TOTAL_LIAB_Q").replace(0, np.nan)

    z = compute_z_score_capped(df)

    qr = quick_ratio(df).clip(0, 50)

    ebitda = annual_flow(df, "IQ_EBITDA").fillna(annual_flow(df, "IQ_EBIT")).fillna(
        annual_flow(df, "IQ_NET_INC_PARENT"))
    debt_ebitda = (_col(df, "IQ_TOTAL_DEBT_Q") / ebitda.replace(0, np.nan)).clip(-20, 50)

    recv = _col(df, "IQ_TOTAL_RECEIV_Q").fillna(_col(df, "IQ_AR_RE_Q"))
    rev_ann = annual_flow(df, "IQ_TOTAL_REV").replace(0, np.nan)
    recv_rev = (recv / rev_ann).clip(0, 5)

    articles = _col(df, "FSS_Total_Articles")
    fss = _col(df, "FSS_Score_Avg").copy()
    fss[articles < FSS_MIN_ARTICLES] = np.nan
    fss_wk = _col(df, "FSS_Weekly_Change_Avg").copy()
    fss_wk[articles < FSS_MIN_ARTICLES] = np.nan
    fss_wk = fss_wk.clip(-20, 20)

    result = pd.DataFrame({
        "z_score": z,
        "quick_ratio": qr,
        "debt_ebitda": debt_ebitda,
        "recv_revenue": recv_rev,
        "fss_score": fss,
        "fss_weekly_change": fss_wk,
        "current_ratio": current_ratio(df).clip(0, 50),
        "interest_coverage": interest_coverage(df).clip(-50, 100),
        "wc_ta": (working_capital(df) / ta).clip(-5, 5),
        "ebit_ta": (annual_flow(df, "IQ_EBIT") / ta).clip(-5, 5),
        "tl_ta": (tl / ta).clip(0, 5),
    }, index=df.index)

    mcap = market_cap(df)
    valid_mcap = mcap.notna() & (mcap >= MIN_MARKET_CAP)
    result[~valid_mcap] = np.nan
    result = result.replace([np.inf, -np.inf], np.nan)
    return result
