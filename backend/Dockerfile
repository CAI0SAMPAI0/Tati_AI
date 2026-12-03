# Dockerfile do Backend Django para desenvolvimento local (Docker Compose) e VPS (ASGI / Uvicorn)
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=app.settings.production \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    WORKERS=2

# Dependencias de sistema para PostgreSQL, FFmpeg, conversao de documentos e Google Colab CLI (SSH)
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

COPY requirements.txt ./requirements.txt
RUN pip install --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt \
    && (pip install --no-cache-dir google-colab-cli || true) \
    && playwright install --with-deps chromium \
    && chmod -R 755 /ms-playwright \
    && rm -rf /var/lib/apt/lists/*

COPY . ./

RUN python manage.py collectstatic --noinput || true

RUN useradd -m -u 1000 appuser \
    && mkdir -p /app/media /app/staticfiles /home/appuser/.config/colab /home/appuser/.ssh \
    && chown -R appuser:appuser /app /home/appuser/.config /home/appuser/.ssh

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
  CMD curl -fsS http://localhost:${PORT:-8000}/health || exit 1

CMD ["sh", "-c", "BIND_PORT=\"${PORT:-8000}\"; exec uvicorn app.asgi:application --host 0.0.0.0 --port ${BIND_PORT} --workers ${WORKERS:-2} --loop auto --http auto --backlog 2048 --limit-concurrency 500 --timeout-keep-alive 5 --proxy-headers --forwarded-allow-ips '*'"]
