# Dockerfile de Produção para o Backend Django (ASGI / Gunicorn + Uvicorn Workers)
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=app.settings.production \
    ENABLE_NOTIFICATION_SCHEDULER=false \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    WORKERS=1

# Instalar dependências de sistema para compilação, conversão de documentos e Google Colab CLI (SSH)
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

# Suporte resiliente para build na raiz do monorepo (Railway) ou no subdiretorio /backend (Docker Compose / Hugging Face)
COPY . /tmp/build/

RUN if [ -f "/tmp/build/backend/requirements.txt" ]; then \
      cp /tmp/build/backend/requirements.txt ./requirements.txt; \
      cp -r /tmp/build/backend/. ./; \
    else \
      cp /tmp/build/requirements.txt ./requirements.txt; \
      cp -r /tmp/build/. ./; \
    fi \
    && rm -rf /tmp/build \
    && pip install --upgrade pip && pip --version \
    && pip install --no-cache-dir -r requirements.txt \
    && (pip install --no-cache-dir google-colab-cli || true) \
    && playwright install --with-deps chromium \
    && chmod -R 755 /ms-playwright \
    && rm -rf /var/lib/apt/lists/*

# Coleta arquivos estaticos
RUN python manage.py collectstatic --noinput || true

# Cria usuário não-privilegiado para isolamento de segurança e prepara diretório de auth do Colab CLI
RUN useradd -m -u 1000 appuser \
    && mkdir -p /app/media /app/staticfiles /home/appuser/.config/colab /home/appuser/.ssh \
    && chown -R appuser:appuser /app /home/appuser/.config /home/appuser/.ssh

USER appuser

EXPOSE 7860 8080 8000

# Healthcheck para Hugging Face Spaces / Railway / Docker Compose
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
  CMD curl -f -L http://localhost:${PORT:-7860}/health || curl -f -L http://localhost:8000/health || curl -f -L http://localhost:8080/health || exit 1

# Executa Gunicorn com Uvicorn workers suportando porta 7860 por padrão (Hugging Face Spaces), e $PORT no Railway / Docker Compose
CMD ["sh", "-c", "BIND_PORT=\"${PORT:-7860}\"; exec gunicorn app.asgi:application -w ${WORKERS:-1} -k uvicorn.workers.UvicornWorker -b 0.0.0.0:${BIND_PORT} --forwarded-allow-ips '*' --timeout 120 --graceful-timeout 30 --access-logfile -"]
