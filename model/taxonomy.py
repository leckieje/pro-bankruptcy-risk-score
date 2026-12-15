"""
Sector / SubSector for each company, from its industry descriptor.

The Monitor tab's filters group companies by Sector and SubSector. They used to come from a hand-built sheet
(src/data/sheet.csv, June 2026) that covered only 1,592 companies, so scored companies outside it never
appeared. This module gives every company a Sector and SubSector from `industry_taxonomy.json`:

  industries   industry descriptor -> [Sector, SubSector]   (968 + 2 added by hand, no conflicts)
  overrides    ticker -> [Sector, SubSector]                (the sheet's hand-set values, kept as they were)

Usage as a script (patches a published model_data.json in place; scores are not touched):
    python -m model.taxonomy src/data/model_data.json
"""

import json
import sys
from pathlib import Path

_FILE = Path(__file__).resolve().parent / "industry_taxonomy.json"
_DATA = None


def _load():
    global _DATA
    if _DATA is None:
        _DATA = json.loads(_FILE.read_text(encoding="utf-8"))
    return _DATA


def sector_for(industry, ticker=None):
    """(sector, sub_sector) for a company; ("Other", "Unclassified") when nothing matches."""
    d = _load()
    if ticker and ticker in d["overrides"]:
        s, sub = d["overrides"][ticker]
        return s, sub
    if industry and industry in d["industries"]:
        s, sub = d["industries"][industry]
        return s, sub
    return "Other", "Unclassified"


def add_taxonomy(companies):
    """Set `sector` and `sub_sector` on every company entry (dict of code -> entry). Returns the count set."""
    n = 0
    for entry in companies.values():
        industry = entry.get("industry") or (entry.get("financials") or {}).get("industry")
        entry["sector"], entry["sub_sector"] = sector_for(industry, entry.get("ticker"))
        n += 1
    return n


def main(path):
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    n = add_taxonomy(data["companies"])
    p.write_text(json.dumps(data), encoding="utf-8")   # same format as generate_frontend_data
    print(f"{n} companies updated in {p}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
