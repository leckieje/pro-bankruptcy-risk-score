"""Tests for site/app.py (no network). Run: .venv/bin/python -m pytest site/test_app.py -q"""
import importlib
import json
import sys
from pathlib import Path

import pytest

TOKEN = "t" * 40
GOOD = {"metadata": {"generated_at": "2026-12-14"}, "companies": {"A": {"ticker": "A"}}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>page</html>")
    (dist / "assets" / "x.js").write_text("js")
    monkeypatch.setenv("DIST_DIR", str(dist))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SITE_PUSH_TOKEN", TOKEN)
    sys.path.insert(0, str(Path(__file__).parent))
    app = importlib.reload(importlib.import_module("app"))
    c = app.app.test_client()
    c.data_dir = tmp_path / "data"
    return c


def post(c, body, token=TOKEN):
    h = {"X-Site-Token": token} if token is not None else {}
    return c.post("/api/model_data", data=body, headers=h)


def test_pages(client):
    assert client.get("/").status_code == 200
    assert client.get("/assets/x.js").status_code == 200
    assert client.get("/some/page").data == b"<html>page</html>"     # SPA fallback
    assert client.get("/").headers["X-Frame-Options"] == "DENY"


def test_no_data_yet(client):
    assert client.get("/model_data.json").status_code == 503


@pytest.mark.parametrize("token", [None, "", "wrong", TOKEN[:-1], TOKEN + "x"])
def test_bad_token_is_404(client, token):
    assert post(client, json.dumps(GOOD), token).status_code == 404
    assert not client.data_dir.exists()


def test_short_server_token_disables_upload(client, monkeypatch):
    monkeypatch.setenv("SITE_PUSH_TOKEN", "short")
    assert post(client, json.dumps(GOOD), "short").status_code == 404


@pytest.mark.parametrize("body", [b"not json", b"[]", b"{}", json.dumps({"metadata": {}}).encode(),
                                  json.dumps({"metadata": {}, "companies": {}}).encode(), b"\xff\xfe"])
def test_bad_body_refused(client, body):
    assert post(client, body).status_code == 422
    assert not (client.data_dir / "model_data.json").exists()


def test_oversize_refused(client):
    assert post(client, b" " * (41 * 1024 * 1024)).status_code == 413


def test_path_tricks(client):
    for p in ["/assets/../app.py", "/data/../../app.py", "/assets/%2e%2e/app.py"]:
        assert client.get(p).status_code in (404, 200) and b"import" not in client.get(p).data


def test_upload_and_rollback_copy(client):
    r = post(client, json.dumps(GOOD))
    assert r.status_code == 200 and r.json["companies"] == 1
    assert client.get("/model_data.json").json == GOOD
    second = {**GOOD, "companies": {"A": {}, "B": {}}}
    assert post(client, json.dumps(second)).json["companies"] == 2
    assert client.get("/model_data.json").json == second
    assert json.loads((client.data_dir / "model_data_previous.json").read_text()) == GOOD
    assert not (client.data_dir / "model_data.json.tmp").exists()


# ── data status + download ───────────────────────────────────────────────────

WITH_COUNTS = {"metadata": {"generated_at": "2026-12-16T12:14:50", "latest_quarter": "Q3_2026",
                            "n_companies": 2, "as_of_counts": {"current": 1, "1_behind": 1}},
               "companies": {"A": {}, "B": {}}}


def test_status_before_any_data(client):
    j = client.get("/api/status").json
    assert j["data"] is None and j["last_publish"] is None and j["last_download"] is None


def test_publish_is_logged_and_history_kept(client):
    post(client, json.dumps(WITH_COUNTS))
    post(client, json.dumps({**WITH_COUNTS, "metadata": {**WITH_COUNTS["metadata"], "generated_at": "2027-01-16"}}))
    j = client.get("/api/status").json
    assert [p["generated_at"] for p in j["publishes"]] == ["2027-01-16", "2026-12-16T12:14:50"]   # newest first
    assert j["last_publish"]["generated_at"] == "2027-01-16"
    assert j["last_publish"]["as_of_counts"] == {"current": 1, "1_behind": 1}
    assert j["last_download"] is None          # published but nobody has downloaded it: the two differ
    assert j["data"]["latest_quarter"] == "Q3_2026"


def test_seed_publish_when_file_predates_logging(client):
    client.data_dir.mkdir(parents=True)
    (client.data_dir / "model_data.json").write_text(json.dumps(WITH_COUNTS))
    j = client.get("/api/status").json
    assert j["last_publish"]["seeded"] is True and j["last_publish"]["companies"] == 2


def test_download_is_logged_and_page_view_is_not(client):
    post(client, json.dumps(WITH_COUNTS))
    client.get("/model_data.json")                       # the page loading its data
    assert client.get("/api/status").json["last_download"] is None
    r = client.get("/api/download/model_data")
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    assert json.loads(r.data) == WITH_COUNTS
    r2 = client.get("/api/download/model_data?format=gz", headers={"X-API-Key": "k"})
    import gzip
    assert json.loads(gzip.decompress(r2.data)) == WITH_COUNTS
    j = client.get("/api/status").json
    assert [d["via"] for d in j["downloads"]] == ["api-key", "browser"]
    assert j["last_download"]["format"] == "gz"
    assert set(j["last_download"]) == {"event", "at", "via", "format", "bytes", "generated_at"}   # no who


def test_download_without_data_is_503(client):
    assert client.get("/api/download/model_data").status_code == 503


def test_dictionary_download(client, tmp_path):
    (tmp_path / "dist" / "data").mkdir()
    (tmp_path / "dist" / "data" / "data_dictionary.md").write_text("# dict")
    r = client.get("/api/download/data_dictionary")
    assert r.status_code == 200 and r.data == b"# dict" and "attachment" in r.headers["Content-Disposition"]


def test_log_is_trimmed(client, monkeypatch):
    import app as site_app
    monkeypatch.setattr(site_app, "MAX_LOG_LINES", 10)
    for i in range(30):
        site_app._log_event({"event": "download", "at": str(i), "via": "browser"})
    lines = (client.data_dir / "status_log.jsonl").read_text().splitlines()
    assert len(lines) <= 10 and json.loads(lines[-1])["at"] == "29"


def test_download_filename_is_sanitized(client):
    evil = {**WITH_COUNTS, "metadata": {**WITH_COUNTS["metadata"], "generated_at": '2026"; x=1\r\n'}}
    post(client, json.dumps(evil))
    r = client.get("/api/download/model_data")
    import re
    assert re.fullmatch(r'attachment; filename="?model_data_[0-9-]+\.json"?', r.headers["Content-Disposition"])
