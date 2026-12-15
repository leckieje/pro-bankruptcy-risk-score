"""Website on Hatch: serves the built frontend and the latest model_data.json.

Same pattern as ~/Documents/sandbox/cyberindex-v2 (app wsjpro-cyberindex). Hatch puts its Okta login (people) or
API key (the Cloud Run job) in front of every request. The monthly Cloud Run `model-regen` job sends the new file
to POST /api/model_data; because every signed-in colleague gets past Hatch's login, the upload also needs this
site's own token (SITE_PUSH_TOKEN, header X-Site-Token). Without a valid token the route answers 404.

Files:
  DIST_DIR/                    built frontend (npm run build with VITE_RUNTIME_DATA=1 VITE_BASE=/)
  DATA_DIR/model_data.json     latest published file (Hatch volume)
  DATA_DIR/model_data_previous.json   the one before (rollback)

Run: python app.py   (PORT, default 8080)
"""
import hmac
import json
import logging
import os
import threading
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

HERE = Path(__file__).resolve().parent
DIST_DIR = Path(os.environ.get("DIST_DIR", HERE / "dist")).resolve()
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data")).resolve()
DATA_FILE, PREV_FILE = "model_data.json", "model_data_previous.json"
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
    log.warning("model_data.json updated: %d companies", n)
    return jsonify({"ok": True, "companies": n,
                    "generated_at": data["metadata"].get("generated_at")})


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
