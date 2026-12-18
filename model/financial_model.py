"""
Financial-sector distress model (banks, insurers, REITs, other financial).

Ported from bankruptcy-model-papers/run_forecast_financial.py with these fixes:
  * Uses the same calendar-quarter panel files as the main model (Q*_YYYY.csv),
    so every company's quarter t is the same calendar quarter. The old version
    used "quarter_offset" counted back from each company's latest report.
  * Inputs are reported Standard Financials items only (no broker estimates);
    every ratio is our own calculation.
  * Labels need both future quarters observed to count as "stayed healthy"
    (censoring fix), and the walk-forward trains only on labels whose outcome
    is known at the prediction quarter (obs <= T-2).

Calibration: optional walk-forward Platt / isotonic step (CALIBRATION); the
choice and the reason are recorded in the backtest output.

Sentiment: Factiva FSS score + weekly change (6-quarter window stats), masked
below FSS_MIN_ARTICLES like the main model. Set USE_FSS = False to drop.

Distress definitions (per quarter, our calcs):
  bank       ROA (quarterly NI / TA) < -0.5%  OR  LLP / gross loans > 0.5% (quarterly)
  insurance  NI / net premiums earned < 0 for 2 consecutive quarters
             (NI < 0 for 2 quarters if premiums are missing)
  reit       EBITDA / interest < 1.5x  AND  debt / assets > 65%
  other      ROA < -1% AND NI < 0
NPL and Combined Ratio are NOT used in the labels. NPL (FIN_NPL, TR.F.LoansNonPerfImpair) is
pulled and displayed; adding it to the bank label is to be tested in the next backtest.
Our Combined Ratio does not reconcile with reported values.
"""

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from xgboost import XGBClassifier

from .config import FSS_MIN_ARTICLES, MIN_MARKET_CAP
from .sector_distress import get_sector_type

LOOKBACK = 6
COST_RATIO = 1          # no class up-weighting: tested 2026-12-08, same AUC (0.818 vs 0.819),
                        # better calibration (Brier 0.037 vs 0.041; mean pred 4.9% vs 7.6%, base 4.2%)
SECTORS = ["bank", "insurance", "reit", "other_financial"]
USE_FSS = True          # Factiva sentiment features (same masking as the main model)
# Probability calibration (walk-forward, see calibrate_history): None, "platt" or
# "isotonic". Chosen from the backtest (model/backtest.py, financial_calibration_test).
# Tested 2026-12-08: neither passed the pre-set rule. Platt: AUC 0.801 vs 0.819 raw,
# calibration error 0.018 vs 0.014; isotonic worse on all measures. The
# overconfidence at high scores shifts from year to year, so a mapping learned
# from past years does not transfer. Re-test as history grows (2025-26 improved).
CALIBRATION = None
MIN_CAL_POSITIVES = 30  # below this many past positives, leave scores uncalibrated
# Optional NPL condition in the bank distress label: NPL / gross loans above this share.
# None = not used. Tested with `python -m model.backtest --npl-label-test` (see tasks/todo.md).
BANK_NPL_THRESHOLD = None


# -----------------------------------------------------------------------------
# Per-quarter metrics (all our own calculations)
# -----------------------------------------------------------------------------

def _c(df, name):
    return df[name] if name in df.columns else pd.Series(np.nan, index=df.index)


def _flow_q(df, base):
    """Quarterly flow; for semi-annual / annual filers use TTM / 4."""
    return _c(df, f"{base}_Q").fillna(_c(df, f"{base}_TTM") / 4)


def _pos(s):
    return s.where(s > 0)


def quarter_metrics(df):
    """Ratios for one quarter's financial-sector rows (index = CompanyCode)."""
    ta = _pos(_c(df, "IQ_TOTAL_ASSETS_Q"))
    te = _pos(_c(df, "IQ_TOTAL_EQUITY_Q"))
    tl = _c(df, "IQ_TOTAL_LIAB_Q")
    td = _c(df, "IQ_TOTAL_DEBT_Q")
    ni = _flow_q(df, "IQ_NET_INC_PARENT")
    ie = _pos(_flow_q(df, "IQ_INT_EXP").abs())
    ebitda = _flow_q(df, "IQ_EBITDA")
    rev = _pos(_flow_q(df, "IQ_TOTAL_REV"))
    gl = _pos(_c(df, "FIN_GROSS_LOANS"))
    llp = _c(df, "FIN_LOAN_LOSS_PROV")
    nii = _c(df, "FIN_NET_INT_INCOME")
    dep = _pos(_c(df, "FIN_DEPOSITS"))
    npl = _c(df, "FIN_NPL")
    npe = _pos(_c(df, "FIN_NET_PREM_EARNED"))
    sector = df["Industry"].fillna("").map(get_sector_type)
    few = _c(df, "FSS_Total_Articles") < FSS_MIN_ARTICLES
    fss = _c(df, "FSS_Score_Avg").mask(few)
    fss_wk = _c(df, "FSS_Weekly_Change_Avg").mask(few).clip(-20, 20)

    int_cov = (ni + ie) / ie
    int_cov = int_cov.where(sector != "reit", ebitda / ie)
    int_cov = int_cov.where(sector != "bank", nii / ie)

    m = pd.DataFrame({
        "sector": sector,
        "roa": ni / ta,
        "leverage": td / ta,
        "equity_ratio": te / ta,
        "debt_equity": td / te,
        "ni_raw": ni,
        "interest_cov": int_cov,
        "debt_assets": td / ta,
        "llp_ratio": llp / gl,
        # same data-quality guard as the published NPL ratio (sector_distress.py)
        "npl_ratio": (npl / gl).where((gl <= ta) & (gl >= 0.10 * ta)),
        "nim": nii / ta,
        "loan_deposit": gl / dep,
        "efficiency": ie / _pos(nii),
        "deposit_ratio": dep / ta,
        "underwriting_margin": ni / npe,
        "premium_surplus": npe / te,
        "reserve_leverage": tl / npe,
        "debt_ebitda": td / _pos(ebitda * 4),
        "ebitda_margin": ebitda / rev,
        "debt_service": ebitda / (ie.fillna(0) + td.fillna(0) / 20).replace(0, np.nan),
        "log_assets": np.log(ta),
        "fss_score": fss,
        "fss_weekly_change": fss_wk,
    }, index=df.index)
    # Same $5M market-cap floor as the main model: below it (or unknown),
    # the company is neither labelled nor scored for that quarter.
    mcap = _c(df, "SP_MARKETCAP_Q").fillna(_c(df, "SP_MARKETCAP_Current"))
    m.loc[~(mcap >= MIN_MARKET_CAP), m.columns.drop("sector")] = np.nan
    return m.replace([np.inf, -np.inf], np.nan)


def build_metric_panel(raw_data, quarters, codes):
    """{quarter: metrics DataFrame} for the given financial company codes."""
    panel = {}
    for q in quarters:
        df = raw_data[q]
        df = df[df.index.isin(codes)]
        panel[q] = quarter_metrics(df)
    return panel


# -----------------------------------------------------------------------------
# Distress flags and labels
# -----------------------------------------------------------------------------

def distress_flags(panel, quarters):
    """DataFrame (company × quarter) of True / False / NaN (unknown)."""
    flags = {}
    prev_neg = None
    for q in quarters:
        m = panel[q]
        s = m["sector"]
        roa, ni = m["roa"], m["ni_raw"]

        bank = ((roa < -0.005) | (m["llp_ratio"] > 0.005))
        bank_known = roa.notna() | m["llp_ratio"].notna()
        if BANK_NPL_THRESHOLD is not None:
            bank = bank | (m["npl_ratio"] > BANK_NPL_THRESHOLD)
            bank_known = bank_known | m["npl_ratio"].notna()

        um = m["underwriting_margin"]
        neg_now = (um < 0).where(um.notna(), (ni < 0).where(ni.notna()))
        if prev_neg is None:
            ins = pd.Series(np.nan, index=m.index)
        else:
            p = prev_neg.reindex(m.index)
            ins = (neg_now.astype(float) * p.astype(float))   # NaN if either unknown
        prev_neg = neg_now

        reit = (m["interest_cov"] < 1.5) & (m["debt_assets"] > 0.65)
        reit_known = m["interest_cov"].notna() & m["debt_assets"].notna()

        other = (roa < -0.01) & (ni < 0)
        other_known = roa.notna()

        f = pd.Series(np.nan, index=m.index, dtype=float)
        f[(s == "bank") & bank_known] = bank[(s == "bank") & bank_known].astype(float)
        f[s == "insurance"] = ins[s == "insurance"]
        f[(s == "reit") & reit_known] = reit[(s == "reit") & reit_known].astype(float)
        f[(s == "other_financial") & other_known] = other[(s == "other_financial") & other_known].astype(float)
        flags[q] = f
    return pd.DataFrame(flags)


def generate_labels(flags, quarters, obs_start, obs_end):
    """Not distressed at t → 1 if distressed at t+1 or t+2; 0 only if both observed healthy."""
    rows = []
    for t in range(obs_start, min(obs_end + 1, len(quarters) - 2)):
        d0, d1, d2 = flags[quarters[t]], flags[quarters[t + 1]], flags[quarters[t + 2]]
        healthy = d0 == 0
        pos = healthy & ((d1 == 1) | (d2 == 1))
        neg = healthy & ~pos & (d1 == 0) & (d2 == 0)
        for code in flags.index[pos | neg]:
            rows.append((code, t, int(pos[code])))
    return pd.DataFrame(rows, columns=["CompanyCode", "obs_idx", "label"])


# -----------------------------------------------------------------------------
# Features
# -----------------------------------------------------------------------------

BASE_SERIES = ["roa", "leverage", "equity_ratio", "interest_cov", "debt_equity", "ni_raw"]
SECTOR_SERIES = {
    "bank": ["llp_ratio", "nim", "loan_deposit", "efficiency", "deposit_ratio"],
    "insurance": ["underwriting_margin", "premium_surplus", "reserve_leverage"],
    "reit": ["debt_ebitda", "ebitda_margin", "debt_service"],
    "other_financial": [],
}
FSS_SERIES = ["fss_score", "fss_weekly_change"]
ALL_SERIES = BASE_SERIES + sorted({c for v in SECTOR_SERIES.values() for c in v})


def _window_stats(arr):
    """arr: (n, LOOKBACK) newest first → dict of stat arrays."""
    with np.errstate(all="ignore"):
        valid = ~np.isnan(arr)
        cnt = valid.sum(1)
        out = {
            "current": arr[:, 0],
            "mean": np.nanmean(arr, 1),
            "min": np.nanmin(np.where(valid, arr, np.inf), 1),
            "max": np.nanmax(np.where(valid, arr, -np.inf), 1),
            "volatility": np.where(cnt > 1, np.nanstd(arr, 1), 0.0),
        }
        out["min"][cnt == 0] = np.nan
        out["max"][cnt == 0] = np.nan
        out["volatility"][cnt == 0] = np.nan
        # least-squares slope over x = 0..L-1 (newest first, as in the original)
        x = np.broadcast_to(np.arange(arr.shape[1], dtype=float), arr.shape)
        xm = np.nansum(np.where(valid, x, 0), 1) / np.maximum(cnt, 1)
        ym = out["mean"]
        num = np.nansum(np.where(valid, (x - xm[:, None]) * (arr - ym[:, None]), 0), 1)
        den = np.nansum(np.where(valid, (x - xm[:, None]) ** 2, 0), 1)
        slope = num / np.where(den > 0, den, np.nan)
        slope[cnt < 3] = np.nan
        out["slope"] = slope
    return out


def build_features(panel, quarters, codes, obs_idx, use_fss=None):
    """Feature frame for companies `codes` observed at quarter index obs_idx."""
    codes = pd.Index(codes)
    window = [quarters[obs_idx - k] for k in range(LOOKBACK) if obs_idx - k >= 0]
    cur = panel[quarters[obs_idx]].reindex(codes)
    sector = cur["sector"].fillna("other_financial")

    feats = {
        "sector_bank": (sector == "bank").astype(int).values,
        "sector_insurance": (sector == "insurance").astype(int).values,
        "sector_reit": (sector == "reit").astype(int).values,
    }
    series = {}
    use_fss = USE_FSS if use_fss is None else use_fss
    for name in ALL_SERIES + (FSS_SERIES if use_fss else []):
        arr = np.column_stack([panel[q][name].reindex(codes).values for q in window])
        if arr.shape[1] < LOOKBACK:
            arr = np.pad(arr, ((0, 0), (0, LOOKBACK - arr.shape[1])), constant_values=np.nan)
        # sector-specific series only count for that sector
        for sec, cols in SECTOR_SERIES.items():
            if name in cols:
                arr[(sector != sec).values] = np.nan
        series[name] = arr
        for stat, v in _window_stats(arr).items():
            feats[f"{name}_{stat}"] = v

    ni = series["ni_raw"]
    neg = np.nan_to_num(ni, nan=1.0) < 0
    feats["consecutive_neg_ni"] = np.argmin(np.column_stack([neg, np.zeros(len(codes), bool)]), 1)
    both = ~np.isnan(ni[:, :-1]) & ~np.isnan(ni[:, 1:])
    feats["ni_sign_changes"] = (both & ((ni[:, :-1] > 0) != (ni[:, 1:] > 0))).sum(1)
    feats["log_assets"] = cur["log_assets"].values
    feats["roa_x_leverage"] = feats["roa_current"] * feats["leverage_current"]
    feats["roa_slope_x_equity"] = feats["roa_slope"] * feats["equity_ratio_current"]
    feats["equity_erosion"] = feats["equity_ratio_slope"]
    llp_slope = feats["llp_ratio_slope"]
    feats["llp_accelerating"] = np.where(np.isnan(llp_slope), np.nan, (llp_slope > 0).astype(float))
    return pd.DataFrame(feats, index=codes)


def features_for_labels(panel, quarters, labels, use_fss=None):
    parts = []
    for t, grp in labels.groupby("obs_idx"):
        f = build_features(panel, quarters, grp["CompanyCode"].values, t, use_fss)
        f.index = grp.index
        parts.append(f)
    return pd.concat(parts).loc[labels.index]


# -----------------------------------------------------------------------------
# Model
# -----------------------------------------------------------------------------

def train_ensemble(X, y, cost_ratio=COST_RATIO):
    medians = X.median()
    Xf = X.fillna(medians)
    std = Xf.std()
    cols = std[std > 0].index
    Xf = Xf[cols]
    pos_weight = cost_ratio * ((y == 0).sum() / max((y == 1).sum(), 1))
    xgb = XGBClassifier(
        n_estimators=500, max_depth=5, learning_rate=0.03, subsample=0.8,
        colsample_bytree=0.8, scale_pos_weight=pos_weight, random_state=42,
        eval_metric="logloss", verbosity=0, n_jobs=-1,
    )
    xgb.fit(Xf, y)
    rf = RandomForestClassifier(
        n_estimators=200, max_depth=8, min_samples_leaf=10,
        class_weight={0: 1, 1: cost_ratio}, random_state=42, n_jobs=-1,
    )
    rf.fit(Xf, y)
    return xgb, rf, medians, cols


def predict_ensemble(model, X):
    xgb, rf, medians, cols = model
    Xf = X.fillna(medians).reindex(columns=cols, fill_value=0)
    return (xgb.predict_proba(Xf)[:, 1] + rf.predict_proba(Xf)[:, 1]) / 2


def _fit_calibrator(p, y, method):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    if method == "isotonic":
        ir = IsotonicRegression(y_min=0, y_max=1, out_of_bounds="clip").fit(p, y)
        return ir.predict
    if method == "platt":
        logit = np.log(p / (1 - p)).reshape(-1, 1)
        lr = LogisticRegression(C=1e6, max_iter=1000).fit(logit, y)
        return lambda q: lr.predict_proba(
            np.log(np.clip(q, 1e-4, 1 - 1e-4) / (1 - np.clip(q, 1e-4, 1 - 1e-4))).reshape(-1, 1))[:, 1]
    raise ValueError(method)


def calibrate_history(history, labels, quarters, method):
    """
    Walk-forward calibration of raw scores. The calibrator for quarter T is fitted
    only on earlier out-of-sample scores whose outcome was known at T
    (obs_idx <= T-2) — the same information rule as the model itself.
    Quarters with fewer than MIN_CAL_POSITIVES past positives stay raw.
    """
    if not method:
        return history
    qidx = {q: i for i, q in enumerate(quarters)}
    rows = [(c, qidx[h["quarter"]], h["probability"]) for c, hs in history.items() for h in hs]
    pred = pd.DataFrame(rows, columns=["CompanyCode", "obs_idx", "p"])
    past = pred.merge(labels, on=["CompanyCode", "obs_idx"], how="inner")
    out = pred.copy()
    for T in sorted(pred.obs_idx.unique()):
        tr = past[past.obs_idx <= T - 2]
        if tr.label.sum() < MIN_CAL_POSITIVES or tr.label.nunique() < 2:
            continue
        f = _fit_calibrator(tr.p.values, tr.label.values, method)
        m = out.obs_idx == T
        out.loc[m, "p"] = f(out.loc[m, "p"].values)
    cal = {}
    for c, t, p in out.itertuples(index=False):
        cal.setdefault(c, []).append({"quarter": quarters[t], "probability": round(float(p), 4)})
    return cal


def tier(p):
    return "Warning" if p >= 0.30 else "Alert" if p >= 0.15 else "Monitor"


def run(raw_data, quarters, codes, cost_ratio=COST_RATIO, shuffle_labels=False,
        train_exclude=None, verbose=True, use_fss=None, calibration="default",
        complete_idx=None):
    """
    Walk-forward history + each company's most recent score.

    complete_idx: newest quarter with enough companies reporting (model/rolling.py).
    Training labels never reach past it; later (partial) quarters are scored by the
    model trained at complete_idx. None (default) = original behaviour.

    Returns (history, latest, flags):
      history  {code: [{"quarter", "probability"}, ...]}
      latest   {code: {"probability", "forecast_tier", "sector", "quarter"}} — the last
               quarter each company was scored (the newest quarter for current companies)
      flags    company × quarter distress flags (for the backtest)
    """
    panel = build_metric_panel(raw_data, quarters, codes)
    flags = distress_flags(panel, quarters)
    all_labels = generate_labels(flags, quarters, LOOKBACK - 1, len(quarters))
    if verbose:
        print(f"  [financial] {len(codes)} companies, {len(all_labels)} labels, "
              f"{int(all_labels['label'].sum())} positive")
    X_all = features_for_labels(panel, quarters, all_labels, use_fss) if len(all_labels) else None

    history, latest = {}, {}
    model_cache = {}   # train cutoff -> (model, n labels); partial quarters reuse the complete quarter's
    for T in range(LOOKBACK + 1, len(quarters)):
        train_end = T - 2 if complete_idx is None else min(T, complete_idx) - 2
        mask = all_labels["obs_idx"] <= train_end
        if train_exclude:
            mask &= ~all_labels["CompanyCode"].isin(train_exclude)
        y = all_labels.loc[mask, "label"].values
        if len(y) == 0 or len(set(y)) < 2:
            continue
        if shuffle_labels:
            y = np.random.default_rng(T).permutation(y)
            model = train_ensemble(X_all[mask.values], y, cost_ratio)
        elif train_end in model_cache:
            model = model_cache[train_end]
        else:
            model = model_cache[train_end] = train_ensemble(X_all[mask.values], y, cost_ratio)

        f_now = flags[quarters[T]]
        eligible = f_now.index[f_now == 0]
        if len(eligible) == 0:
            continue
        probs = predict_ensemble(model, build_features(panel, quarters, eligible, T, use_fss))
        for code, p in zip(eligible, probs):
            history.setdefault(code, []).append(
                {"quarter": quarters[T], "probability": round(float(p), 4)})
        sec = panel[quarters[T]]["sector"]
        for code in eligible:
            latest[code] = {"sector": sec.get(code), "quarter": quarters[T]}
        if verbose:
            print(f"  [financial] {quarters[T]}: trained on {len(y)}, scored {len(eligible)}")

    calibration = CALIBRATION if calibration == "default" else calibration
    history = calibrate_history(history, all_labels, quarters, calibration)
    for code in latest:
        p = history[code][-1]["probability"]
        latest[code].update(probability=p, forecast_tier=tier(p))
    return history, latest, flags
