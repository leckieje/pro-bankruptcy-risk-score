#!/bin/bash
set -euo pipefail

# Deploy the bankruptcy risk pipeline to Cloud Run Jobs.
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
LSEG_DIR="$HOME/Documents/sandbox/lseg-bk-stats"
FSS_DIR="$HOME/Documents/sandbox/factiva_analytics/factiva_sentiment/src/factiva_sentiment"

echo "═══ Bankruptcy Risk Pipeline Deploy ═══"
echo "  Project: $PROJECT"
echo "  Region:  $REGION"
echo "  Image:   $IMAGE:$TAG"
echo ""

# ── Build via Cloud Build ──
if [[ "${1:-}" != "--jobs-only" ]]; then
    echo "Assembling build context..."
    BUILD_DIR=$(mktemp -d)
    trap "rm -rf $BUILD_DIR" EXIT

    # Dockerfile + requirements
    cp "$SCRIPT_DIR/Dockerfile" "$BUILD_DIR/"
    cp "$SCRIPT_DIR/requirements.txt" "$BUILD_DIR/"

    # Pipeline modules
    mkdir -p "$BUILD_DIR/pipeline"
    for f in config.py filters.py quarters.py fss_pipeline.py matching.py \
             lseg_pipeline.py merge.py orchestrator.py universe.py \
             validation.py report.py; do
        cp "$PIPELINE_DIR/$f" "$BUILD_DIR/pipeline/"
    done

    # LSEG client
    cp "$LSEG_DIR/lseg_client.py" "$BUILD_DIR/"
    cp "$LSEG_DIR/lseg_financials.py" "$BUILD_DIR/"

    # FSS client
    cp -r "$FSS_DIR" "$BUILD_DIR/factiva_sentiment"

    # Model scoring
    cp -r "$PROJECT_ROOT/model" "$BUILD_DIR/model"

    # Cache (taxonomy + match results)
    mkdir -p "$BUILD_DIR/cache"
    cp "$PIPELINE_DIR/cache/fss_companies.json" "$BUILD_DIR/cache/"
    cp "$PIPELINE_DIR/cache/match_cache.json" "$BUILD_DIR/cache/"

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

ENV_VARS="GCS_BUCKET=dj-newsroom-stag-shared"
ENV_VARS="$ENV_VARS,GCS_PREFIX=jon_leckie/bankruptcy_historical"
ENV_VARS="$ENV_VARS,FACTIVA_SENTIMENT_API_KEY=$FACTIVA_SENTIMENT_API_KEY"
ENV_VARS="$ENV_VARS,LSEG_APP_KEY=$LSEG_APP_KEY"
ENV_VARS="$ENV_VARS,LSEG_USERNAME=$LSEG_USERNAME"
ENV_VARS="$ENV_VARS,LSEG_PASSWORD=$LSEG_PASSWORD"
ENV_VARS="$ENV_VARS,REPORT_RECIPIENT=$REPORT_RECIPIENT"
ENV_VARS="$ENV_VARS,SMTP_HOST=$SMTP_HOST"
ENV_VARS="$ENV_VARS,SMTP_PORT=$SMTP_PORT"
ENV_VARS="$ENV_VARS,SMTP_USER=$SMTP_USER"
ENV_VARS="$ENV_VARS,SMTP_PASSWORD=$SMTP_PASSWORD"
ENV_VARS="$ENV_VARS,GITHUB_TOKEN=$GITHUB_TOKEN"
ENV_VARS="$ENV_VARS,GITHUB_REPO=$GITHUB_REPO"

for MODE in sentiment financial model-regen; do
    JOB_NAME="bankruptcy-$MODE"
    echo "  → $JOB_NAME"

    if [[ "$MODE" == "sentiment" ]]; then
        TIMEOUT="300s"
        MEMORY="2Gi"
        CPU="1"
    else
        TIMEOUT="3600s"
        MEMORY="4Gi"
        CPU="2"
    fi

    # Try create first; if exists, update
    gcloud run jobs create "$JOB_NAME" \
        --image="$IMAGE:latest" \
        --set-env-vars="PIPELINE_MODE=$MODE,$ENV_VARS" \
        --region="$REGION" \
        --project="$PROJECT" \
        --memory="$MEMORY" \
        --cpu="$CPU" \
        --task-timeout="$TIMEOUT" \
        --max-retries=1 \
        2>/dev/null || \
    gcloud run jobs update "$JOB_NAME" \
        --image="$IMAGE:latest" \
        --set-env-vars="PIPELINE_MODE=$MODE,$ENV_VARS" \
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
echo "  gcloud run jobs execute bankruptcy-sentiment --region=$REGION --project=$PROJECT"
echo "  gcloud run jobs execute bankruptcy-financial --region=$REGION --project=$PROJECT"
echo "  gcloud run jobs execute bankruptcy-model-regen --region=$REGION --project=$PROJECT"
echo ""
echo "Attach Cloud Scheduler (one-time):"
echo "  gcloud scheduler jobs create http bankruptcy-sentiment-trigger \\"
echo "    --schedule='0 6 * * 1' --time-zone='America/New_York' \\"
echo "    --uri='https://$REGION-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/$PROJECT/jobs/bankruptcy-sentiment:run' \\"
echo "    --http-method=POST \\"
echo "    --oauth-service-account-email=\$(gcloud iam service-accounts list --filter='compute' --format='value(email)' --project=$PROJECT) \\"
echo "    --location=$REGION --project=$PROJECT"
