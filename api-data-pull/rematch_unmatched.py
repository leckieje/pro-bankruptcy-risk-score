"""
rematch_unmatched.py — retry FSS→LSEG matching for cache entries that failed.

The original matching run left ~4,700 companies with match_method "none"
(including Apple, Microsoft, Walmart, Ford) — the LSEG lookups failed during
that run, not because the companies are unmatchable. This retries only those
entries with the ticker-based passes and the existing name-overlap
verification, and writes the results back into cache/match_cache.json.

The per-company name search is skipped by default (slow, ~1s per company, and
it verified few matches last time). Use --name-search to include it.

Usage:  python rematch_unmatched.py [--name-search] [--dry-run]
"""

import argparse
import json
import logging
import shutil
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lseg"))

from config import CACHE_DIR, load_env, get_lseg_credentials  # noqa: E402
from lseg_client import LSEGClient  # noqa: E402
import lseg_financials as lf  # noqa: E402

logger = logging.getLogger(__name__)
CACHE = CACHE_DIR / "match_cache.json"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name-search", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                        datefmt="%H:%M:%S")
    load_env()
    creds = get_lseg_credentials()

    cache = json.loads(CACHE.read_text(encoding="utf-8"))
    names = {c["_CompanyCode"]: c.get("CompanyName", "")
             for c in json.loads((CACHE_DIR / "fss_companies.json").read_text(encoding="utf-8"))}

    todo = {k: v for k, v in cache.items()
            if v.get("match_method") == "none" and isinstance(v.get("ticker"), str) and v["ticker"]}
    logger.info(f"{len(todo)} unmatched cache entries with a ticker")
    comps = [{"CompanyName-fss": names.get(v["fss_id"], ""), "Ticker": v["ticker"],
              "CompanyCode-fss": v["fss_id"]} for v in todo.values()]

    if not args.name_search:
        lf._search_by_name = lambda client, name: None

    with LSEGClient(app_key=creds["app_key"], username=creds["username"],
                    password=creds["password"], signon_control=True) as client:
        res = lf.match_companies(comps, client)

    fixed = 0
    for key, row in zip(todo, res.to_dict("records")):
        if row.get("lseg_ric"):
            cache[key] = row
            fixed += row.get("verified", False)
    logger.info(f"Newly verified matches: {fixed} / {len(todo)}")

    if args.dry_run:
        return
    backup = CACHE.with_name(f"match_cache_backup_{date.today().isoformat()}.json")
    if not backup.exists():
        shutil.copy2(CACHE, backup)
    CACHE.write_text(json.dumps(cache, default=str), encoding="utf-8")
    logger.info(f"Updated {CACHE} (backup: {backup.name})")


if __name__ == "__main__":
    main()
