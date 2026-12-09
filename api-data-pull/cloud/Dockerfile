# Build from the staging directory created by deploy.sh.
# The image mirrors the repo layout so every path resolves exactly as it does
# locally:  /app/api-data-pull (pipeline), /app/model, /app/src/data
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./

WORKDIR /app/api-data-pull

# Panel and run-to-run state are synced with GCS (gcs_sync.py)
ENV GCS_SYNC=1
ENV PIPELINE_MODE=financial
# Extra orchestrator args, e.g. "--full" for a one-off full rebuild.
# Default monthly run rebuilds only the latest 3 quarters.
ENV PIPELINE_ARGS=""

CMD python orchestrator.py --mode $PIPELINE_MODE $PIPELINE_ARGS
