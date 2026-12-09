"""
Quarterly model monitoring: did the latest backtest stay within acceptable bounds?

Reads model/data/backtest_metrics.json (written by model.backtest) and checks:
  * fixed floors (the levels the public claims rely on)
  * drops versus the previous backtest (backtest_metrics_previous.json)

Returns a list of alerts; an empty list means everything is within bounds.
This only reports; it never blocks a run.

Usage:  python -m model.monitor
"""

import json

from .config import MODEL_DATA_DIR

# (label, path into the metrics json, minimum)  — floors
FLOORS = [
    ("Main AUC", ("main", "auc"), 0.85),
    ("Main grey-zone AUC", ("main_grey_zone", "auc"), 0.78),
    ("Financial AUC", ("financial", "auc"), 0.78),
]
# (label, path, maximum) — ceilings (leakage checks)
CEILINGS = [
    ("Main shuffled-label AUC", ("main_shuffled_labels", "auc"), 0.56),
    ("Financial shuffled-label AUC", ("financial_shuffled_labels", "auc"), 0.56),
]
GREY_ZONE_MARGIN = 0.04      # model must beat Z alone in the grey zone by at least this
CALIBRATION_TOLERANCE = 0.02  # |mean prediction - base rate|, main model
MAX_DROP = 0.02              # AUC drop vs previous backtest that triggers an alert
DROP_CHECKS = [("Main AUC", ("main", "auc")), ("Main grey-zone AUC", ("main_grey_zone", "auc")),
               ("Financial AUC", ("financial", "auc"))]


def _get(d, path):
    for k in path:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def check(cur, prev=None):
    alerts = []
    for label, path, lo in FLOORS:
        v = _get(cur, path)
        if v is None:
            alerts.append(f"{label}: missing from backtest output")
        elif v < lo:
            alerts.append(f"{label} {v:.3f} is below the floor {lo:.2f}")
    for label, path, hi in CEILINGS:
        v = _get(cur, path)
        if v is not None and v > hi:
            alerts.append(f"{label} {v:.3f} is above {hi:.2f}: possible outcome leakage")

    g, z = _get(cur, ("main_grey_zone", "auc")), _get(cur, ("baseline_z_only_grey_zone", "auc"))
    if g is not None and z is not None and g - z < GREY_ZONE_MARGIN:
        alerts.append(f"Grey zone: model {g:.3f} vs Z alone {z:.3f}, margin below {GREY_ZONE_MARGIN}")

    mp, br = _get(cur, ("main", "mean_pred")), _get(cur, ("main", "base_rate"))
    if mp is not None and br is not None and abs(mp - br) > CALIBRATION_TOLERANCE:
        alerts.append(f"Main calibration: mean prediction {mp:.3f} vs actual {br:.3f}")

    if prev:
        for label, path in DROP_CHECKS:
            a, b = _get(prev, path), _get(cur, path)
            if a is not None and b is not None and a - b > MAX_DROP:
                alerts.append(f"{label} fell {a - b:.3f} since the previous backtest ({a:.3f} -> {b:.3f})")
    return alerts


def run(data_dir=MODEL_DATA_DIR):
    cur_p, prev_p = data_dir / "backtest_metrics.json", data_dir / "backtest_metrics_previous.json"
    if not cur_p.exists():
        return ["No backtest_metrics.json: run python -m model.backtest"]
    prev = json.loads(prev_p.read_text()) if prev_p.exists() else None
    return check(json.loads(cur_p.read_text()), prev)


if __name__ == "__main__":
    alerts = run()
    print("ALERTS:" if alerts else "All monitored metrics within bounds.")
    for a in alerts:
        print("  -", a)
