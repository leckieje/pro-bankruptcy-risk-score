import pandas as pd
from model.rolling import complete_quarter_idx, as_of_index, as_of_counts


def test_partial_newest_quarter_is_not_complete():
    assert complete_quarter_idx([100] * 8 + [10]) == 7          # 10% reported -> previous quarter
    assert complete_quarter_idx([100] * 8 + [86]) == 8          # 86% >= 85% -> complete
    assert complete_quarter_idx([100] * 8 + [10, 12]) == 7      # two partial quarters in a row
    assert complete_quarter_idx([100] * 9) == 8                  # nothing partial: unchanged


def test_as_of_index_picks_latest_quarter_within_lag():
    known = pd.DataFrame(
        {"Q1": [True, True, True, True], "Q2": [True, True, False, False],
         "Q3": [True, False, False, False], "Q4": [True, False, False, False]},
        index=["current", "q3", "q2", "gone"])
    # newest quarter is index 3; 'q3' last reported Q1? -> only Q1/Q2 true, so with lag 2 it is Q2
    got = as_of_index(known, max_lag=2)
    assert got["current"] == 3
    assert got["q3"] == 1          # Q2, two behind
    assert "q2" not in got         # Q2 only, three behind -> stale
    assert as_of_index(known, max_lag=0) == {"current": 3}


def test_as_of_counts():
    c = as_of_counts([0, 0, 1, 2, 2, None])
    assert c == {"current": 2, "1_behind": 1, "2_plus_behind": 2, "no_recent_data": 1}


def test_patch_file_labels_an_old_file(tmp_path):
    import json
    from model.rolling import patch_file
    f = tmp_path / "m.json"
    f.write_text(json.dumps({"metadata": {"latest_quarter": "Q3_2026"}, "companies": {
        "a": {"insufficient_data": False}, "b": {"insufficient_data": True},
        "c": {"sector_excluded": True, "sector_metrics": {"status": "distressed"}},
        "d": {"sector_excluded": True, "sector_metrics": {"status": "unknown"}}}}))
    counts = patch_file(f)
    out = json.loads(f.read_text())
    assert counts == {"current": 2, "1_behind": 0, "2_plus_behind": 0, "no_recent_data": 2}
    assert out["companies"]["a"]["as_of_quarter"] == "Q3_2026" and out["companies"]["a"]["quarters_behind"] == 0
    assert out["companies"]["b"]["as_of_quarter"] is None
    assert out["metadata"]["max_lag_quarters"] == 0
