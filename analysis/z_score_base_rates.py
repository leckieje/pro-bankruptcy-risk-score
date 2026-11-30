#!/usr/bin/env python3
"""
z_score_base_rates.py

Computes empirical distress base rates by Z-score bucket.
For each company-quarter where the company is healthy (Z > 1.81),
records whether it crossed into distress within 2 quarters.
Groups by Z-score bucket to establish what the Z-score alone predicts.

Usage:
    python analysis/z_score_base_rates.py
"""

import sys
import numpy as np
import pandas as pd
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from model.indicators import compute_z_score_capped

HIST_DIR = Path(__file__).parent.parent / "api-data-pull" / "output" / "historical"
DISTRESS_THRESHOLD = 1.81

QUARTERS = [
    "Q4_2019", "Q1_2020", "Q2_2020", "Q3_2020", "Q4_2020",
    "Q1_2021", "Q2_2021", "Q3_2021", "Q4_2021",
    "Q1_2022", "Q2_2022", "Q3_2022", "Q4_2022",
    "Q1_2023", "Q2_2023", "Q3_2023", "Q4_2023",
    "Q1_2024", "Q2_2024", "Q3_2024", "Q4_2024",
    "Q1_2025", "Q2_2025", "Q3_2025", "Q4_2025", "Q1_2026",
]

# Fixed buckets
FIXED_BUCKETS = [
    (1.81, 2.5,  "1.81–2.5  (low safe)"),
    (2.5,  3.5,  "2.5–3.5"),
    (3.5,  5.0,  "3.5–5.0"),
    (5.0,  8.0,  "5.0–8.0"),
    (8.0,  15.0, "8.0–15.0"),
    (15.0, 999,  "15.0+     (very high)"),
]


def load_data():
    data = {}
    for q in QUARTERS:
        p = HIST_DIR / f"{q}.csv"
        if p.exists():
            df = pd.read_csv(p)
            df.index = df["CompanyCode"]
            data[q] = df
    return data


def build_observations(data):
    """For each healthy company-quarter, record Z-score and whether it crossed into distress."""
    rows = []
    for i, q in enumerate(QUARTERS[:-2]):
        df_obs  = data.get(q)
        df_fut1 = data.get(QUARTERS[i + 1])
        df_fut2 = data.get(QUARTERS[i + 2])
        if df_obs is None or df_fut1 is None or df_fut2 is None:
            continue

        z_obs  = compute_z_score_capped(df_obs)
        z_fut1 = compute_z_score_capped(df_fut1)
        z_fut2 = compute_z_score_capped(df_fut2)

        for code in z_obs.index:
            zo = z_obs.get(code, np.nan)
            if pd.isna(zo) or zo <= DISTRESS_THRESHOLD:
                continue
            zf1 = z_fut1.get(code, np.nan)
            zf2 = z_fut2.get(code, np.nan)
            crossed = (
                (not pd.isna(zf1) and zf1 <= DISTRESS_THRESHOLD) or
                (not pd.isna(zf2) and zf2 <= DISTRESS_THRESHOLD)
            )
            rows.append({"z_score": zo, "crossed": int(crossed), "quarter": q})

    return pd.DataFrame(rows)


def bucket_analysis(obs, buckets, label):
    print(f"\n{'='*65}")
    print(f"  {label}")
    print(f"{'='*65}")
    print(f"  {'Bucket':<22} {'Obs':>6} {'Distressed':>11} {'Base Rate':>10}  {'95% CI':>16}")
    print(f"  {'-'*22} {'-'*6} {'-'*11} {'-'*10}  {'-'*16}")

    for lo, hi, name in buckets:
        sub = obs[(obs.z_score >= lo) & (obs.z_score < hi)]
        n = len(sub)
        k = sub.crossed.sum()
        if n == 0:
            print(f"  {name:<22} {'—':>6}")
            continue
        rate = k / n
        # Wilson score interval for 95% CI
        z = 1.96
        denom = 1 + z**2 / n
        center = (rate + z**2 / (2 * n)) / denom
        margin = (z * np.sqrt(rate * (1 - rate) / n + z**2 / (4 * n**2))) / denom
        ci_lo = max(0, center - margin)
        ci_hi = min(1, center + margin)
        print(f"  {name:<22} {n:>6} {k:>11} {rate*100:>9.1f}%  [{ci_lo*100:.1f}%–{ci_hi*100:.1f}%]")

    total_n = len(obs)
    total_k = obs.crossed.sum()
    print(f"  {'─'*22} {'─'*6} {'─'*11} {'─'*10}")
    print(f"  {'TOTAL':<22} {total_n:>6} {total_k:>11} {total_k/total_n*100:>9.1f}%")


def percentile_buckets(obs, n_buckets=10):
    """Create buckets with roughly equal observation counts using percentiles."""
    percentiles = np.linspace(0, 100, n_buckets + 1)
    edges = np.percentile(obs.z_score, percentiles)
    # deduplicate edges
    edges = sorted(set(np.round(edges, 2)))
    buckets = []
    for i in range(len(edges) - 1):
        lo, hi = edges[i], edges[i + 1]
        name = f"{lo:.1f}–{hi:.1f}"
        buckets.append((lo, hi, name))
    return buckets


def main():
    print("Loading historical data...")
    data = load_data()
    print(f"Loaded {len(data)} quarters.")

    print("Building observations...")
    obs = build_observations(data)
    print(f"Total healthy company-quarter observations: {len(obs):,}")
    print(f"Total that crossed into distress:           {obs.crossed.sum():,}  ({obs.crossed.mean()*100:.1f}% overall)")

    # 1. Fixed intuitive buckets
    bucket_analysis(obs, FIXED_BUCKETS, "FIXED BUCKETS")

    # 2. Equal-count buckets (deciles) — gives tighter CIs throughout
    eq_buckets = percentile_buckets(obs, n_buckets=10)
    bucket_analysis(obs, eq_buckets, "EQUAL-COUNT BUCKETS (deciles — ~same n per bucket)")

    # 3. Fine-grained fixed buckets in the 1.81–10 range where most action is
    fine_buckets = [
        (1.81, 2.2,  "1.81–2.2"),
        (2.2,  2.6,  "2.2–2.6"),
        (2.6,  3.0,  "2.6–3.0"),
        (3.0,  3.5,  "3.0–3.5"),
        (3.5,  4.5,  "3.5–4.5"),
        (4.5,  6.0,  "4.5–6.0"),
        (6.0,  8.0,  "6.0–8.0"),
        (8.0,  12.0, "8.0–12.0"),
        (12.0, 999,  "12.0+"),
    ]
    bucket_analysis(obs, fine_buckets, "FINE-GRAINED BUCKETS (1.81–10 focused)")

    # 4. Show Z-score distribution so we understand where mass sits
    print("\n\nZ-SCORE DISTRIBUTION (healthy observations)")
    print(obs.z_score.describe(percentiles=[.1,.25,.5,.75,.9,.95,.99]).round(2).to_string())


if __name__ == "__main__":
    main()
