"""Configuration: env var loading, paths, constants."""

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PIPELINE_DIR = Path(__file__).resolve().parent
CACHE_DIR = PIPELINE_DIR / "cache"
OUTPUT_DIR = PIPELINE_DIR / "output"
HISTORICAL_OUTPUT_DIR = OUTPUT_DIR / "historical"

LSEG_MODULE_PATH = str(PIPELINE_DIR / "lseg")  # vendored copy of lseg-bk-stats

FSS_CHUNK_SIZE = 1000
LSEG_BATCH_SIZE = 30
LSEG_API_DELAY = 1.0
DEFAULT_BATCH_SIZE = 500
DEFAULT_LOOKBACK_DAYS = 5
TAXONOMY_CACHE_MAX_AGE_DAYS = 7

# Orchestrator thresholds
COVERAGE_THRESHOLD = 0.80  # Trigger model-regen when this % of companies have fresh data
WEEKS_BEFORE_FORCE_REGEN = 6  # Force regen this many weeks after quarter boundary

# GCS paths (for cloud deployment)
GCS_BUCKET = os.environ.get("GCS_BUCKET", "dj-newsroom-stag-shared")
GCS_PREFIX = os.environ.get("GCS_PREFIX", "jon_leckie/bankruptcy_historical")
GCS_MODEL_STAGING = os.environ.get("GCS_MODEL_STAGING", "jon_leckie/model_data_staged.json")

# Email report configuration
# Set these in .env or Cloud Run env vars:
#   REPORT_RECIPIENT=you@example.com
#   SMTP_HOST=smtp.gmail.com
#   SMTP_PORT=587
#   SMTP_USER=sender@example.com
#   SMTP_PASSWORD=app-password


def load_env():
    """Load .env files: project root first, then local pipeline .env."""
    if load_dotenv is None:
        return
    load_dotenv(PROJECT_ROOT / ".env")
    local_env = PIPELINE_DIR / ".env"
    if local_env.exists():
        load_dotenv(local_env, override=True)


def get_fss_api_key() -> str:
    key = os.environ.get("FACTIVA_SENTIMENT_API_KEY")
    if not key:
        raise EnvironmentError("FACTIVA_SENTIMENT_API_KEY not set")
    return key


def get_lseg_credentials() -> dict:
    app_key = os.environ.get("LSEG_APP_KEY")
    username = os.environ.get("LSEG_USERNAME")
    password = os.environ.get("LSEG_PASSWORD")
    if not all([app_key, username, password]):
        raise EnvironmentError(
            "LSEG credentials not set. Need LSEG_APP_KEY, LSEG_USERNAME, LSEG_PASSWORD"
        )
    return {"app_key": app_key, "username": username, "password": password}
