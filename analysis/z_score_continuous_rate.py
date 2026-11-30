#!/usr/bin/env python3
"""
z_score_continuous_rate.py

Fits a continuous, monotone-decreasing expected distress rate as a function
of Z-score using isotonic regression (PAVA). Outputs a lookup table and
prints results at key Z-score levels.

Isotonic regression is appropriate here because:
- We expect distress rate to (mostly) decrease as Z-score rises
- We have very few events in the high-Z tail, so small buckets there
  would produce noisy estimates — isotonic regression pools adjacent
  bins automatically when the data doesn't support a step.
"""

import sys
import numpy as np
import pandas as pd
from pathlib import Path
from sklearn.isotonic import IsotonicRegression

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
            rows.append({"z_score": zo, "crossed": int(crossed)})
    return pd.DataFrame(rows)


def fit_isotonic(obs):
    # Bin into narrow 0.2-wide bins first to smooth noise before fitting
    obs = obs.copy()
    obs["bin"] = (obs.z_score // 0.2) * 0.2
    binned = obs.groupby("bin").agg(n=("crossed", "count"), k=("crossed", "sum")).reset_index()
    binned["raw_rate"] = binned.k / binned.n

    # Fit isotonic regression (decreasing) weighted by observation count
    ir = IsotonicRegression(increasing=False, out_of_bounds="clip")
    ir.fit(binned.bin, binned.raw_rate, sample_weight=binned.n)
    binned["smoothed_rate"] = ir.predict(binned.bin)

    return ir, binned


def main():
    print("Loading data...")
    data = load_data()
    obs = build_observations(data)
    print(f"Observations: {len(obs):,}  |  Distress events: {obs.crossed.sum():,}  |  Overall rate: {obs.crossed.mean()*100:.1f}%\n")

    ir, binned = fit_isotonic(obs)

    # Print lookup table at key Z-score levels
    key_z = [1.9, 2.0, 2.2, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 12.0, 15.0, 20.0]
    print(f"  {'Z-Score':>8}  {'Expected Rate':>14}  {'vs Overall Rate':>16}")
    print(f"  {'--------':>8}  {'-------------':>14}  {'---------------':>16}")
    overall = obs.crossed.mean()
    for z in key_z:
        rate = ir.predict([z])[0]
        mult = rate / overall if overall > 0 else 0
        print(f"  {z:>8.1f}  {rate*100:>13.1f}%  {mult:>14.1f}x baseline")

    # Show where the non-monotone bump is (high Z biotech effect)
    print("\n  Raw bin rates (0.2-wide) for Z 1.8–15 — shows where data is noisy:")
    print(f"  {'Bin':>8}  {'n':>6}  {'Raw%':>8}  {'Smoothed%':>10}")
    print(f"  {'---':>8}  {'---':>6}  {'----':>8}  {'---------':>10}")
    for _, row in binned[binned.bin <= 15].iterrows():
        print(f"  {row.bin:>8.1f}  {int(row.n):>6}  {row.raw_rate*100:>7.1f}%  {row.smoothed_rate*100:>9.1f}%")

    # Save lookup table for potential future use
    out_path = Path(__file__).parent / "z_score_base_rate_lookup.csv"
    lookup = pd.DataFrame({
        "z_score": key_z,
        "expected_distress_rate": [ir.predict([z])[0] for z in key_z],
    })
    lookup.to_csv(out_path, index=False)
    print(f"\nLookup table saved to {out_path}")


if __name__ == "__main__":
    main()
