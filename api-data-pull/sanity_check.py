"""
sanity_check.py — compare OUR ratio calculations with LSEG's own ratios.

LSEG-derived ratios (LSEG_* columns) are pulled only as a cross-check; they are
never published or used by the models. A large disagreement usually means an
input field changed meaning, a scaling problem, or a stale period.

This check only warns; it never blocks a run.

Usage:  python sanity_check.py [--quarters 2] [--data-dir output/historical]
"""

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from model.indicators import quick_ratio, current_ratio, working_capital, interest_coverage  # noqa: E402

from config import HISTORICAL_OUTPUT_DIR  # noqa: E402

logger = logging.getLogger(__name__)

# (label, our calc, LSEG column, relative tolerance, warn on disagreement)
# Interest Coverage is informational only: LSEG's figure is a single-quarter
# ratio with its own interest definition (e.g. includes captive-finance
# interest), ours is TTM EBITDA / TTM interest expense. Measured 2026-12-07:
# ~11% within 5% on TTM, ~48% on a single-quarter basis — definitional, not a bug.
CHECKS = [
    ("Quick Ratio", quick_ratio, "LSEG_QUICK_RATIO", 0.05, True),
    ("Current Ratio", current_ratio, "LSEG_CURRENT_RATIO", 0.05, True),
    ("Working Capital", working_capital, "LSEG_WORKING_CAP", 0.05, True),
    ("Interest Coverage", interest_coverage, "LSEG_INT_COVERAGE", 0.15, False),
    # EBIT = Operating Income, EBITDA = Op. Income + D&A (ours) vs LSEG's adjusted
    # figures. Measured 2026-12-08 on 300 companies: median diff ~1.5%, ~60% within 5%.
    ("EBIT (quarter)", lambda d: d.get("IQ_EBIT_Q"), "LSEG_EBIT", 0.05, False),
    ("EBITDA (quarter)", lambda d: d.get("IQ_EBITDA_Q"), "LSEG_EBITDA", 0.05, False),
    # NPL ratio (%): ours = FIN_NPL / FIN_GROSS_LOANS; LSEG's derived % uses the same inputs
    ("NPL Ratio %", lambda d: pd.to_numeric(d.get("FIN_NPL"), errors="coerce")
        / pd.to_numeric(d.get("FIN_GROSS_LOANS"), errors="coerce").where(lambda s: s > 0) * 100,
     "LSEG_NPL_PCT", 0.02, True),
]
MIN_AGREEMENT = 0.80   # warn if fewer than this share of companies agree


def compare(df: pd.DataFrame) -> list[dict]:
    out = []
    for label, fn, col, tol, warn in CHECKS:
        if col not in df.columns:
            continue
        ours = fn(df)
        theirs = pd.to_numeric(df[col], errors="coerce")
        both = ours.notna() & theirs.notna() & np.isfinite(ours) & np.isfinite(theirs)
        if both.sum() == 0:
            continue
        o, t = ours[both], theirs[both]
        rel = (o - t).abs() / t.abs().clip(lower=1e-9)
        agree = (rel <= tol) | ((o - t).abs() < 0.01)
        out.append({
            "metric": label,
            "warn": warn,
            "compared": int(both.sum()),
            "agree_share": round(float(agree.mean()), 3),
            "median_rel_diff": round(float(rel.median()), 4),
            "worst": df.loc[both[both].index[~agree.values]]
                       .assign(ours=o[~agree], lseg=t[~agree], rel=rel[~agree])
                       .sort_values("rel", ascending=False)
                       .head(5)[["Ticker", "ours", "lseg"]]
                       .round(3).to_dict("records"),
        })
    return out


def run(data_dir: Path = HISTORICAL_OUTPUT_DIR, n_quarters: int = 2) -> tuple[list[str], dict]:
    files = sorted(data_dir.glob("Q*_*.csv"), key=lambda p: (int(p.stem[3:]), int(p.stem[1])))
    warnings, report = [], {}
    for f in files[-n_quarters:]:
        res = compare(pd.read_csv(f, low_memory=False))
        report[f.stem] = res
        for r in res:
            if r["warn"] and r["agree_share"] < MIN_AGREEMENT:
                warnings.append(f"{f.stem} {r['metric']}: only {r['agree_share']:.0%} of "
                                f"{r['compared']} companies agree with LSEG")
    for w in warnings:
        logger.warning(w)
    return warnings, report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--quarters", type=int, default=2)
    ap.add_argument("--data-dir", type=Path, default=HISTORICAL_OUTPUT_DIR)
    a = ap.parse_args()
    warns, rep = run(a.data_dir, a.quarters)
    print(json.dumps(rep, indent=2, default=str))
    print("WARNINGS:" if warns else "All checks within tolerance.")
    for w in warns:
        print("  -", w)
