"""
Z-Score computation and absolute indicator engineering.

Extracted from run_level2.py — contains only the functions needed by
the frontend data generation pipeline.
"""

import numpy as np
import pandas as pd

from .config import (
    MIN_MARKET_CAP, MIN_TOTAL_ASSETS, FSS_MIN_ARTICLES,
    X3_CAP, X4_CAP, X5_CAP, Z_CAP,
)


def compute_z_score_capped(df):
    """Compute Z-Score with component capping and minimum total assets."""
    ta = df["IQ_TOTAL_ASSETS_Q"].replace(0, np.nan)
    tl = df["IQ_TOTAL_LIAB_Q"].replace(0, np.nan)
    has_base = ta.notna() & tl.notna() & (ta >= MIN_TOTAL_ASSETS) & (tl > 0)

    ebit = df["IQ_EBIT_Q"].fillna(df["IQ_NET_INC_PARENT_Q"])
    re = df["IQ_RETAINED_EARNINGS_Q"].fillna(0)
    wc = df["IQ_WORKING_CAP_Q"].copy()
    if "SP_CURRENT_ASSETS_Q" in df.columns:
        wc = wc.fillna(df["SP_CURRENT_ASSETS_Q"] - df["IQ_TOTAL_CL_Q"])
    mv = df["SP_MARKETCAP_Current"] / 1_000_000
    rev = df["IQ_TOTAL_REV_Q"].fillna(df["IQ_GP_Q"])

    x1 = wc / ta
    x2 = re / ta
    x3 = ((ebit * 4) / ta).clip(*X3_CAP)
    x4 = (mv / tl).clip(*X4_CAP)
    x5 = ((rev * 4) / ta).clip(*X5_CAP)

    components = pd.DataFrame({"x1": x1, "x2": x2, "x3": x3, "x4": x4, "x5": x5})
    valid_count = components.notna().sum(axis=1)

    z = (
        1.2 * x1.fillna(0) + 1.4 * x2.fillna(0) + 3.3 * x3.fillna(0)
        + 0.6 * x4.fillna(0) + 1.0 * x5.fillna(0)
    )
    z[~has_base | (valid_count < 3)] = np.nan
    z = z.clip(*Z_CAP)

    valid_mcap = df["SP_MARKETCAP_Current"].notna() & (df["SP_MARKETCAP_Current"] >= MIN_MARKET_CAP)
    z[~valid_mcap] = np.nan
    return z


def compute_absolute_indicators(df):
    """Compute all absolute-level financial indicators for one quarter."""
    ta = df["IQ_TOTAL_ASSETS_Q"].replace(0, np.nan)
    tl = df["IQ_TOTAL_LIAB_Q"].replace(0, np.nan)

    z = compute_z_score_capped(df)

    qr = df["IQ_QUICK_RATIO"].copy()
    if "SP_CURRENT_ASSETS_Q" in df.columns:
        cl = df["IQ_TOTAL_CL_Q"].replace(0, np.nan)
        recv = df.get("IQ_TOTAL_RECEIV_Q", pd.Series(0, index=df.index)).fillna(0)
        derived = (df["SP_CURRENT_ASSETS_Q"] - recv) / cl
        qr = qr.fillna(derived)
    qr = qr.clip(0, 50)

    ebitda = df["IQ_EBITDA_Q"].fillna(df["IQ_EBIT_Q"]).fillna(df["IQ_NET_INC_PARENT_Q"])
    debt = df["IQ_TOTAL_DEBT_Q"]
    ebitda_ann = (ebitda * 4).replace(0, np.nan)
    debt_ebitda = debt / ebitda_ann
    debt_ebitda = debt_ebitda.clip(-20, 50)

    recv_col = df["IQ_TOTAL_RECEIV_Q"].fillna(df["IQ_AR_RE_Q"])
    rev_safe = df["IQ_TOTAL_REV_Q"].replace(0, np.nan)
    recv_rev = recv_col / rev_safe
    recv_rev = recv_rev.clip(0, 5)

    fss = df["FSS_Score_Avg"].copy()
    fss[df["FSS_Total_Articles"] < FSS_MIN_ARTICLES] = np.nan

    fss_wk = df["FSS_Weekly_Change_Avg"].copy()
    fss_wk[df["FSS_Total_Articles"] < FSS_MIN_ARTICLES] = np.nan
    fss_wk = fss_wk.clip(-20, 20)

    current_ratio = df["IQ_CURRENT_RATIO"].clip(0, 50)
    int_cov = df["IQ_INT_COVERAGE"].clip(-50, 100)
    wc_ta = (df["IQ_WORKING_CAP_Q"] / ta).clip(-5, 5)
    ebit_ta = ((df["IQ_EBIT_Q"] * 4) / ta).clip(-5, 5)
    tl_ta = (tl / ta).clip(0, 5)

    valid_mcap = df["SP_MARKETCAP_Current"].notna() & (df["SP_MARKETCAP_Current"] >= MIN_MARKET_CAP)

    result = pd.DataFrame({
        "z_score": z,
        "quick_ratio": qr,
        "debt_ebitda": debt_ebitda,
        "recv_revenue": recv_rev,
        "fss_score": fss,
        "fss_weekly_change": fss_wk,
        "current_ratio": current_ratio,
        "interest_coverage": int_cov,
        "wc_ta": wc_ta,
        "ebit_ta": ebit_ta,
        "tl_ta": tl_ta,
    }, index=df.index)

    result[~valid_mcap] = np.nan
    result = result.replace([np.inf, -np.inf], np.nan)
    return result
