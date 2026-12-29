# Dockerfile do Backend 2 (Django 5 + Django REST Framework + Channels + Celery)
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    DJANGO_SETTINGS_MODULE=app.settings.production \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    WORKERS=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    gcc \
    libpq-dev \
    curl \
    openssh-client \
    ffmpeg \
    libreoffice \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

COPY requirements ./requirements
COPY requirements.txt ./requirements.txt
RUN pip install --upgrade pip \
    && pip install --no-cache-dir -r requirements/base.txt \
    && (pip install --no-cache-dir google-colab-cli || true) \
    && playwright install --with-deps chromium \
    && chmod -R 755 /ms-playwright \
    && rm -rf /var/lib/apt/lists/*

COPY . ./

RUN sed -i 's/\r$//' /app/entrypoint.sh /app/worker-entrypoint.sh \
    && cp /app/entrypoint.sh /usr/local/bin/entrypoint.sh \
    && cp /app/worker-entrypoint.sh /usr/local/bin/worker-entrypoint.sh \
    && chmod +x /app/entrypoint.sh /app/worker-entrypoint.sh /usr/local/bin/entrypoint.sh /usr/local/bin/worker-entrypoint.sh \
    && useradd -m -u 1000 appuser \
    && mkdir -p /app/media /app/staticfiles /home/appuser/.config/colab-cli /home/appuser/.ssh \
    && chown -R appuser:appuser /app /home/appuser/.config /home/appuser/.ssh

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
  CMD curl -fsS http://localhost:${PORT:-8000}/health || exit 1

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sh", "-c", "BIND_PORT=\"${PORT:-8000}\"; exec uvicorn app.asgi:application --host 0.0.0.0 --port ${BIND_PORT} --workers ${WORKERS:-1} --loop auto --http auto --backlog 2048 --limit-concurrency 500 --timeout-keep-alive 5 --proxy-headers --forwarded-allow-ips '*'"]
