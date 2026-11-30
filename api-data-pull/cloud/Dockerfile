# Build from the staging directory created by deploy.sh
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pipeline modules
COPY pipeline/ ./

# LSEG client
COPY lseg_client.py .
COPY lseg_financials.py .

# FSS client
COPY factiva_sentiment/ ./factiva_sentiment/

# Model scoring pipeline
COPY model/ ./model/

# Cache files (company universe + match results)
COPY cache/ ./cache/

ENV PIPELINE_MODE=financial

CMD python orchestrator.py --mode $PIPELINE_MODE --full
