"""
Input drift check: does the latest quarter look like the data the model was trained on?

Compares the latest quarter's main-model inputs with the previous REFERENCE_QUARTERS
quarters (pooled), for non-financial companies:

  * PSI (population stability index) per indicator. Bins are reference deciles.
    < 0.10 stable, 0.10-0.25 moderate shift, > 0.25 large shift (warn)
  * Coverage per indicator: share of companies with a value. Warn if it falls by
    more than COVERAGE_DROP_PP percentage points (e.g. sentiment missing).
  * Universe size: warn if the company count moves more than UNIVERSE_CHANGE.

This only warns; it never blocks a run.

Usage:  python -m model.drift [--data-dir ...]
"""

import argparse
import json

import numpy as np
import pandas as pd

from .config import HISTORICAL_DATA_DIR, INDICATORS

REFERENCE_QUARTERS = 8
PSI_WARN = 0.25
COVERAGE_DROP_PP = 15
UNIVERSE_CHANGE = 0.15


def psi(ref, cur, bins=10):
    ref, cur = np.asarray(ref, float), np.asarray(cur, float)
    ref, cur = ref[np.isfinite(ref)], cur[np.isfinite(cur)]
    if len(ref) < 50 or len(cur) < 50:
        return None
    edges = np.unique(np.quantile(ref, np.linspace(0, 1, bins + 1)))
    if len(edges) < 3:
        return None
    edges[0], edges[-1] = -np.inf, np.inf
    r = np.histogram(ref, edges)[0] / len(ref)
    c = np.histogram(cur, edges)[0] / len(cur)
    r, c = np.clip(r, 1e-4, None), np.clip(c, 1e-4, None)
    return round(float(np.sum((c - r) * np.log(c / r))), 4)


def check(all_data, quarters, exclude_codes=()):
    """Returns (warnings, report) for the latest quarter vs the reference window."""
    latest = quarters[-1]
    ref_q = quarters[-1 - REFERENCE_QUARTERS:-1]

    def rows(q):
        df = all_data[q]
        return df[~df.index.isin(exclude_codes)]

    cur = rows(latest)
    ref = pd.concat([rows(q) for q in ref_q])
    ref_sizes = [len(rows(q)) for q in ref_q]

    report = {"latest_quarter": latest, "reference_quarters": [ref_q[0], ref_q[-1]],
              "universe": {"latest": len(cur), "reference_mean": round(float(np.mean(ref_sizes)), 1)},
              "indicators": {}}
    warnings = []

    size_change = len(cur) / max(np.mean(ref_sizes), 1) - 1
    report["universe"]["change"] = round(float(size_change), 3)
    if abs(size_change) > UNIVERSE_CHANGE:
        warnings.append(f"{latest}: universe {len(cur)} companies vs {np.mean(ref_sizes):.0f} "
                        f"reference ({size_change:+.0%})")

    for ind in INDICATORS:
        if ind not in cur.columns:
            continue
        cov_cur = float(cur[ind].notna().mean())
        cov_ref = float(ref[ind].notna().mean())
        p = psi(ref[ind], cur[ind])
        report["indicators"][ind] = {"psi": p, "coverage_latest": round(cov_cur, 3),
                                     "coverage_reference": round(cov_ref, 3)}
        if (cov_ref - cov_cur) * 100 > COVERAGE_DROP_PP:
            warnings.append(f"{latest}: {ind} coverage {cov_cur:.0%} vs {cov_ref:.0%} reference")
        if p is not None and p > PSI_WARN:
            warnings.append(f"{latest}: {ind} distribution shifted (PSI {p:.2f} > {PSI_WARN})")
    return warnings, report


def run(data_dir=HISTORICAL_DATA_DIR):
    from . import generate_frontend_data as g
    quarters = g.discover_quarters(data_dir)
    all_data, _ = g.load_all_quarter_data(quarters, data_dir)
    return check(all_data, quarters, exclude_codes=g.FINANCIAL_CODES)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(HISTORICAL_DATA_DIR))
    a = ap.parse_args()
    from pathlib import Path
    warns, rep = run(Path(a.data_dir))
    print(json.dumps(rep, indent=2))
    print("WARNINGS:" if warns else "No drift warnings.")
    for w in warns:
        print("  -", w)
