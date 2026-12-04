# Bargainnotificator container image (Linux). Used by Docker Compose, Kubernetes (kind) and Azure Container Apps.
#   docker build -t bargainnotificator .
#   docker run -v ./config.ini:/config/config.ini:ro -v bargain-data:/data -p 9100:9100 bargainnotificator
FROM python:3.12-slim

# tzdata: night mode and the weekly report use local (Polish) time
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin bot

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py depreciation.ini ./
COPY categories/ categories/
COPY categories_test/ categories_test/

ENV TZ=Europe/Warsaw \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    BARGAIN_DATA_DIR=/data \
    BARGAIN_CONFIG=/config/config.ini \
    BARGAIN_METRICS_PORT=9100

RUN mkdir -p /data /config && chown bot:bot /data
USER 10001
VOLUME ["/data"]
EXPOSE 9100

HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9100/healthz', timeout=4)"

CMD ["python", "main.py"]
