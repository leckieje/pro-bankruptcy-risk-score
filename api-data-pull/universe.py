"""
Universe registry — tracks the full set of companies ever observed,
detects departures (delisted, bankrupt, acquired), and prevents survivorship bias.

The registry is a JSON file at cache/universe_registry.json that persists
across pipeline runs.
"""

import json
import logging
import time
from pathlib import Path
from datetime import date

from config import CACHE_DIR

logger = logging.getLogger(__name__)

REGISTRY_PATH = CACHE_DIR / "universe_registry.json"

KNOWN_DEAD_RICS = {
    "FSRNQ.PK": {"name": "First Republic Bank", "reason": "bankrupt", "date": "2023-05-01"},
    "WEWKQ.PK": {"name": "WeWork", "reason": "bankrupt", "date": "2023-11-06"},
    "CANOQ.PK": {"name": "Cano Health", "reason": "bankrupt", "date": "2024-02-04"},
    "EXPRQ.PK": {"name": "Express Inc", "reason": "bankrupt", "date": "2024-04-22"},
    "DNMRQ.PK": {"name": "Danimer Scientific", "reason": "bankrupt", "date": "2024-10-15"},
    "VIEWQ.PK": {"name": "View Inc", "reason": "bankrupt", "date": "2024-03-18"},
    "YELLQ.PK": {"name": "Yellow Corp", "reason": "bankrupt", "date": "2023-08-06"},
    "IRBTQ.PK": {"name": "iRobot", "reason": "liquidated", "date": "2025-01-06"},
    "BGXXQ.PK": {"name": "BioAtla", "reason": "dissolved", "date": "2024-06-01"},
}


def load_registry() -> dict:
    """Load existing registry or create empty one."""
    if REGISTRY_PATH.exists():
        with open(REGISTRY_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "schema_version": 1,
        "last_snapshot": None,
        "companies": {},
    }


def save_registry(registry: dict):
    """Write registry to disk."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(REGISTRY_PATH, "w", encoding="utf-8") as f:
        json.dump(registry, f, indent=2)
    logger.info(f"Registry saved: {len(registry['companies'])} companies")


def _current_quarter_label() -> str:
    """Get the current quarter label (e.g., 'Q3_2026')."""
    today = date.today()
    q = (today.month - 1) // 3 + 1
    return f"Q{q}_{today.year}"


def snapshot_universe(taxonomy_companies: list[dict], registry: dict = None) -> dict:
    """
    Compare current FSS taxonomy against the registry.
    Marks newly-missing companies as departed.

    Args:
        taxonomy_companies: List of company dicts from FSS taxonomy
            (each has _CompanyCode, CompanyName, ExchangeTicker, etc.)
        registry: Existing registry dict (loads from disk if None)

    Returns:
        Updated registry dict (also saved to disk)
    """
    if registry is None:
        registry = load_registry()

    current_codes = set()
    quarter = _current_quarter_label()
    today_str = date.today().isoformat()

    for company in taxonomy_companies:
        code = company.get("_CompanyCode", "")
        if not code:
            continue
        current_codes.add(code)

        if code not in registry["companies"]:
            registry["companies"][code] = {
                "name": company.get("CompanyName", ""),
                "ticker": company.get("ExchangeTicker", ""),
                "ric": None,
                "industry": company.get("IndustryDescriptor", ""),
                "first_seen": quarter,
                "last_seen": quarter,
                "status": "active",
                "departure_reason": None,
                "departure_date": None,
            }
        else:
            entry = registry["companies"][code]
            entry["last_seen"] = quarter
            if entry["status"] == "departed":
                logger.info(f"Company returned: {entry['name']} ({code})")
                entry["status"] = "active"
                entry["departure_reason"] = None
                entry["departure_date"] = None

    departed_count = 0
    for code, entry in registry["companies"].items():
        if code not in current_codes and entry["status"] == "active":
            entry["status"] = "departed"
            entry["departure_date"] = today_str
            entry["departure_reason"] = "unknown"
            departed_count += 1
            logger.warning(
                f"Company departed: {entry['name']} ({entry['ticker']}) — "
                f"last seen {entry['last_seen']}"
            )

    registry["last_snapshot"] = today_str

    if departed_count > 0:
        logger.info(f"Detected {departed_count} new departures")

    save_registry(registry)
    return registry


def seed_known_dead(registry: dict = None) -> dict:
    """
    Add known bankrupt/delisted companies to the registry as departed.
    These are companies we know about from prior analysis.
    """
    if registry is None:
        registry = load_registry()

    for ric, info in KNOWN_DEAD_RICS.items():
        ticker = ric.split(".")[0].rstrip("Q")
        found = False
        for code, entry in registry["companies"].items():
            if entry.get("ric") == ric or entry.get("ticker") == ticker:
                entry["status"] = "departed"
                entry["departure_reason"] = info["reason"]
                entry["departure_date"] = info["date"]
                found = True
                break

        if not found:
            synthetic_code = f"DEAD_{ticker}"
            registry["companies"][synthetic_code] = {
                "name": info["name"],
                "ticker": ticker,
                "ric": ric,
                "industry": "",
                "first_seen": "Q4_2019",
                "last_seen": info["date"][:7].replace("-", "_"),
                "status": "departed",
                "departure_reason": info["reason"],
                "departure_date": info["date"],
            }

    save_registry(registry)
    return registry


def classify_departure(ric: str, lseg_client) -> str:
    """
    Query LSEG to determine why a company departed.

    Returns one of: 'bankrupt', 'delisted', 'acquired', 'merged', 'privatized', 'unknown'
    """
    try:
        result = lseg_client.get_data(
            [ric],
            fields=["TR.InstrumentIsActive", "TR.InactiveDate", "TR.InactiveReason"],
        )
        if result is not None and len(result) > 0:
            row = result.iloc[0]
            reason = str(row.get("Inactive Reason", "")).lower()
            if "bankrupt" in reason or "liquidat" in reason:
                return "bankrupt"
            elif "acqui" in reason or "merg" in reason:
                return "acquired"
            elif "delist" in reason:
                return "delisted"
            elif "privat" in reason:
                return "privatized"
            return "delisted"
    except Exception as e:
        logger.debug(f"Could not classify {ric}: {e}")

    return "unknown"


def get_departed_since(registry: dict, quarter: str) -> list[dict]:
    """
    Return companies that departed on or after the given quarter.

    Args:
        registry: Registry dict
        quarter: Quarter label (e.g., 'Q1_2026')

    Returns:
        List of dicts with company info + departure details
    """
    departed = []
    for code, entry in registry["companies"].items():
        if entry["status"] != "departed":
            continue
        if entry.get("last_seen", "") >= quarter:
            departed.append({
                "code": code,
                **entry,
            })
    return departed


def get_stats(registry: dict = None) -> dict:
    """Return summary statistics about the registry."""
    if registry is None:
        registry = load_registry()

    companies = registry["companies"]
    active = sum(1 for c in companies.values() if c["status"] == "active")
    departed = sum(1 for c in companies.values() if c["status"] == "departed")

    reasons = {}
    for c in companies.values():
        if c["status"] == "departed":
            r = c.get("departure_reason", "unknown")
            reasons[r] = reasons.get(r, 0) + 1

    return {
        "total": len(companies),
        "active": active,
        "departed": departed,
        "departure_reasons": reasons,
        "last_snapshot": registry.get("last_snapshot"),
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    registry = load_registry()
    registry = seed_known_dead(registry)
    stats = get_stats(registry)
    print(f"Registry: {stats['total']} total, {stats['active']} active, {stats['departed']} departed")
    print(f"Departure reasons: {stats['departure_reasons']}")
