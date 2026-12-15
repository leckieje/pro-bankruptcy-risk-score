#!/usr/bin/env python3
"""
Generate frontend data for the bankruptcy risk score app.

Produces a JSON file containing per-company:
- Historical distress probabilities (walk-forward, no leakage)
- 64-state toggle lookup (all indicator on/off combinations)
- SHAP values for breakdown bar
- Cone projection (OLS center + confidence bands)
- Financial data for the data table

Runtime: ~16-20 minutes for full batch.

Usage:
    python -m model.generate_frontend_data
    python -m model.generate_frontend_data --data-dir /path/to/historical
    python -m model.generate_frontend_data --output-dir /path/to/output
"""

import argparse
import json
import itertools
import numpy as np
import pandas as pd
from pathlib import Path
from collections import OrderedDict
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
import shap
import warnings
warnings.filterwarnings('ignore')

from .config import (
    HISTORICAL_DATA_DIR, FRONTEND_DATA_DIR, MODEL_DATA_DIR,
    DISTRESS_THRESHOLD, LOOKBACK, N_ESTIMATORS, MAX_DEPTH_RF,
    MAX_DEPTH_GB, LEARNING_RATE, INDICATORS, INDICATOR_ORDER, RF_CLASS_WEIGHT,
    MIN_MARKET_CAP, SHELL_INDUSTRIES, SPAC_NAME_PATTERN, SPAC_NAME_INDUSTRIES,
)
from .indicators import (
    compute_absolute_indicators, annual_flow, market_cap, working_capital,
    quick_ratio, current_ratio, interest_coverage,
)
from .sector_distress import is_excluded_sector, build_sector_metrics
from . import financial_model, taxonomy

# Financial-sector companies (banks, insurers, REITs, ...) are scored by the
# separate financial model. Z-Score is not meaningful for them, so they are
# excluded from the main model's training labels and eligible sets.
FINANCIAL_CODES = set()



# =============================================================================
# DATA LOADING
# =============================================================================

def discover_quarters(data_dir):
    files = sorted(data_dir.glob("Q*_*.csv"))
    quarters = [f.stem for f in files]

    def sort_key(q):
        parts = q.split("_")
        return int(parts[1]) * 4 + int(parts[0][1])

    quarters.sort(key=sort_key)
    return quarters


def is_spac_or_shell(df):
    """SPACs and shell companies: FSS 'Shell Company' industry or a SPAC-style name."""
    industry = df["Industry"].fillna("")
    name = (df["Company"].fillna("").str.contains(SPAC_NAME_PATTERN, case=False, regex=True)
            & industry.isin(SPAC_NAME_INDUSTRIES))
    return industry.isin(SHELL_INDUSTRIES) | name


def load_all_quarter_data(quarters, data_dir):
    print(f"Loading {len(quarters)} quarters...")
    all_data = OrderedDict()
    raw_data = OrderedDict()

    for q in quarters:
        filepath = data_dir / f"{q}.csv"
        df = pd.read_csv(filepath)
        df = df.drop_duplicates("CompanyCode")
        df = df[~is_spac_or_shell(df)]
        indicators = compute_absolute_indicators(df)
        indicators.index = df["CompanyCode"].values

        tl = df["IQ_TOTAL_LIAB_Q"].replace(0, np.nan)
        cf_tl = annual_flow(df, "IQ_NET_CASHFLOW_OP") / tl
        indicators["cf_tl"] = cf_tl.clip(-10, 10).replace([np.inf, -np.inf], np.nan).values

        fin = df.loc[df["Industry"].fillna("").map(is_excluded_sector), "CompanyCode"]
        FINANCIAL_CODES.update(fin.tolist())

        all_data[q] = indicators
        raw_data[q] = df.set_index("CompanyCode")

    return all_data, raw_data


# =============================================================================
# FEATURE ENGINEERING
# =============================================================================

_FEATURE_CACHE = {}


def engineer_features_for_company(all_data, quarters, company, obs_idx, indicators_to_use):
    key = (company, obs_idx, tuple(indicators_to_use))
    if key not in _FEATURE_CACHE:
        _FEATURE_CACHE[key] = _engineer_features(all_data, quarters, company, obs_idx, indicators_to_use)
    return dict(_FEATURE_CACHE[key])


def _engineer_features(all_data, quarters, company, obs_idx, indicators_to_use):
    lookback_qs = quarters[obs_idx - LOOKBACK + 1: obs_idx + 1]
    features = {}

    for ind in indicators_to_use:
        values = []
        for q in lookback_qs:
            if q in all_data and company in all_data[q].index:
                val = all_data[q].loc[company, ind]
                values.append(val)
            else:
                values.append(np.nan)

        values = np.array(values, dtype=float)
        valid = ~np.isnan(values)

        if valid.sum() == 0:
            features[f"{ind}_current"] = np.nan
            features[f"{ind}_mean"] = np.nan
            features[f"{ind}_slope"] = np.nan
            features[f"{ind}_min"] = np.nan
            features[f"{ind}_max"] = np.nan
            features[f"{ind}_volatility"] = np.nan
            continue

        features[f"{ind}_current"] = values[-1] if valid[-1] else np.nan
        valid_vals = values[valid]
        features[f"{ind}_mean"] = np.mean(valid_vals)
        features[f"{ind}_min"] = np.min(valid_vals)
        features[f"{ind}_max"] = np.max(valid_vals)
        features[f"{ind}_volatility"] = np.std(valid_vals) if len(valid_vals) > 1 else 0

        if valid.sum() >= 3:
            x = np.arange(len(values))
            features[f"{ind}_slope"] = np.polyfit(x[valid], values[valid], 1)[0]
        else:
            features[f"{ind}_slope"] = np.nan

    z_curr = features.get("z_score_current", np.nan)
    if not np.isnan(z_curr):
        features["z_distance_from_distress"] = z_curr - DISTRESS_THRESHOLD
    else:
        features["z_distance_from_distress"] = np.nan

    z_slope = features.get("z_score_slope", np.nan)
    if not np.isnan(z_curr) and not np.isnan(z_slope):
        features["z_level_x_slope"] = z_curr * z_slope
    else:
        features["z_level_x_slope"] = np.nan

    return features


def engineer_features_batch(all_data, quarters, companies, obs_idx, indicators_to_use):
    rows = []
    for company in companies:
        rows.append(engineer_features_for_company(all_data, quarters, company, obs_idx, indicators_to_use))
    return pd.DataFrame(rows, index=companies)


# =============================================================================
# MODEL TRAINING & PREDICTION
# =============================================================================

def generate_labels(all_data, quarters, obs_start_idx, obs_end_idx):
    z_panel = pd.DataFrame({q: all_data[q]["z_score"] for q in quarters})
    labels = []

    for obs_idx in range(obs_start_idx, min(obs_end_idx + 1, len(quarters) - 2)):
        obs_q = quarters[obs_idx]
        fut_q1 = quarters[obs_idx + 1]
        fut_q2 = quarters[obs_idx + 2]

        obs_z = z_panel[obs_q]
        fut_z1 = z_panel[fut_q1]
        fut_z2 = z_panel[fut_q2]

        not_distress = obs_z.notna() & (obs_z > DISTRESS_THRESHOLD)
        not_distress &= ~obs_z.index.isin(FINANCIAL_CODES)
        crossed = not_distress & (
            (fut_z1.notna() & (fut_z1 <= DISTRESS_THRESHOLD)) |
            (fut_z2.notna() & (fut_z2 <= DISTRESS_THRESHOLD))
        )
        # A "stayed healthy" label needs BOTH future quarters observed. Companies
        # that stop reporting (delisted, bankrupt, acquired) are censored, not
        # counted as healthy — counting them as 0 biases the model toward survivors.
        stayed = not_distress & ~crossed & (
            fut_z1.notna() & (fut_z1 > DISTRESS_THRESHOLD) &
            fut_z2.notna() & (fut_z2 > DISTRESS_THRESHOLD)
        )

        for company in z_panel.index[crossed | stayed]:
            if crossed[company] or stayed[company]:
                labels.append({
                    "CompanyCode": company,
                    "obs_quarter_idx": obs_idx,
                    "label": 1 if crossed[company] else 0,
                })

    return pd.DataFrame(labels) if labels else pd.DataFrame()


def train_ensemble(X_train, y_train):
    rf = RandomForestClassifier(
        n_estimators=N_ESTIMATORS, max_depth=MAX_DEPTH_RF,
        min_samples_leaf=10, class_weight=RF_CLASS_WEIGHT,
        random_state=42, n_jobs=-1,
    )
    gb = GradientBoostingClassifier(
        n_estimators=N_ESTIMATORS, max_depth=MAX_DEPTH_GB,
        learning_rate=LEARNING_RATE, min_samples_leaf=10,
        subsample=0.8, random_state=42,
    )
    rf.fit(X_train, y_train)
    gb.fit(X_train, y_train)
    return rf, gb


def predict_ensemble(rf, gb, X_test):
    rf_probs = rf.predict_proba(X_test)[:, 1]
    gb_probs = gb.predict_proba(X_test)[:, 1]
    return (rf_probs + gb_probs) / 2


def eligible_companies(all_data, q):
    """Non-financial companies with a Z-Score above the distress line at quarter q."""
    z = all_data[q]["z_score"]
    mask = z.notna() & (z > DISTRESS_THRESHOLD) & ~z.index.isin(FINANCIAL_CODES)
    return z.index[mask]


# =============================================================================
# HISTORICAL PROBABILITIES (walk-forward)
# =============================================================================

def generate_historical_probabilities(all_data, quarters, shuffle_labels=False, train_exclude=None):
    """
    Walk-forward: for each quarter T (where we have enough lookback),
    train only on labels whose outcomes are known at T, then predict at T.

    A training label observed at quarter t needs outcomes at t+1 and t+2, so
    t must be <= T-2. (Previously t <= T-1 was used, which put the outcome at
    T+1 — a quarter in the future — into the training set.)

    shuffle_labels / train_exclude are only used by model/backtest.py
    (shuffled-label sanity check and survivorship comparison).
    """
    print("\nGenerating historical probabilities (walk-forward)...")
    n_quarters = len(quarters)
    first_predict_idx = LOOKBACK + 2

    company_histories = {}

    for eval_idx in range(first_predict_idx, n_quarters):
        print(f"  Quarter {quarters[eval_idx]} (idx {eval_idx})...", end="", flush=True)

        train_labels = generate_labels(all_data, quarters, LOOKBACK - 1, eval_idx - 2)
        if train_exclude:
            train_labels = train_labels[~train_labels["CompanyCode"].isin(train_exclude)]
        if shuffle_labels and len(train_labels):
            train_labels = train_labels.assign(
                label=np.random.default_rng(eval_idx).permutation(train_labels["label"].values))
        if len(train_labels) == 0 or train_labels["label"].nunique() < 2:
            print(" skipped (no training data)")
            continue

        X_rows = []
        for _, row in train_labels.iterrows():
            X_rows.append(engineer_features_for_company(
                all_data, quarters, row["CompanyCode"], row["obs_quarter_idx"], INDICATORS
            ))
        X_train = pd.DataFrame(X_rows)
        y_train = train_labels["label"].values

        train_medians = X_train.median()
        X_train_filled = X_train.fillna(train_medians)
        valid_cols = X_train_filled.columns[X_train_filled.notna().any()].tolist()
        X_train_filled = X_train_filled[valid_cols]

        rf, gb = train_ensemble(X_train_filled, y_train)

        current_q = quarters[eval_idx]
        if eval_idx < LOOKBACK:
            print(" skipped (insufficient lookback)")
            continue

        eligible = eligible_companies(all_data, current_q)

        if len(eligible) == 0:
            print(" no eligible companies")
            continue

        X_pred = engineer_features_batch(all_data, quarters, eligible, eval_idx, INDICATORS)
        X_pred_filled = X_pred.fillna(train_medians).reindex(columns=valid_cols, fill_value=0)

        probs = predict_ensemble(rf, gb, X_pred_filled)

        for company, prob in zip(eligible, probs):
            if company not in company_histories:
                company_histories[company] = []
            company_histories[company].append({
                "quarter": current_q,
                "probability": round(float(prob), 4),
            })

        print(f" predicted {len(eligible)} companies")

    return company_histories


# =============================================================================
# CURRENT QUARTER: 64 TOGGLE STATES + SHAP
# =============================================================================

def generate_toggle_states_and_shap(all_data, quarters):
    """
    Train on all available data, then for the latest quarter:
    - Compute probability for all 64 indicator combinations
    - Compute SHAP values for the all-on model
    """
    print("\nGenerating toggle states and SHAP values...")
    n_quarters = len(quarters)
    latest_idx = n_quarters - 1
    train_end_idx = n_quarters - 3

    train_labels = generate_labels(all_data, quarters, LOOKBACK - 1, train_end_idx)
    print(f"  Training data: {len(train_labels)} samples, {train_labels['label'].sum()} positive")
    y_train = train_labels["label"].values

    print("  Engineering features (all indicators)...")
    X_rows = []
    for _, row in train_labels.iterrows():
        X_rows.append(engineer_features_for_company(
            all_data, quarters, row["CompanyCode"], row["obs_quarter_idx"], INDICATORS
        ))
    X_train_all = pd.DataFrame(X_rows)
    train_medians_all = X_train_all.median()

    latest_q = quarters[latest_idx]
    eligible = eligible_companies(all_data, latest_q)
    print(f"  Eligible companies at {latest_q}: {len(eligible)}")

    X_current_all = engineer_features_batch(all_data, quarters, eligible, latest_idx, INDICATORS)

    X_train_filled_full = X_train_all.fillna(train_medians_all)
    valid_cols_full = X_train_filled_full.columns[X_train_filled_full.notna().any()].tolist()
    X_train_filled_full = X_train_filled_full[valid_cols_full]

    print("  Training full model...")
    rf_full, gb_full = train_ensemble(X_train_filled_full, y_train)

    X_current_filled_full = X_current_all.fillna(train_medians_all).reindex(columns=valid_cols_full, fill_value=0)

    print("  Computing SHAP values (RF model)...")
    explainer = shap.TreeExplainer(rf_full)
    shap_values = explainer.shap_values(X_current_filled_full)

    if isinstance(shap_values, list):
        shap_values = shap_values[1]
    elif shap_values.ndim == 3:
        shap_values = shap_values[:, :, 1]

    base_expected = explainer.expected_value
    if isinstance(base_expected, (list, np.ndarray)) and len(base_expected) > 1:
        base_value = float(base_expected[1])
    else:
        base_value = float(base_expected)

    feature_names = valid_cols_full
    indicator_shap = {}
    for i, company in enumerate(eligible):
        company_shap = {}
        for ind in INDICATORS:
            ind_cols = [j for j, col in enumerate(feature_names) if col.startswith(f"{ind}_")]
            company_shap[ind] = float(np.sum(shap_values[i, ind_cols]))
        for col_name in ["z_distance_from_distress", "z_level_x_slope"]:
            if col_name in feature_names:
                j = feature_names.index(col_name)
                company_shap["z_score"] += float(shap_values[i, j])
        indicator_shap[company] = company_shap

    print("  Computing 64 toggle states...")
    toggle_results = {company: {} for company in eligible}
    all_combos = list(itertools.product([0, 1], repeat=6))

    def cols_for_indicators(active_inds):
        cols = []
        for col in valid_cols_full:
            for ind in active_inds:
                if col.startswith(f"{ind}_"):
                    cols.append(col)
                    break
            else:
                if col in ("z_distance_from_distress", "z_level_x_slope") and "z_score" in active_inds:
                    cols.append(col)
        return cols

    for combo_num, combo in enumerate(all_combos):
        key = "".join(str(b) for b in combo)
        active_indicators = [INDICATORS[i] for i, b in enumerate(combo) if b == 1]

        # No indicators → the model knows nothing → historical base rate
        base_rate = round(float(np.mean(y_train)), 4)
        if len(active_indicators) == 0:
            for company in eligible:
                toggle_results[company][key] = base_rate
            continue

        combo_cols = cols_for_indicators(active_indicators)
        if len(combo_cols) == 0:
            for company in eligible:
                toggle_results[company][key] = base_rate
            continue

        X_train_combo = X_train_all[combo_cols].fillna(train_medians_all[combo_cols])
        X_train_combo = X_train_combo[X_train_combo.columns[X_train_combo.notna().any()]]
        combo_valid_cols = X_train_combo.columns.tolist()

        rf_combo, gb_combo = train_ensemble(X_train_combo, y_train)

        X_pred_combo = X_current_all[combo_cols].fillna(train_medians_all[combo_cols])
        X_pred_combo = X_pred_combo.reindex(columns=combo_valid_cols, fill_value=0)
        probs_combo = predict_ensemble(rf_combo, gb_combo, X_pred_combo)

        for company, prob in zip(eligible, probs_combo):
            toggle_results[company][key] = round(float(prob), 4)

        if (combo_num + 1) % 10 == 0:
            print(f"    {combo_num + 1}/64 combinations done")

    print(f"    64/64 combinations done")
    return eligible, toggle_results, indicator_shap, float(base_value)


# =============================================================================
# ISOTONIC BASE RATE LOOKUP
# =============================================================================

def build_isotonic_lookup(all_data, quarters):
    """Fit a monotone-decreasing isotonic regression mapping z_score -> expected distress rate.
    Uses the same observation pairs as generate_labels but collects all healthy company-quarters.
    """
    rows = []
    for i, q in enumerate(quarters[:-2]):
        z_obs  = all_data[q]["z_score"]  if q  in all_data else None
        z_fut1 = all_data[quarters[i+1]]["z_score"] if quarters[i+1] in all_data else None
        z_fut2 = all_data[quarters[i+2]]["z_score"] if quarters[i+2] in all_data else None
        if z_obs is None or z_fut1 is None or z_fut2 is None:
            continue
        for code in z_obs.index:
            zo = z_obs.get(code, np.nan)
            if pd.isna(zo) or zo <= DISTRESS_THRESHOLD or code in FINANCIAL_CODES:
                continue
            zf1 = z_fut1.get(code, np.nan)
            zf2 = z_fut2.get(code, np.nan)
            crossed = int(
                (not pd.isna(zf1) and zf1 <= DISTRESS_THRESHOLD) or
                (not pd.isna(zf2) and zf2 <= DISTRESS_THRESHOLD)
            )
            if not crossed and (pd.isna(zf1) or pd.isna(zf2)):
                continue  # censored — outcome unknown
            rows.append({"z_score": zo, "crossed": crossed})

    obs = pd.DataFrame(rows)
    obs["bin"] = (obs.z_score // 0.2) * 0.2
    binned = obs.groupby("bin").agg(n=("crossed", "count"), k=("crossed", "sum")).reset_index()
    binned["raw_rate"] = binned.k / binned.n

    ir = IsotonicRegression(increasing=False, out_of_bounds="clip")
    ir.fit(binned.bin, binned.raw_rate, sample_weight=binned.n)
    return ir


# =============================================================================
# TREND METRICS
# =============================================================================

def compute_trend_metrics(history):
    """Return (prob_slope, prob_acceleration) over the last min(6, n) history points.
    slope = linear fit slope (change per quarter)
    acceleration = 2nd derivative of quadratic fit (change in slope per quarter)
    Returns (None, None) if fewer than 3 points.
    """
    n = min(6, len(history))
    if n < 3:
        return None, None
    window = np.array([h["probability"] for h in history[-n:]])
    x = np.arange(n)
    slope = np.polyfit(x, window, 1)[0]
    accel = 2.0 * np.polyfit(x, window, 2)[0]
    return round(float(slope), 6), round(float(accel), 6)


# =============================================================================
# CONE PROJECTION
# =============================================================================

def compute_cone_projection(history):
    if len(history) < 2:
        return None

    probs = [h["probability"] for h in history]
    n = len(probs)
    window = probs[-min(6, n):]
    n_pts = len(window)

    x = np.arange(n_pts)
    y = np.array(window)

    slope, intercept = np.polyfit(x, y, 1)

    if abs(slope) > 0.15:
        slope = slope * 0.5

    center_q1 = intercept + slope * n_pts
    center_q2 = intercept + slope * (n_pts + 1)

    fitted = intercept + slope * x
    residuals = y - fitted
    residual_std = np.std(residuals) if len(residuals) > 2 else 0.06
    residual_std = max(residual_std, 0.03)

    band_q1 = 1.5 * residual_std
    band_q2 = 2.0 * residual_std

    center_q1 = np.clip(center_q1, 0, 1)
    center_q2 = np.clip(center_q2, 0, 1)

    return {
        "center": [round(center_q1, 4), round(center_q2, 4)],
        "upper": [round(min(center_q1 + band_q1, 1.0), 4), round(min(center_q2 + band_q2, 1.0), 4)],
        "lower": [round(max(center_q1 - band_q1, 0.0), 4), round(max(center_q2 - band_q2, 0.0), 4)],
        "method": "company_residual" if len(window) >= 4 else "model_fallback",
    }


# =============================================================================
# FINANCIAL DATA TABLE
# =============================================================================

def safe_float(val):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    try:
        v = float(val)
        if np.isinf(v):
            return None
        return round(v, 4)
    except (ValueError, TypeError):
        return None


def safe_int(val):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return None


def build_financials(raw_data, quarters, company):
    """Financial data object for the data table. All ratios are our own calcs."""
    latest_q = quarters[-1]
    if company not in raw_data[latest_q].index:
        return None

    df = raw_data[latest_q].loc[[company]]
    row = df.iloc[0]
    one = lambda s: safe_float(s.iloc[0])
    f = {}

    text = lambda v: "" if v is None or pd.isna(v) else str(v)
    f["company"] = text(row.get("Company"))
    f["ticker"] = text(row.get("Ticker"))
    f["industry"] = text(row.get("Industry"))
    f["quarter"] = latest_q
    f["period_end"] = None if pd.isna(row.get("PeriodEnd")) else str(row.get("PeriodEnd"))
    f["reporting_basis"] = None if pd.isna(row.get("ReportingBasis")) else str(row.get("ReportingBasis"))

    ta = safe_float(row.get("IQ_TOTAL_ASSETS_Q"))
    tl = safe_float(row.get("IQ_TOTAL_LIAB_Q"))
    debt = safe_float(row.get("IQ_TOTAL_DEBT_Q"))
    ebitda = one(annual_flow(df, "IQ_EBITDA"))
    ebit = one(annual_flow(df, "IQ_EBIT"))
    rev = one(annual_flow(df, "IQ_TOTAL_REV"))
    cf_ops = one(annual_flow(df, "IQ_NET_CASHFLOW_OP"))
    recv = safe_float(row.get("IQ_TOTAL_RECEIV_Q"))
    div = lambda a, b: safe_float(a / b) if a is not None and b else None

    f["quick_ratio"] = one(quick_ratio(df))
    f["current_ratio"] = one(current_ratio(df))
    f["working_capital"] = one(working_capital(df))
    f["interest_coverage"] = one(interest_coverage(df))
    f["cash_equiv"] = safe_float(row.get("IQ_CASH_EQUIV_Q"))
    f["debt_ebitda"] = div(debt, ebitda)
    f["tl_ta"] = div(tl, ta)
    f["ebit_ta"] = div(ebit, ta)
    f["cf_tl"] = div(cf_ops, tl)
    f["sales_ta"] = div(rev, ta)
    f["recv_revenue"] = div(recv, rev)

    # Flow items below are trailing twelve months
    f["ebitda"] = ebitda
    f["ebit"] = ebit
    f["total_revenue"] = rev
    f["cf_operations"] = cf_ops
    f["gross_profit"] = one(annual_flow(df, "IQ_GP"))
    f["net_income"] = one(annual_flow(df, "IQ_NET_INC_PARENT"))
    f["operating_income"] = one(annual_flow(df, "IQ_OPER_INC_RE"))
    f["interest_expense"] = one(annual_flow(df, "IQ_INT_EXP"))

    f["total_debt"] = debt
    f["total_liabilities"] = tl
    f["current_liabilities"] = safe_float(row.get("IQ_TOTAL_CL_Q"))
    f["total_equity"] = safe_float(row.get("IQ_TOTAL_EQUITY_Q"))
    f["retained_earnings"] = safe_float(row.get("IQ_RETAINED_EARNINGS_Q"))
    f["accounts_receivable"] = safe_float(row.get("IQ_AR_RE_Q"))
    f["total_receivables"] = recv
    f["total_assets"] = ta
    f["current_assets"] = safe_float(row.get("SP_CURRENT_ASSETS_Q"))

    f["fss_score"] = safe_float(row.get("FSS_Score_Avg"))
    f["fss_max"] = safe_float(row.get("FSS_Score_Max"))
    f["fss_weekly_change"] = safe_float(row.get("FSS_Weekly_Change_Avg"))
    f["fss_articles"] = safe_int(row.get("FSS_Total_Articles"))
    f["fss_negative"] = safe_int(row.get("FSS_Negative_Articles"))
    f["fss_positive"] = safe_int(row.get("FSS_Positive_Articles"))

    # Market cap on the last trading day of the latest completed quarter
    # (publishable historical value, never today's snapshot). Prices dropped.
    f["market_cap"] = one(market_cap(df))
    f["market_cap_date"] = None if pd.isna(row.get("MarketCapDate")) else str(row.get("MarketCapDate"))

    return f


# =============================================================================
# MAIN
# =============================================================================

def parse_args():
    parser = argparse.ArgumentParser(description="Generate frontend model data")
    parser.add_argument(
        "--data-dir", type=Path, default=HISTORICAL_DATA_DIR,
        help=f"Historical quarterly CSV directory (default: {HISTORICAL_DATA_DIR})"
    )
    parser.add_argument(
        "--output-dir", type=Path, default=FRONTEND_DATA_DIR,
        help=f"Output directory for model_data.json (default: {FRONTEND_DATA_DIR})"
    )
    parser.add_argument(
        "--no-frontend-copy", action="store_true",
        help="Don't copy output to frontend data directory"
    )
    return parser.parse_args()


def main(data_dir=None, output_dir=None, no_frontend_copy=False):
    if data_dir is None:
        data_dir = HISTORICAL_DATA_DIR
    if output_dir is None:
        output_dir = FRONTEND_DATA_DIR

    print("=" * 70)
    print("  GENERATING FRONTEND DATA")
    print("=" * 70)

    quarters = discover_quarters(data_dir)
    print(f"  Discovered {len(quarters)} quarters: {quarters[0]} to {quarters[-1]}")

    all_data, raw_data = load_all_quarter_data(quarters, data_dir)

    # Step 1: Historical probabilities
    company_histories = generate_historical_probabilities(all_data, quarters)
    print(f"\n  Historical probabilities generated for {len(company_histories)} companies")

    # Step 2: Toggle states + SHAP for current quarter
    eligible, toggle_results, indicator_shap, base_value = generate_toggle_states_and_shap(all_data, quarters)
    print(f"  Toggle states computed for {len(eligible)} companies")

    # Step 2.5: Fit isotonic regression for expected distress base rates
    print("\nFitting isotonic regression for expected distress rates...")
    isotonic_model = build_isotonic_lookup(all_data, quarters)
    print("  Isotonic model fitted.")

    # Step 3: Build output JSON
    print("\nAssembling output...")

    print("  Running financial-sector model (walk-forward)...")
    fin_codes = sorted(FINANCIAL_CODES)
    fin_history, fin_latest, fin_flags = financial_model.run(raw_data, quarters, fin_codes)
    sector_by_code = build_sector_metrics(
        raw_data[quarters[-1]], fin_flags[quarters[-1]], fin_codes)
    print(f"  Financial model: {len(fin_latest)} scored, sector metrics for {len(sector_by_code)}")

    output = {}
    latest_q = quarters[-1]

    # Only currently listed companies are published; delisted companies are
    # used for training (survivorship fix) but not shown.
    status = raw_data[latest_q].get("ListingStatus")
    listed = set(raw_data[latest_q].index if status is None
                 else raw_data[latest_q].index[status.fillna("active") == "active"])
    has_any = all_data[latest_q].notna().any(axis=1) | all_data[latest_q].index.isin(FINANCIAL_CODES)
    # $5M market-cap floor for every published company (unknown market cap
    # stays in, shown as insufficient data)
    mcap_latest = market_cap(raw_data[latest_q])
    below_floor = set(mcap_latest.index[mcap_latest.notna() & (mcap_latest < MIN_MARKET_CAP)])
    all_companies_at_latest = [c for c in all_data[latest_q].index[has_any]
                               if c in listed and c not in below_floor]
    print(f"  Excluded below ${MIN_MARKET_CAP/1e6:.0f}M market cap: {len(below_floor & listed)}")
    print(f"  Total companies with any indicator data: {len(all_companies_at_latest)}")

    for company in all_companies_at_latest:
        z_current = all_data[latest_q].loc[company, "z_score"]
        has_z = not np.isnan(z_current) if isinstance(z_current, float) else z_current is not None
        in_distress = bool(z_current <= DISTRESS_THRESHOLD) if has_z else False
        is_eligible = company in eligible

        history = company_histories.get(company, [])

        projection = None
        if is_eligible and len(history) >= 2:
            projection = compute_cone_projection(history)

        shap_vals = indicator_shap.get(company, {})
        toggle_states = toggle_results.get(company, {})

        financials = build_financials(raw_data, quarters, company)

        ticker = ""
        if company in raw_data[latest_q].index:
            t = raw_data[latest_q].loc[company].get("Ticker")
            ticker = "" if t is None or pd.isna(t) else str(t)

        industry = financials.get("industry", "") if financials else ""
        sector_excluded = company in FINANCIAL_CODES
        sector_metrics = sector_by_code.get(company) if sector_excluded else None
        sector_model = fin_latest.get(company) if sector_excluded else None

        if sector_excluded:
            history = fin_history.get(company, [])
            projection = None
            toggle_states = {}
            shap_vals = {}

        acceleration_flag = False
        if len(history) >= 2:
            last_p = history[-1]["probability"]
            prev_p = history[-2]["probability"]
            if (last_p - prev_p) >= 0.10:
                acceleration_flag = True

        expected_distress_rate = None
        model_vs_expected = None
        if has_z and not in_distress:
            expected_distress_rate = round(float(isotonic_model.predict([float(z_current)])[0]), 6)
            if history:
                model_vs_expected = round(history[-1]["probability"] - expected_distress_rate, 6)

        prob_slope, prob_acceleration = compute_trend_metrics(history)

        company_entry = {
            "ticker": ticker,
            "company_name": financials.get("company", "") if financials else "",
            "industry": industry,
            "current_z_score": round(float(z_current), 4) if has_z else None,
            "in_distress": in_distress,
            "insufficient_data": not has_z,
            "sector_excluded": sector_excluded,
            "sector_model": sector_model,
            "sector_metrics": sector_metrics,
            "history": history,
            "projection": projection,
            "toggle_states": toggle_states,
            "financials": financials,
            "acceleration_flag": acceleration_flag,
            "expected_distress_rate": expected_distress_rate,
            "model_vs_expected": model_vs_expected,
            "prob_slope": prob_slope,
            "prob_acceleration": prob_acceleration,
        }

        if is_eligible and not sector_excluded:
            company_entry["shap"] = {
                "base": round(base_value, 4),
                **{k: round(v, 4) for k, v in shap_vals.items()},
            }
        else:
            company_entry["shap"] = None

        output[company] = company_entry

    taxonomy.add_taxonomy(output)   # sector + sub_sector for the Monitor filters

    ticker_index = {}
    for company, comp_data in output.items():
        if comp_data["ticker"]:
            ticker_index[comp_data["ticker"]] = company

    n_active = sum(1 for c in output.values() if not c["in_distress"] and not c["insufficient_data"])
    n_distressed = sum(1 for c in output.values() if c["in_distress"])
    n_insufficient = sum(1 for c in output.values() if c["insufficient_data"])
    n_sector = sum(1 for c in output.values() if c.get("sector_model"))

    print(f"  Active (model predictions): {n_active}")
    print(f"  In distress (history only): {n_distressed}")
    print(f"  Insufficient data: {n_insufficient}")
    print(f"  Total: {len(output)}")

    final_output = {
        "metadata": {
            "generated_at": pd.Timestamp.now().isoformat(),
            "quarters": quarters,
            "latest_quarter": latest_q,
            "model": "rf_gb_ensemble",
            "financial_model": "xgboost_rf_ensemble",
            "lookback": LOOKBACK,
            "indicators": INDICATORS,
            "indicator_order_for_toggle_key": INDICATOR_ORDER,
            "distress_threshold": DISTRESS_THRESHOLD,
            "n_companies": len(output),
            "n_financial_scored": n_sector,
            "n_active": n_active,
            "n_distressed": n_distressed,
            "n_insufficient": n_insufficient,
            "pipeline_version": "2.0",
        },
        "ticker_index": ticker_index,
        "companies": output,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "model_data.json"
    with open(output_path, "w") as f:
        json.dump(final_output, f)
    print(f"\n  Written to: {output_path}")
    print(f"  File size: {output_path.stat().st_size / 1024 / 1024:.1f} MB")

    if not no_frontend_copy and output_dir != FRONTEND_DATA_DIR and FRONTEND_DATA_DIR.exists():
        frontend_path = FRONTEND_DATA_DIR / "model_data.json"
        with open(frontend_path, "w") as f:
            json.dump(final_output, f)
        print(f"  Also written to: {frontend_path}")

    print("\n  Done.")
    return final_output


if __name__ == "__main__":
    args = parse_args()
    main(
        data_dir=args.data_dir,
        output_dir=args.output_dir,
        no_frontend_copy=args.no_frontend_copy,
    )
