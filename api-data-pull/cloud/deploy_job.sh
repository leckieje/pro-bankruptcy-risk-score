#!/bin/bash
# Build and deploy the historical pipeline as a Cloud Run Job.
#
# Usage:
#   cd api-data-pull/cloud
#   ./deploy_job.sh
#
# Then execute with:
#   gcloud run jobs execute bankruptcy-risk-historical --region=us-east1 --project=dj-newsrm-stag-aiml
#
# Or with overrides:
#   gcloud run jobs execute bankruptcy-risk-historical --region=us-east1 --project=dj-newsrm-stag-aiml \
#     --update-env-vars="QUARTERS=Q4_2025,Q3_2025"

set -euo pipefail

JOB_NAME="bankruptcy-risk-historical"
REGION="us-east1"
PROJECT="dj-newsrm-stag-aiml"
IMAGE="us-east1-docker.pkg.dev/$PROJECT/gcf-artifacts/$JOB_NAME"

echo "=== Bundling source files ==="

# Copy supporting modules
cp ../filters.py ./filters.py
cp ../quarters.py ./quarters.py

# Copy LSEG module files
LSEG_DIR="/Users/leckiej/Documents/sandbox/lseg-bk-stats"
cp "$LSEG_DIR/lseg_client.py" ./lseg_client.py
cp "$LSEG_DIR/lseg_financials.py" ./lseg_financials.py

# Copy FSS module
FSS_DIR="/Users/leckiej/Documents/sandbox/factiva_analytics/factiva_sentiment/src"
cp -r "$FSS_DIR/factiva_sentiment" ./factiva_sentiment

# Copy cache files
mkdir -p ./cache
cp ../cache/fss_companies.json ./cache/fss_companies.json
cp ../cache/match_cache.json ./cache/match_cache.json

echo "=== Building container image ==="
gcloud builds submit --tag="$IMAGE" --project="$PROJECT" .

echo "=== Loading credentials from .env ==="
set -a
source ../.env
set +a

echo "=== Creating/updating Cloud Run Job ==="
gcloud run jobs create "$JOB_NAME" \
    --image="$IMAGE" \
    --region="$REGION" \
    --project="$PROJECT" \
    --memory="4Gi" \
    --cpu=2 \
    --task-timeout="3600s" \
    --max-retries=0 \
    --set-env-vars="GCS_BUCKET=dj-newsroom-stag-shared,GCS_PREFIX=jon_leckie/bankruptcy_historical,FACTIVA_SENTIMENT_API_KEY=$FACTIVA_SENTIMENT_API_KEY,LSEG_APP_KEY=$LSEG_APP_KEY,LSEG_USERNAME=$LSEG_USERNAME,LSEG_PASSWORD=$LSEG_PASSWORD" \
    2>/dev/null || \
gcloud run jobs update "$JOB_NAME" \
    --image="$IMAGE" \
    --region="$REGION" \
    --project="$PROJECT" \
    --memory="4Gi" \
    --cpu=2 \
    --task-timeout="3600s" \
    --max-retries=0 \
    --set-env-vars="GCS_BUCKET=dj-newsroom-stag-shared,GCS_PREFIX=jon_leckie/bankruptcy_historical,FACTIVA_SENTIMENT_API_KEY=$FACTIVA_SENTIMENT_API_KEY,LSEG_APP_KEY=$LSEG_APP_KEY,LSEG_USERNAME=$LSEG_USERNAME,LSEG_PASSWORD=$LSEG_PASSWORD"

echo ""
echo "=== Cleaning up bundled files ==="
rm -f ./filters.py ./quarters.py ./lseg_client.py ./lseg_financials.py
rm -rf ./factiva_sentiment ./cache

echo ""
echo "=== Deploy complete ==="
echo ""
echo "Execute the full run:"
echo "  gcloud run jobs execute $JOB_NAME --region=$REGION --project=$PROJECT"
echo ""
echo "Execute specific quarters:"
echo "  gcloud run jobs execute $JOB_NAME --region=$REGION --project=$PROJECT \\"
echo "    --update-env-vars='QUARTERS=Q4_2025,Q3_2025,Q2_2025'"
echo ""
echo "Test with small batch:"
echo "  gcloud run jobs execute $JOB_NAME --region=$REGION --project=$PROJECT \\"
echo "    --update-env-vars='QUARTERS=Q1_2026,BATCH_SIZE=50'"
