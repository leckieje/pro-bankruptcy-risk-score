"""Tests for validation.py (scored-count guard) and report.py (universe counts). Run from this folder:
   ../.venv/bin/python -m pytest test_pipeline_guards.py -q"""
import json
from pathlib import Path

from report import generate_change_report
from validation import validate_model_data, is_scored


def company(**kw):
    base = {"ticker": "T", "company_name": "C", "industry": "I", "current_z_score": 3.0, "in_distress": False,
            "insufficient_data": False, "history": [{"quarter": "Q3_2026", "probability": 0.1}] * 3,
            "toggle_states": {}, "financials": {"total_assets": 1.0}}
    base.update(kw)
    return base


def write(path, companies, **meta):
    m = {"generated_at": "2026-12-16", "quarters": ["Q3_2026"], "latest_quarter": "Q3_2026", "model": "m",
         "lookback": 6, "indicators": [], "distress_threshold": 1.81, "n_companies": len(companies)}
    m.update(meta)
    path.write_text(json.dumps({"metadata": m, "ticker_index": {}, "companies": companies}))
    return path


def universe(n_scored, n_insufficient):
    cs = {f"s{i}": company() for i in range(n_scored)}
    cs.update({f"i{i}": company(insufficient_data=True, current_z_score=None, financials={}) for i in range(n_insufficient)})
    return cs


def test_scored_drop_blocks_publish(tmp_path):
    prev = write(tmp_path / "prev.json", universe(100, 0))
    ok, issues = validate_model_data(write(tmp_path / "new.json", universe(90, 10)), prev)
    assert ok, issues                                        # 10% fewer scored: within 15%
    ok, issues = validate_model_data(write(tmp_path / "bad.json", universe(60, 40)), prev)
    assert not ok and any("Scored companies fell" in i for i in issues)


def test_finance_is_judged_by_the_sector_model():
    assert is_scored(company(sector_excluded=True, insufficient_data=True, sector_metrics={"status": "healthy"}))
    assert not is_scored(company(sector_excluded=True, sector_metrics={"status": "unknown"}))


def test_report_buckets_are_exclusive_and_show_as_of(tmp_path):
    cs = {
        "m1": company(), "m2": company(),
        "d1": company(in_distress=True),
        "n1": company(insufficient_data=True),
        "f_scored": company(sector_excluded=True, in_distress=True, sector_model={"probability": 0.1}, history=[{"probability": .1}]),
        "f_unscored": company(sector_excluded=True, insufficient_data=True, history=[]),
    }
    path = write(tmp_path / "m.json", cs, as_of_counts={"current": 4, "1_behind": 1, "2_plus_behind": 0, "no_recent_data": 1},
                 complete_quarter="Q3_2026")
    text = generate_change_report(path)
    assert "Total companies:    6" in text
    assert "Monitor (scored):   2" in text
    assert "Finance (sector):   2 (1 scored)" in text
    assert "In Distress:        1" in text and "Insufficient Data:  1" in text
    assert "One quarter behind:        1" in text and "Last complete quarter:     Q3_2026" in text
