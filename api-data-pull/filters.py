"""Filters for excluding ETFs, funds, and trusts from the company list."""

ETF_EXCLUSION_KEYWORDS = [
    "ETF", "Fund", "Trust", "Index", "iShares", "SPDR", "Vanguard",
    "ProShares", "Direxion", "WisdomTree", "Invesco",
]

ETF_EXCLUSION_INDUSTRIES = frozenset([
    "Exchange Traded Funds",
])


def exclude_etfs(companies: list[dict]) -> list[dict]:
    """Filter out ETFs, funds, and trusts from an FSS company list."""
    filtered = []
    for c in companies:
        name = c.get("CompanyName", "") or ""
        industry = c.get("IndustryDescriptor", "") or c.get("Industry", "") or ""

        if industry in ETF_EXCLUSION_INDUSTRIES:
            continue

        name_lower = name.lower()
        if any(kw.lower() in name_lower for kw in ETF_EXCLUSION_KEYWORDS):
            continue

        filtered.append(c)
    return filtered


def filter_active_listed_usa(companies: list[dict]) -> list[dict]:
    """Keep only Active, Listed, USA companies."""
    filtered = []
    for c in companies:
        list_status = (c.get("ListStatus") or "").strip()
        status = (c.get("Status") or "").strip()
        region = (c.get("Region") or "").strip().upper()

        if list_status != "L":
            continue
        if status != "A":
            continue
        if region not in ("USA", "UNITED STATES", "US"):
            continue

        filtered.append(c)
    return filtered
