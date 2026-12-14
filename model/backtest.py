"""
Honest out-of-sample backtest for both models.

Every score is produced by the same walk-forward used in production: the model
for quarter T is trained only on labels whose outcomes (T-1, T) were known at T.
Each score is then compared with what actually happened at T+1 / T+2.

Checks:
  1. Main model AUC / PR-AUC / Brier / calibration (fixed walk-forward)
  2. Old walk-forward (label gap 1) — shows how much the leak inflated AUC
  3. Shuffled training labels — must land near AUC 0.5
  4. Baselines: Z-Score alone (lower Z = riskier); logistic on Z level + Z trend
     (walk-forward); and both again inside the grey zone (1.81 < Z <= 3)
  5. Survivorship: train without delisted companies, score everyone
  6. Sentiment missingness: does "no FSS coverage" alone predict the label?
  7. Financial-sector model, same checks (1, 3, baseline ROA), with vs without sentiment

Usage:  python -m model.backtest [--quick]
Writes model/data/backtest_metrics.json
"""

import argparse
import json

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, average_precision_score, brier_score_loss

from . import generate_frontend_data as g
from . import financial_model as fm
from .config import HISTORICAL_DATA_DIR, MODEL_DATA_DIR, LOOKBACK


def _metrics(y, p):
    y, p = np.asarray(y), np.asarray(p)
    if len(set(y)) < 2:
        return {"n": int(len(y)), "positives": int(y.sum())}
    return {
        "n": int(len(y)),
        "positives": int(y.sum()),
        "base_rate": round(float(y.mean()), 4),
        "auc": round(float(roc_auc_score(y, p)), 4),
        "pr_auc": round(float(average_precision_score(y, p)), 4),
        "brier": round(float(brier_score_loss(y, np.clip(p, 0, 1))), 4),
        "mean_pred": round(float(np.mean(p)), 4),
    }


def _calibration(y, p, bins=(0, .05, .1, .2, .3, .5, 1.01)):
    df = pd.DataFrame({"y": y, "p": p})
    df["bin"] = pd.cut(df.p, bins, right=False)
    out = df.groupby("bin", observed=True).agg(n=("y", "size"), predicted=("p", "mean"), actual=("y", "mean"))
    return [{"bin": str(i), "n": int(r.n), "predicted": round(r.predicted, 4), "actual": round(r.actual, 4)}
            for i, r in out.iterrows()]


def _per_quarter_auc(df, cols):
    """Mean within-quarter AUC. Pooled AUC also penalizes calibration drift
    across quarters (a refitted logistic's intercept moves with the base rate);
    this isolates ranking skill within each quarter."""
    out = {}
    for c, sign in cols.items():
        a = [roc_auc_score(x.label, sign * x[c]) for _, x in df.groupby("obs_idx")
             if x.label.nunique() > 1 and x[c].notna().all()]
        out[c] = round(float(np.mean(a)), 4) if a else None
    return out


def _ece(y, p, bins=10):
    """Expected calibration error: weighted mean |predicted - actual| over score deciles."""
    df = pd.DataFrame({"y": y, "p": p})
    df["b"] = pd.qcut(df.p.rank(method="first"), bins, labels=False)
    g = df.groupby("b").agg(n=("y", "size"), p=("p", "mean"), y=("y", "mean"))
    return round(float((g.n * (g.p - g.y).abs()).sum() / g.n.sum()), 4)


def _tiers(y, p):
    y, p = np.asarray(y), np.asarray(p)
    out = {}
    for name, lo in (("warning", .30), ("alert_or_above", .15)):
        m = p >= lo
        out[name] = {"flagged": int(m.sum()),
                     "actual_rate": round(float(y[m].mean()), 4) if m.any() else None,
                     "share_of_distress_caught": round(float(y[m].sum() / max(y.sum(), 1)), 4)}
    return out


# Decision rule for the financial-model calibration, fixed BEFORE looking at results:
# use a calibrator only if, versus raw scores, it (1) lowers Brier, (2) lowers ECE,
# (3) costs no more than 0.005 AUC, and (4) lowers ECE in a majority of years.
# Prefer Platt over isotonic unless isotonic is better on both Brier and ECE.
CAL_MAX_AUC_LOSS = 0.005


def _choose_calibration(rows):
    raw = rows["none"]
    ok = {}
    for m in ("platt", "isotonic"):
        r = rows[m]
        checks = {
            "lower_brier": r["brier"] < raw["brier"],
            "lower_ece": r["ece"] < raw["ece"],
            "auc_loss_ok": raw["auc"] - r["auc"] <= CAL_MAX_AUC_LOSS,
            "ece_better_most_years": r["years_ece_better"] > r["years_total"] / 2,
        }
        r["checks"] = checks
        if all(checks.values()):
            ok[m] = r
    if not ok:
        return None, "no calibrator passed every check; raw scores kept"
    if "platt" in ok and "isotonic" in ok:
        iso, pl = ok["isotonic"], ok["platt"]
        if iso["brier"] < pl["brier"] and iso["ece"] < pl["ece"]:
            return "isotonic", "both passed; isotonic better on Brier and ECE"
        return "platt", "both passed; Platt preferred (smoother, fewer parameters)"
    m = next(iter(ok))
    return m, f"only {m} passed every check"


def financial_calibration_test(raw_hist, quarters, fl):
    """Raw vs Platt vs isotonic, all walk-forward. Returns (report, choice, reason)."""
    rows = {}
    for m in ("none", "platt", "isotonic"):
        h = raw_hist if m == "none" else fm.calibrate_history(raw_hist, fl, quarters, m)
        d = _join(h, fl, quarters)
        r = _metrics(d.label, d.p)
        r["ece"] = _ece(d.label, d.p)
        r["calibration"] = _calibration(d.label, d.p)
        r["tiers"] = _tiers(d.label, d.p)
        yrs = d.assign(year=[quarters[i].split("_")[1] for i in d.obs_idx])
        r["ece_by_year"] = {y: _ece(x.label, x.p, bins=5) for y, x in yrs.groupby("year") if x.label.sum() >= 5}
        rows[m] = r
    for m in ("platt", "isotonic"):
        yrs = [y for y in rows[m]["ece_by_year"] if y in rows["none"]["ece_by_year"]]
        rows[m]["years_total"] = len(yrs)
        rows[m]["years_ece_better"] = sum(rows[m]["ece_by_year"][y] < rows["none"]["ece_by_year"][y] for y in yrs)
    choice, reason = _choose_calibration(rows)
    return rows, choice, reason


def _z_trend_baseline(all_data, quarters, labels, eval_rows):
    """
    Skeptic's baseline: logistic regression on Z level + Z trend only, fitted
    walk-forward exactly like the model (quarter T uses labels observed <= T-2).
    Returns predictions aligned to eval_rows (CompanyCode, obs_idx).
    """
    cols = ["z_score_current", "z_score_slope"]

    def feats(rows):
        X = pd.DataFrame([g.engineer_features_for_company(all_data, quarters, c, i, g.INDICATORS)
                          for c, i in zip(rows.CompanyCode, rows.obs_idx)])
        X = X.reindex(columns=cols)
        # Z is heavily right-skewed (capped at 50): a linear logit on raw Z is
        # dominated by the tail and ranks worse than Z itself. Log the level
        # and compress the trend so the baseline is a fair (strong) one.
        X["z_score_current"] = np.log(X["z_score_current"].clip(0.1, 50))
        X["z_score_slope"] = np.arcsinh(X["z_score_slope"])
        return X

    X_lab = feats(labels)
    out = pd.Series(np.nan, index=eval_rows.index)
    for T, grp in eval_rows.groupby("obs_idx"):
        tr = (labels.obs_idx <= T - 2).values
        if tr.sum() == 0 or labels.label[tr].nunique() < 2:
            continue
        Xtr = X_lab[tr]
        med = Xtr.median()
        mu, sd = Xtr.fillna(med).mean(), Xtr.fillna(med).std().replace(0, 1)
        lr = LogisticRegression(max_iter=1000).fit((Xtr.fillna(med) - mu) / sd, labels.label[tr])
        Xte = (feats(grp).fillna(med) - mu) / sd
        out[grp.index] = lr.predict_proba(Xte)[:, 1]
    return out


def _join(history, labels, quarters):
    """history {code: [{quarter, probability}]} + labels(CompanyCode, idx, label) → frame."""
    qidx = {q: i for i, q in enumerate(quarters)}
    rows = [(c, qidx[h["quarter"]], h["probability"]) for c, hs in history.items() for h in hs]
    pred = pd.DataFrame(rows, columns=["CompanyCode", "obs_idx", "p"])
    return pred.merge(labels, on=["CompanyCode", "obs_idx"], how="inner")


def _by_year(df, quarters):
    df = df.assign(year=[quarters[i].split("_")[1] for i in df.obs_idx])
    return {y: _metrics(d.label, d.p) for y, d in df.groupby("year")}


def main(quick=False, financial_only=False, npl_label_test=False, no_sentiment_test=False):
    quarters = g.discover_quarters(HISTORICAL_DATA_DIR)
    all_data, raw_data = g.load_all_quarter_data(quarters, HISTORICAL_DATA_DIR)
    status = pd.concat([raw_data[q].get("ListingStatus", pd.Series(dtype=str)) for q in quarters])
    inactive = set(status[status == "inactive"].index)
    print(f"{len(quarters)} quarters, {len(inactive)} delisted companies in panel")

    results = {"quarters": [quarters[0], quarters[-1]], "n_delisted_companies": len(inactive)}

    # ---- main model ---------------------------------------------------------
    if npl_label_test:
        return run_npl_label_test(raw_data, quarters)
    if no_sentiment_test:
        return run_no_sentiment_test(all_data, quarters)
    if financial_only:
        prev = MODEL_DATA_DIR / "backtest_metrics.json"
        if prev.exists():
            results = {**json.loads(prev.read_text()), **results}
        return _financial(results, raw_data, quarters, quick)
    labels = g.generate_labels(all_data, quarters, LOOKBACK - 1, len(quarters)).rename(
        columns={"obs_quarter_idx": "obs_idx"})
    print(f"Main labels: {len(labels)} ({int(labels.label.sum())} positive)")

    hist = g.generate_historical_probabilities(all_data, quarters)
    df = _join(hist, labels, quarters)
    results["main"] = _metrics(df.label, df.p)
    results["main_calibration"] = _calibration(df.label, df.p)
    results["main_by_year"] = _by_year(df, quarters)
    results["main_delisted_only"] = _metrics(*df[df.CompanyCode.isin(inactive)][["label", "p"]].T.values)

    z = pd.DataFrame({q: all_data[q]["z_score"] for q in quarters})
    df["z"] = [z.at[c, quarters[i]] for c, i in zip(df.CompanyCode, df.obs_idx)]
    results["baseline_z_only"] = _metrics(df.label, -df.z)

    fss = pd.DataFrame({q: all_data[q]["fss_score"] for q in quarters})
    df["no_fss"] = [float(pd.isna(fss.at[c, quarters[i]])) for c, i in zip(df.CompanyCode, df.obs_idx)]
    results["sentiment_missing_only"] = _metrics(df.label, df.no_fss)
    df["p_ztrend"] = _z_trend_baseline(all_data, quarters, labels, df)
    ok = df.p_ztrend.notna()
    results["baseline_z_level_trend_logistic"] = _metrics(df.label[ok], df.p_ztrend[ok])

    # Grey zone (1.81 < Z <= 3): where the outcome is genuinely uncertain
    grey = (df.z > 1.81) & (df.z <= 3.0)
    results["main_grey_zone"] = _metrics(df.label[grey], df.p[grey])
    results["baseline_z_only_grey_zone"] = _metrics(df.label[grey], -df.z[grey])
    results["baseline_z_level_trend_grey_zone"] = _metrics(df.label[grey & ok], df.p_ztrend[grey & ok])
    cols = {"p": 1, "z": -1, "p_ztrend": 1}
    results["per_quarter_mean_auc"] = _per_quarter_auc(df[ok], cols)
    results["per_quarter_mean_auc_grey_zone"] = _per_quarter_auc(df[grey & ok], cols)
    df.to_csv(MODEL_DATA_DIR / "backtest_predictions_main.csv", index=False)
    results["sentiment_missing_rate"] = {
        "active": round(float(df[~df.CompanyCode.isin(inactive)].no_fss.mean()), 3),
        "delisted": round(float(df[df.CompanyCode.isin(inactive)].no_fss.mean()), 3)
            if df.CompanyCode.isin(inactive).any() else None,
    }
    print("Main:", results["main"], "| Z-only:", results["baseline_z_only"])
    print("Z level+trend logistic:", results["baseline_z_level_trend_logistic"])
    print("Main grey zone:", results["main_grey_zone"], "| Z-only grey:", results["baseline_z_only_grey_zone"],
          "| Z level+trend grey:", results["baseline_z_level_trend_grey_zone"])

    if not quick:
        sh = _join(g.generate_historical_probabilities(all_data, quarters, shuffle_labels=True), labels, quarters)
        results["main_shuffled_labels"] = _metrics(sh.label, sh.p)
        print("Shuffled:", results["main_shuffled_labels"])

        if inactive:
            sv = _join(g.generate_historical_probabilities(all_data, quarters, train_exclude=inactive),
                       labels, quarters)
            results["main_trained_without_delisted"] = _metrics(sv.label, sv.p)
            results["main_trained_without_delisted__delisted_only"] = _metrics(
                *sv[sv.CompanyCode.isin(inactive)][["label", "p"]].T.values)
            print("No-delisted training:", results["main_trained_without_delisted"])

        # Old (leaky) walk-forward: labels observed at T-1 use the outcome at T+1
        orig = g.generate_labels

        def leaky(all_data_, quarters_, start, end):
            return orig(all_data_, quarters_, start, end + 1)
        g.generate_labels = leaky
        try:
            lk = _join(g.generate_historical_probabilities(all_data, quarters), labels, quarters)
        finally:
            g.generate_labels = orig
        results["main_old_leaky_walkforward"] = _metrics(lk.label, lk.p)
        print("Old leaky walk-forward:", results["main_old_leaky_walkforward"])

    return _financial(results, raw_data, quarters, quick)


def run_no_sentiment_test(all_data, quarters):
    """Main model with vs without sentiment: same labels, sentiment columns blanked in every quarter."""
    labels = g.generate_labels(all_data, quarters, LOOKBACK - 1, len(quarters)).rename(
        columns={"obs_quarter_idx": "obs_idx"})
    blank = {q: d.assign(**{c: np.nan for c in ("fss_score", "fss_weekly_change") if c in d.columns})
             for q, d in all_data.items()}
    res = {}
    z = pd.DataFrame({q: all_data[q]["z_score"] for q in quarters})
    for name, data in (("with_sentiment", all_data), ("without_sentiment", blank)):
        g._FEATURE_CACHE.clear()   # features are cached by (company, quarter, indicators), not by data
        df = _join(g.generate_historical_probabilities(data, quarters), labels, quarters)
        df["z"] = [z.at[c, quarters[i]] for c, i in zip(df.CompanyCode, df.obs_idx)]
        grey = (df.z > 1.81) & (df.z <= 3.0)
        res[name] = {"all": _metrics(df.label, df.p), "grey_zone": _metrics(df.label[grey], df.p[grey]),
                     "per_quarter_mean_auc": _per_quarter_auc(df, {"p": 1}),
                     "per_quarter_mean_auc_grey_zone": _per_quarter_auc(df[grey], {"p": 1})}
        print(name, json.dumps(res[name]))
    (MODEL_DATA_DIR / "no_sentiment_test.json").write_text(json.dumps(res, indent=2, default=str))
    return res


def run_npl_label_test(raw_data, quarters, threshold=0.03):
    """Financial model with vs without NPL in the bank distress label (BANK_NPL_THRESHOLD).
    Rule fixed before the run (tasks/todo.md): adopt only if the bank AUC on the CURRENT label
    does not drop by more than 0.005 and the bank positive rate stays within +/-50% of today's."""
    fin_codes = sorted(g.FINANCIAL_CODES)
    out = {"threshold": threshold}
    labels = {}
    for name, thr in (("current", None), ("with_npl", threshold)):
        fm.BANK_NPL_THRESHOLD = thr
        hist, _, flags = fm.run(raw_data, quarters, fin_codes, verbose=False, calibration=None)
        lab = fm.generate_labels(flags, quarters, LOOKBACK - 1, len(quarters))
        labels[name] = lab
        out[name] = {"hist": hist}
    fm.BANK_NPL_THRESHOLD = None
    panel = fm.build_metric_panel(raw_data, quarters, fin_codes)
    sector = {c: s for q in quarters for c, s in panel[q]["sector"].items()}
    res = {"threshold": threshold}
    for model in ("current", "with_npl"):
        for label in ("current", "with_npl"):
            d = _join(out[model]["hist"], labels[label], quarters)
            b = d[d.CompanyCode.map(sector).eq("bank")]
            res[f"model_{model}__label_{label}"] = {"all": _metrics(d.label, d.p), "banks": _metrics(b.label, b.p)}
    for label in ("current", "with_npl"):
        lab = labels[label]
        bl = lab[lab.CompanyCode.map(sector).eq("bank")]
        res[f"bank_labels_{label}"] = {"n": int(len(bl)), "positives": int(bl.label.sum()),
                                      "positive_rate": round(float(bl.label.mean()), 4) if len(bl) else None}
    cur = res["model_current__label_current"]["banks"]["auc"]
    new = res["model_with_npl__label_current"]["banks"]["auc"]
    r0, r1 = res["bank_labels_current"]["positive_rate"], res["bank_labels_with_npl"]["positive_rate"]
    ok_auc = cur is not None and new is not None and new >= cur - 0.005
    ok_rate = bool(r0) and r1 is not None and 0.5 <= r1 / r0 <= 1.5
    res["decision"] = {"adopt": bool(ok_auc and ok_rate), "auc_ok": bool(ok_auc), "positive_rate_ok": bool(ok_rate)}
    print(json.dumps(res, indent=2, default=str))
    (MODEL_DATA_DIR / "npl_label_test.json").write_text(json.dumps(res, indent=2, default=str))
    return res


def _financial(results, raw_data, quarters, quick):
    fin_codes = sorted(g.FINANCIAL_CODES)
    raw_hist, _, flags = fm.run(raw_data, quarters, fin_codes, verbose=False, calibration=None)
    fl = fm.generate_labels(flags, quarters, LOOKBACK - 1, len(quarters))
    fh = fm.calibrate_history(raw_hist, fl, quarters, fm.CALIBRATION)   # as configured

    cal_rows, choice, reason = financial_calibration_test(raw_hist, quarters, fl)
    results["financial_calibration_test"] = {
        "rule": "use only if lower Brier, lower ECE, AUC loss <= 0.005, ECE better in most years; "
                "prefer Platt unless isotonic better on Brier and ECE",
        "configured": fm.CALIBRATION, "recommended": choice, "reason": reason, "methods": cal_rows}
    for m, r in cal_rows.items():
        print(f"Financial calibration {m}: AUC {r['auc']} Brier {r['brier']} ECE {r['ece']} "
              f"mean_pred {r['mean_pred']} | warning tier {r['tiers']['warning']}")
    print(f"Financial calibration recommendation: {choice} ({reason}); configured: {fm.CALIBRATION}")

    fdf = _join(fh, fl, quarters)
    results["financial"] = _metrics(fdf.label, fdf.p)
    results["financial_calibration"] = _calibration(fdf.label, fdf.p)
    results["financial_by_year"] = _by_year(fdf, quarters)
    fdf.to_csv(MODEL_DATA_DIR / "backtest_predictions_financial.csv", index=False)
    panel = fm.build_metric_panel(raw_data, quarters, fin_codes)
    fdf["roa"] = [panel[quarters[i]]["roa"].get(c, np.nan) for c, i in zip(fdf.CompanyCode, fdf.obs_idx)]
    ok = fdf.roa.notna()
    results["financial_baseline_roa_only"] = _metrics(fdf.label[ok], -fdf.roa[ok])
    print("Financial:", results["financial"], "| ROA-only:", results["financial_baseline_roa_only"])
    fn, _, _ = fm.run(raw_data, quarters, fin_codes, verbose=False, use_fss=False)
    fnd = _join(fn, fl, quarters)
    results["financial_without_sentiment"] = _metrics(fnd.label, fnd.p)
    print("Financial without sentiment:", results["financial_without_sentiment"])
    if not quick:
        fs, _, _ = fm.run(raw_data, quarters, fin_codes, shuffle_labels=True, verbose=False)
        fsd = _join(fs, fl, quarters)
        results["financial_shuffled_labels"] = _metrics(fsd.label, fsd.p)
        print("Financial shuffled:", results["financial_shuffled_labels"])

    out = MODEL_DATA_DIR / "backtest_metrics.json"
    if out.exists():   # keep the previous run for model.monitor's drop checks
        out.replace(MODEL_DATA_DIR / "backtest_metrics_previous.json")
    out.write_text(json.dumps(results, indent=2, default=str))
    print(f"\nWrote {out}")
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="skip shuffled / survivorship / leak reruns")
    ap.add_argument("--financial-only", action="store_true", help="only the financial-model section")
    ap.add_argument("--npl-label-test", action="store_true", help="only the NPL-in-bank-label comparison")
    ap.add_argument("--no-sentiment-test", action="store_true", help="only the main model with vs without sentiment")
    main(**vars(ap.parse_args()))
