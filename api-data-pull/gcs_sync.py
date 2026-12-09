"""
gcs_sync.py — keep pipeline state in GCS between Cloud Run job executions.

Each Cloud Run job runs in a fresh container, so the quarterly panel and the
files that compare one run with the next must live in GCS:

    gs://$GCS_BUCKET/$GCS_PANEL_PREFIX/historical/Q*_YYYY.csv   quarterly panel
    gs://$GCS_BUCKET/$GCS_PANEL_PREFIX/state/<file>             run-to-run state

Active only when GCS_SYNC=1 (set by cloud/deploy.sh). Locally every function is
a no-op, so the pipeline keeps using the local files.
"""

import logging
import os
from pathlib import Path

from config import HISTORICAL_OUTPUT_DIR, PROJECT_ROOT

logger = logging.getLogger(__name__)

BUCKET = os.environ.get("GCS_BUCKET", "dj-newsroom-stag-shared")
PREFIX = os.environ.get("GCS_PANEL_PREFIX", "jon_leckie/bankruptcy_panel")

# Files carried from one run to the next (local path -> name under state/)
STATE_FILES = {
    "model_data_previous.json": PROJECT_ROOT / "src" / "data" / "model_data_previous.json",
    "backtest_metrics.json": PROJECT_ROOT / "model" / "data" / "backtest_metrics.json",
    "backtest_metrics_previous.json": PROJECT_ROOT / "model" / "data" / "backtest_metrics_previous.json",
}


def enabled() -> bool:
    return os.environ.get("GCS_SYNC") == "1"


def _bucket():
    from google.cloud import storage
    return storage.Client().bucket(BUCKET)


def pull_panel(dest: Path = HISTORICAL_OUTPUT_DIR) -> int:
    """Download every panel quarter file. Returns the number downloaded."""
    if not enabled():
        return 0
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    for blob in _bucket().list_blobs(prefix=f"{PREFIX}/historical/"):
        name = blob.name.rsplit("/", 1)[-1]
        if name.startswith("Q") and name.endswith(".csv"):
            blob.download_to_filename(dest / name)
            n += 1
    logger.info(f"GCS: downloaded {n} panel files from gs://{BUCKET}/{PREFIX}/historical/")
    return n


def push_panel(src: Path = HISTORICAL_OUTPUT_DIR) -> int:
    """Upload every local panel quarter file (overwrites)."""
    if not enabled():
        return 0
    b = _bucket()
    files = sorted(src.glob("Q*_*.csv"))
    for f in files:
        b.blob(f"{PREFIX}/historical/{f.name}").upload_from_filename(f)
    logger.info(f"GCS: uploaded {len(files)} panel files to gs://{BUCKET}/{PREFIX}/historical/")
    return len(files)


def pull_state(names=None):
    if not enabled():
        return
    b = _bucket()
    for name in names or STATE_FILES:
        blob = b.blob(f"{PREFIX}/state/{name}")
        if blob.exists():
            STATE_FILES[name].parent.mkdir(parents=True, exist_ok=True)
            blob.download_to_filename(STATE_FILES[name])
            logger.info(f"GCS: restored {name}")


def push_state(names=None):
    if not enabled():
        return
    b = _bucket()
    for name in names or STATE_FILES:
        path = STATE_FILES[name]
        if path.exists():
            b.blob(f"{PREFIX}/state/{name}").upload_from_filename(path)
            logger.info(f"GCS: saved {name}")
