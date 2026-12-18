#!/bin/bash
set -euo pipefail

# Deploy the bankruptcy risk pipeline to Cloud Run Jobs.
#   ./deploy.sh --context-only DIR   # assemble the build context locally only (testing)
#
# Assembles a build context from multiple local repos, builds a Docker image,
# and creates/updates Cloud Run Jobs for each pipeline mode.
#
# Usage:
#   ./deploy.sh              # Build + push image, create/update all 3 jobs
#   ./deploy.sh --build-only # Just build and push the image
#   ./deploy.sh --jobs-only  # Just create/update the jobs (image must exist)

PROJECT="dj-newsrm-stag-aiml"
REGION="us-east1"
REPO="us-east1-docker.pkg.dev/$PROJECT/gcf-artifacts"
IMAGE="$REPO/bankruptcy-risk-pipeline"
TAG=$(date +%Y%m%d-%H%M%S)

# Source directories
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PIPELINE_DIR="$(dirname "$SCRIPT_DIR")"
PROJECT_ROOT="$(dirname "$PIPELINE_DIR")"
LSEG_DIR="$PIPELINE_DIR/lseg"
FSS_DIR="$HOME/Documents/sandbox/factiva_analytics/factiva_sentiment/src/factiva_sentiment"

echo "═══ Bankruptcy Risk Pipeline Deploy ═══"
echo "  Project: $PROJECT"
echo "  Region:  $REGION"
echo "  Image:   $IMAGE:$TAG"
echo ""

# ── Assemble the build context (mirrors the repo layout under app/) ──
assemble_context() {
    local DIR="$1"
    cp "$SCRIPT_DIR/Dockerfile" "$SCRIPT_DIR/requirements.txt" "$DIR/"
    local APP="$DIR/app"
    mkdir -p "$APP/api-data-pull/lseg" "$APP/api-data-pull/cache" "$APP/src/data" "$APP/model"

    # Pipeline modules
    for f in config.py filters.py quarters.py orchestrator.py validation.py report.py \
             build_quarterly_panel.py sanity_check.py historical.py gcs_sync.py; do
        cp "$PIPELINE_DIR/$f" "$APP/api-data-pull/"
    done
    cp "$LSEG_DIR/lseg_client.py" "$LSEG_DIR/lseg_financials.py" "$APP/api-data-pull/lseg/"

    # FSS client (importable from the pipeline directory)
    cp -r "$FSS_DIR" "$APP/api-data-pull/factiva_sentiment"

    # Model code only (no local outputs / backtest data)
    rsync -a --exclude 'data/' --exclude '__pycache__/' "$PROJECT_ROOT/model/" "$APP/model/"
    mkdir -p "$APP/model/data"

    # Cache (taxonomy + match results)
    cp "$PIPELINE_DIR/cache/fss_companies.json" "$PIPELINE_DIR/cache/match_cache.json" "$APP/api-data-pull/cache/"
}

# Local test: ./deploy.sh --context-only <dir>  (no gcloud calls)
if [[ "${1:-}" == "--context-only" ]]; then
    mkdir -p "$2"
    assemble_context "$2"
    echo "Build context assembled in $2 ($(du -sh "$2" | cut -f1))"
    exit 0
fi

# ── Build via Cloud Build ──
if [[ "${1:-}" != "--jobs-only" ]]; then
    echo "Assembling build context..."
    BUILD_DIR=$(mktemp -d)
    trap "rm -rf $BUILD_DIR" EXIT

    assemble_context "$BUILD_DIR"

    echo "Build context: $(du -sh "$BUILD_DIR" | cut -f1)"
    echo "Submitting to Cloud Build..."
    gcloud builds submit "$BUILD_DIR" \
        --tag="$IMAGE:latest" \
        --project="$PROJECT" \
        --region="$REGION"

    echo "Image built and pushed: $IMAGE:latest"
fi

if [[ "${1:-}" == "--build-only" ]]; then
    echo "Done (build only)."
    exit 0
fi

# ── Load credentials ──
echo ""
echo "Loading credentials from .env..."
set -a
source "$PIPELINE_DIR/.env"
set +a

# ── Create/Update Cloud Run Jobs ──
echo "Creating/updating Cloud Run Jobs..."

# The website on Hatch (site/app.py): its URL, plus two keys read from local 600 files (never on a command line):
#   HATCH_SITE_KEY_FILE   the Hatch API key that gets the job past Hatch's login
#   SITE_PUSH_TOKEN_FILE  the site's own upload token
# Without them the job builds and validates but does not publish (model-regen logs "skipping Hatch push").
if [[ -n "${HATCH_SITE_KEY_FILE:-}" ]]; then
    [[ -n "${HATCH_SITE_URL:-}" && -n "${SITE_PUSH_TOKEN_FILE:-}" ]] || { echo "set HATCH_SITE_URL and SITE_PUSH_TOKEN_FILE too"; exit 1; }
    HATCH_SITE_KEY="$(cat "$HATCH_SITE_KEY_FILE")"; SITE_PUSH_TOKEN="$(cat "$SITE_PUSH_TOKEN_FILE")"
    export HATCH_SITE_URL HATCH_SITE_KEY SITE_PUSH_TOKEN
else
    echo "Note: no HATCH_SITE_KEY_FILE given: model-regen will not publish."
fi

# Job environment goes through a private temporary file (--env-vars-file), not the command line.
# GitHub (GITHUB_TOKEN / GITHUB_REPO) is no longer passed: the site is published to Hatch.
ENVF="$(mktemp)"; chmod 600 "$ENVF"
trap 'rm -f "$ENVF"; [[ -n "${BUILD_DIR:-}" ]] && rm -rf "$BUILD_DIR"' EXIT
write_env_file() {   # $1 = PIPELINE_MODE
    PIPELINE_MODE="$1" python3 - > "$ENVF" <<'PY'
import json, os
names = ["PIPELINE_MODE", "FACTIVA_SENTIMENT_API_KEY", "LSEG_APP_KEY", "LSEG_USERNAME", "LSEG_PASSWORD",
         "REPORT_RECIPIENT", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD",
         "HATCH_SITE_URL", "HATCH_SITE_KEY", "SITE_PUSH_TOKEN"]
env = {"GCS_BUCKET": "dj-newsroom-stag-shared", "GCS_PANEL_PREFIX": "jon_leckie/bankruptcy_panel"}
env.update({n: os.environ[n] for n in names if os.environ.get(n)})
for k, v in env.items():
    print(f"{k}: {json.dumps(v)}")
PY
}

for MODE in financial model-regen monitor; do
    JOB_NAME="bankruptcy-$MODE"
    echo "  → $JOB_NAME"

    # financial: --recent 3 pull ~15-25 min (a one-off --full rebuild ~45 min)
    # model-regen / monitor: ~40-60 min on a laptop; allow headroom on 2 vCPU
    # model-regen trains one set of 64 indicator-toggle models per training cutoff (rolling quarters:
    # up to 3 cutoffs, ~72 min each on 4 vCPU), so allow 6 h
    if [[ "$MODE" == "financial" ]]; then
        TIMEOUT="7200s"
    elif [[ "$MODE" == "model-regen" ]]; then
        TIMEOUT="21600s"
    else
        TIMEOUT="10800s"
    fi
    MEMORY="8Gi"
    CPU="4"

    write_env_file "$MODE"
    # Try create first; if exists, update
    gcloud run jobs create "$JOB_NAME" \
        --image="$IMAGE:latest" \
        --env-vars-file="$ENVF" \
        --region="$REGION" \
        --project="$PROJECT" \
        --memory="$MEMORY" \
        --cpu="$CPU" \
        --task-timeout="$TIMEOUT" \
        --max-retries=1 \
        2>/dev/null || \
    gcloud run jobs update "$JOB_NAME" \
        --image="$IMAGE:latest" \
        --env-vars-file="$ENVF" \
        --region="$REGION" \
        --project="$PROJECT" \
        --memory="$MEMORY" \
        --cpu="$CPU" \
        --task-timeout="$TIMEOUT" \
        --max-retries=1
done

echo ""
echo "═══ Deploy complete! ═══"
echo ""
echo "Run manually:"
echo "  gcloud run jobs execute bankruptcy-financial --region=$REGION --project=$PROJECT"
echo "  gcloud run jobs execute bankruptcy-model-regen --region=$REGION --project=$PROJECT"
echo "  gcloud run jobs execute bankruptcy-monitor --region=$REGION --project=$PROJECT"
echo "One-off full rebuild:"
echo "  gcloud run jobs execute bankruptcy-financial --update-env-vars=PIPELINE_ARGS=--full --region=$REGION --project=$PROJECT"
echo ""
echo "Attach Cloud Scheduler (one-time, see scheduler.yaml for all three):"
echo "  gcloud scheduler jobs create http bankruptcy-financial-trigger \\"
echo "    --schedule='0 6 1,15 * *' --time-zone='America/New_York' \\"
echo "    --uri='https://$REGION-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/$PROJECT/jobs/bankruptcy-financial:run' \\"
echo "    --http-method=POST \\"
echo "    --oauth-service-account-email=\$(gcloud iam service-accounts list --filter='compute' --format='value(email)' --project=$PROJECT) \\"
echo "    --location=$REGION --project=$PROJECT"
