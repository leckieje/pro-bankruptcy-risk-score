"""Configuration for Cloud Function deployment."""

from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent
CACHE_DIR = PIPELINE_DIR / "cache"

FSS_CHUNK_SIZE = 1000
LSEG_BATCH_SIZE = 30
LSEG_API_DELAY = 1.0
