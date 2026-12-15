# Hatch image for the website: the built frontend + site/app.py. No credentials and no data in the image:
# model_data.json lives on the Hatch volume at /data (sent monthly by the Cloud Run model-regen job), and
# SITE_PUSH_TOKEN arrives as a Hatch env var.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py ./
COPY dist/ dist/
RUN useradd -r -u 10001 runner
USER 10001
ENV DATA_DIR=/data
EXPOSE 8080
CMD ["python", "-u", "app.py"]
