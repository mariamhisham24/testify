# Testify backend — FastAPI + Playwright Chromium.
# Portable to any Linux VPS; nothing Azure-specific in here.
# Build context: backend/  (docker compose -f docker-compose.prod.yml)
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    HOME=/home/testify

WORKDIR /app/backend

# Dependencies first so code changes don't rebuild the browser layer.
# playwright install pulls the Chromium build matching the installed
# playwright package plus its OS libraries.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 fonts-dejavu-core fonts-noto-core \
    && playwright install --with-deps chromium \
    && test -r /usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf \
    && test -r /usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf \
    && rm -rf /var/lib/apt/lists/*

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./

# Non-root runtime. /data/storage and the fastembed model cache are
# named volumes in compose; creating them here with testify ownership
# makes Docker seed fresh volumes with the right owner.
RUN useradd --create-home --uid 10001 testify \
    && mkdir -p /data/storage/scans /data/storage/outbox /home/testify/.cache \
    && chown -R testify:testify /data /home/testify /app
USER testify

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# One worker on purpose: scans run in-process (BackgroundTask) and
# beta concurrency is capped at 1; extra workers would each think
# they own the queue. Revisit when a real job queue lands.
# --forwarded-allow-ips "*": the backend port is only reachable on
# the internal compose network (frontend container), never publicly,
# so trusting proxy headers from that network is safe here.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
