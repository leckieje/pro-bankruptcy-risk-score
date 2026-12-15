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
