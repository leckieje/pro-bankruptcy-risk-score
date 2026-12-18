"""Every field in the published file must be documented in public/data/data_dictionary.md."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "public/data/data_dictionary.md").read_text()
DATA = json.loads((ROOT / "src/data/model_data.json").read_text())


def missing(keys):
    return sorted(k for k in keys if f"`{k}`" not in DOC)


def test_metadata_and_top_level_documented():
    assert missing(DATA["metadata"].keys()) == []
    assert missing(DATA.keys()) == []


def test_company_fields_documented():
    keys, fin_keys, sm_keys, sm2_keys = set(), set(), set(), set()
    for c in DATA["companies"].values():
        keys |= set(c)
        fin_keys |= set(c.get("financials") or {})
        sm_keys |= set(c.get("sector_metrics") or {})
        sm2_keys |= set(c.get("sector_model") or {})
    assert missing(keys) == []
    assert missing(fin_keys) == []
    assert missing(sm_keys) == []
    assert missing(sm2_keys) == []
