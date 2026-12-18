"""Rolling quarters: score each company on its own latest quarter ("as of").

New quarterly data arrives company by company over ~3 months, so the newest panel
quarter is only partly filled for a while. Two rules keep that from hurting the model:

* complete_quarter_idx: the newest quarter with enough companies reporting. Training
  labels never reach past it (a half-empty quarter would skew the labels), but the
  companies that have already reported are still scored on it.
* as_of_index: each company is scored on its latest quarter with data, at most
  MAX_LAG_QUARTERS behind the newest quarter; older than that it is "insufficient".

With every quarter complete and max_lag=0 this reproduces the single-latest-quarter
behaviour exactly.
"""
import numpy as np
import pandas as pd

MAX_LAG_QUARTERS = 2     # the model looks 2 quarters ahead, so older scores are stale
COMPLETE_SHARE = 0.85    # a quarter is complete at >= 85% of the median of the 4 before it
COMPLETE_WINDOW = 4


def complete_quarter_idx(coverage, share=COMPLETE_SHARE, window=COMPLETE_WINDOW):
    """Index of the newest quarter whose coverage >= share * median(coverage of the `window`
    quarters before it). Quarters with no earlier history count as complete."""
    cov = [float(c) for c in coverage]
    for i in range(len(cov) - 1, -1, -1):
        prev = cov[max(0, i - window):i]
        if not prev or cov[i] >= share * float(np.median(prev)):
            return i
    return len(cov) - 1


def as_of_index(known, max_lag=MAX_LAG_QUARTERS):
    """known: boolean DataFrame company x quarter (columns oldest -> newest), True when the
    company has usable data that quarter. Returns {company: column index} of its latest such
    quarter within `max_lag` of the newest column; companies with none are left out."""
    n = known.shape[1]
    lo = max(0, n - 1 - max_lag)
    window = known.iloc[:, lo:].values.astype(bool)
    out = {}
    for code, row in zip(known.index, window):
        hits = np.flatnonzero(row)
        if hits.size:
            out[code] = lo + int(hits[-1])
    return out


def as_of_counts(quarters_behind):
    """Summary for the data-status page. None = no data within the lag limit."""
    qb = pd.Series([np.nan if q is None else q for q in quarters_behind], dtype="float")
    return {
        "current": int((qb == 0).sum()),
        "1_behind": int((qb == 1).sum()),
        "2_plus_behind": int((qb >= 2).sum()),
        "no_recent_data": int(qb.isna().sum()),
    }


def patch_file(path):
    """Label a model_data.json generated before rolling quarters existed. Such a file was built with
    max_lag=0, so every company with data is on the newest quarter. Only adds fields:
    as_of_quarter / quarters_behind per company and as_of_counts / complete_quarter / max_lag_quarters
    in the metadata. Usage: python -m model.rolling <file>"""
    import json
    from pathlib import Path
    path = Path(path)
    data = json.loads(path.read_text())
    meta, companies = data["metadata"], data["companies"]
    latest = meta["latest_quarter"]
    for c in companies.values():
        if c.get("sector_excluded"):
            # finance: current when the sector model had a flag (healthy / distressed), not "unknown"
            current = (c.get("sector_metrics") or {}).get("status") in ("healthy", "distressed")
        else:
            current = not c.get("insufficient_data")
        c["as_of_quarter"] = latest if current else None
        c["quarters_behind"] = 0 if current else None
    meta["complete_quarter"] = latest
    meta["max_lag_quarters"] = 0
    meta["as_of_counts"] = as_of_counts([c["quarters_behind"] for c in companies.values()])
    path.write_text(json.dumps(data))
    return meta["as_of_counts"]


if __name__ == "__main__":
    import sys
    print(patch_file(sys.argv[1]))
