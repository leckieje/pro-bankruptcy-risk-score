"""Website on Hatch: serves the built frontend and the latest model_data.json.

Same pattern as ~/Documents/sandbox/cyberindex-v2 (app wsjpro-cyberindex). Hatch puts its Okta login (people) or
API key (the Cloud Run job) in front of every request. The monthly Cloud Run `model-regen` job sends the new file
to POST /api/model_data; because every signed-in colleague gets past Hatch's login, the upload also needs this
site's own token (SITE_PUSH_TOKEN, header X-Site-Token). Without a valid token the route answers 404.

Files:
  DIST_DIR/                    built frontend (npm run build with VITE_RUNTIME_DATA=1 VITE_BASE=/)
  DATA_DIR/model_data.json     latest published file (Hatch volume)
  DATA_DIR/model_data_previous.json   the one before (rollback)
  DATA_DIR/status_log.jsonl    one line per publish (pipeline push) and per download (people / the
                               engineers' machine key); the Data status page reads it via /api/status

Run: python app.py   (PORT, default 8080)
"""
import gzip
import hmac
import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, Response, abort, jsonify, request, send_file, send_from_directory

HERE = Path(__file__).resolve().parent
DIST_DIR = Path(os.environ.get("DIST_DIR", HERE / "dist")).resolve()
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data")).resolve()
DATA_FILE, PREV_FILE = "model_data.json", "model_data_previous.json"
STATUS_LOG = "status_log.jsonl"
MAX_LOG_LINES = 2000          # trimmed to the newest half when exceeded
DICTIONARY = "data_dictionary.md"   # shipped in DIST_DIR/data
MAX_UPLOAD = 40 * 1024 * 1024   # the file is ~10 MB today
MIN_TOKEN_LEN = 32

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD
_lock = threading.Lock()
log = logging.getLogger("site")


@app.after_request
def security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    return resp


# ── pages ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    # Hatch's health check calls / every few seconds: keep it a plain file read
    return send_from_directory(DIST_DIR, "index.html", max_age=0)


@app.route("/assets/<path:name>")
def assets(name):
    return send_from_directory(DIST_DIR / "assets", name, max_age=86400)   # hashed names


@app.route("/data/<path:name>")
def static_data(name):
    return send_from_directory(DIST_DIR / "data", name, max_age=0)


@app.route("/model_data.json")
def model_data():
    if not (DATA_DIR / DATA_FILE).is_file():
        abort(503)
    return send_from_directory(DATA_DIR, DATA_FILE, max_age=0, mimetype="application/json")


# ── monthly upload (Cloud Run model-regen job) ───────────────────────────────

def push_allowed():
    want = os.environ.get("SITE_PUSH_TOKEN", "")
    got = request.headers.get("X-Site-Token", "")
    return len(want) >= MIN_TOKEN_LEN and hmac.compare_digest(got.encode(), want.encode())


def check_model_data(body: bytes) -> dict:
    """Refuse anything that is not a model_data.json; returns the parsed file."""
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise ValueError("not JSON")
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    if not isinstance(data.get("metadata"), dict):
        raise ValueError("missing metadata")
    companies = data.get("companies")
    if not isinstance(companies, dict) or not companies:
        raise ValueError("missing companies")
    return data


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log_event(event: dict):
    """Append one event to the status log. Only times and counts are stored, never who."""
    with _lock:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        path = DATA_DIR / STATUS_LOG
        with open(path, "a") as f:
            f.write(json.dumps(event) + "\n")
        lines = path.read_text().splitlines()
        if len(lines) > MAX_LOG_LINES:
            tmp = path.with_suffix(".tmp")
            tmp.write_text("\n".join(lines[-MAX_LOG_LINES // 2:]) + "\n")
            os.replace(tmp, path)


def _read_log():
    path = DATA_DIR / STATUS_LOG
    if not path.is_file():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


_summary_cache = {}


def _data_summary():
    """Headline facts about the live file (read from its metadata, cached by mtime)."""
    path = DATA_DIR / DATA_FILE
    if not path.is_file():
        return None
    st = path.stat()
    key = (st.st_mtime_ns, st.st_size)
    if _summary_cache.get("key") != key:
        meta = json.loads(path.read_bytes()).get("metadata", {})
        _summary_cache.update(key=key, value={
            "generated_at": meta.get("generated_at"),
            "latest_quarter": meta.get("latest_quarter"),
            "complete_quarter": meta.get("complete_quarter"),
            "max_lag_quarters": meta.get("max_lag_quarters"),
            "n_companies": meta.get("n_companies"),
            "as_of_counts": meta.get("as_of_counts"),
            "bytes": st.st_size,
        })
    return _summary_cache["value"]


@app.route("/api/model_data", methods=["POST"])
def upload_model_data():
    if not push_allowed():
        abort(404)
    body = request.get_data(cache=False)
    try:
        data = check_model_data(body)
    except ValueError as e:
        return jsonify({"error": str(e)}), 422
    with _lock:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        cur, prev, tmp = DATA_DIR / DATA_FILE, DATA_DIR / PREV_FILE, DATA_DIR / (DATA_FILE + ".tmp")
        tmp.write_bytes(body)
        if cur.exists():
            os.replace(cur, prev)          # keep the previous file for rollback
        os.replace(tmp, cur)
    n = len(data["companies"])
    meta = data["metadata"]
    _log_event({"event": "publish", "at": _now(), "generated_at": meta.get("generated_at"),
                "companies": n, "bytes": len(body), "latest_quarter": meta.get("latest_quarter"),
                "as_of_counts": meta.get("as_of_counts")})
    log.warning("model_data.json updated: %d companies", n)
    return jsonify({"ok": True, "companies": n,
                    "generated_at": data["metadata"].get("generated_at")})


# ── data status + download ───────────────────────────────────────────────────

@app.route("/api/status")
def status():
    """Data status page: last publish, last download, and the history of both. The two can
    differ (data published but nobody has downloaded it yet), hence two separate histories."""
    events = _read_log()
    pubs = [e for e in events if e.get("event") == "publish"]
    dls = [e for e in events if e.get("event") == "download"]
    summary = _data_summary()
    if not pubs and summary:   # file published before logging existed: seed from the file itself
        mtime = datetime.fromtimestamp((DATA_DIR / DATA_FILE).stat().st_mtime, timezone.utc)
        pubs = [{"event": "publish", "at": mtime.isoformat(timespec="seconds"), "seeded": True,
                 "generated_at": summary["generated_at"], "companies": summary["n_companies"],
                 "bytes": summary["bytes"], "latest_quarter": summary["latest_quarter"],
                 "as_of_counts": summary["as_of_counts"]}]
    resp = jsonify({
        "data": summary,
        "last_publish": pubs[-1] if pubs else None,
        "last_download": dls[-1] if dls else None,
        "publishes": pubs[-50:][::-1],
        "downloads": dls[-50:][::-1],
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/download/model_data")
def download_model_data():
    """The whole front-end data file. ?format=gz for gzip. The page itself reads /model_data.json
    on every load, so only this route counts as a download."""
    path = DATA_DIR / DATA_FILE
    if not path.is_file():
        abort(503)
    gz = request.args.get("format") == "gz"
    summary = _data_summary() or {}
    # the date comes from the file itself: keep only digits and dashes so it is safe in a header
    stamp = "".join(ch for ch in (summary.get("generated_at") or "")[:10] if ch.isdigit() or ch == "-") or "latest"
    name = f"model_data_{stamp}.json"
    via = "api-key" if request.headers.get("X-API-Key") else "browser"
    if gz:
        body = gzip.compress(path.read_bytes(), compresslevel=6)
        resp = Response(body, mimetype="application/gzip")
        resp.headers["Content-Disposition"] = f'attachment; filename="{name}.gz"'
    else:
        body = None
        resp = send_file(path, mimetype="application/json", as_attachment=True,
                         download_name=name, max_age=0)
    _log_event({"event": "download", "at": _now(), "via": via, "format": "gz" if gz else "json",
                "bytes": len(body) if body is not None else path.stat().st_size,
                "generated_at": summary.get("generated_at")})
    return resp


@app.route("/api/download/data_dictionary")
def download_dictionary():
    return send_from_directory(DIST_DIR / "data", DICTIONARY, as_attachment=True,
                               mimetype="text/markdown", max_age=0)


# ── single-page app: any other path gets the page ────────────────────────────

@app.errorhandler(404)
def not_found(e):
    if request.path.startswith(("/api/", "/assets/", "/data/")) or request.path.endswith(".json"):
        return jsonify({"error": "not found"}), 404
    return send_from_directory(DIST_DIR, "index.html", max_age=0)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    from waitress import serve
    serve(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), threads=8)
