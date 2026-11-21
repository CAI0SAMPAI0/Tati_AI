#!/usr/bin/env bash
set -euo pipefail

# Backup diário automatizado do Tati_AI (PostgreSQL 18 + Volume de Mídia -> Local + Google Drive)
# Cron recomendado na VPS (03:00 BRT):
#   0 3 * * * /home/deploy/Tati_AI/scripts/backup_offsite.sh >> /home/deploy/backups/tati_ai/backup.log 2>&1

REPO_DIR="${REPO_DIR:-/home/deploy/Tati_AI}"
BACKUP_DIR="${BACKUP_DIR:-/home/deploy/backups/tati_ai}"
LOCAL_RETENTION_DAYS="${LOCAL_RETENTION_DAYS:-7}"
STAMP="$(date +%Y%m%d_%H%M%S)"

mkdir -p "$BACKUP_DIR"

echo "=== [Tati_AI Backup] Iniciando em $(date -Iseconds) ==="

DB_CID="$(docker ps --filter "name=tati_ai_db" --filter "status=running" -q | head -n 1 || true)"
WORKER_CID="$(docker ps --filter "name=tati_ai_celery_worker" --filter "status=running" -q | head -n 1 || true)"

if [ -z "$DB_CID" ]; then
    echo "[ERRO] Container tati_ai_db não está em execução."
    exit 1
fi

# 1. Dump binário comprimido nativo PostgreSQL 18 (preserva pgvector, índices, sequences e constraints)
DB_DUMP_PATH="${BACKUP_DIR}/tati_db_${STAMP}.dump"
PG_USER="${POSTGRES_USER:-tati_user}"
PG_DB="${POSTGRES_DB:-tati_ai}"

echo ">>> Gerando pg_dump nativo (${PG_DB})..."
docker exec "$DB_CID" pg_dump -U "$PG_USER" -d "$PG_DB" -Fc -Z 6 > "$DB_DUMP_PATH"

if [ ! -s "$DB_DUMP_PATH" ]; then
    echo "[ERRO] Dump do banco resultou em arquivo vazio!"
    rm -f "$DB_DUMP_PATH"
    exit 1
fi
echo "[OK] Banco salvo: $(du -h "$DB_DUMP_PATH" | cut -f1)"

# 2. Compacta volume de mídia (apostilas Hub, referências CEFR, imagens geradas, índice RAG)
MEDIA_TAR_PATH="${BACKUP_DIR}/tati_media_${STAMP}.tar.gz"
if [ -n "$WORKER_CID" ]; then
    echo ">>> Compactando /app/media via container worker..."
    docker exec "$WORKER_CID" tar -czf - \
        --exclude='./.system_backup_status.json' \
        -C /app/media . > "$MEDIA_TAR_PATH" 2>/dev/null || true
    echo "[OK] Mídia salva: $(du -h "$MEDIA_TAR_PATH" | cut -f1)"
fi

# 3. Rotação local (mantém últimos N dias no disco da VPS)
find "$BACKUP_DIR" -maxdepth 1 -type f \( -name "tati_db_*.dump" -o -name "tati_media_*.tar.gz" \) -mtime +"$LOCAL_RETENTION_DAYS" -delete || true

# 4. Upload para Google Drive + registro de status compartilhado no volume /app/media
if [ -n "$WORKER_CID" ]; then
    TMP_DB="/tmp/tati_db_${STAMP}.dump"
    TMP_MEDIA="/tmp/tati_media_${STAMP}.tar.gz"
    docker cp "$DB_DUMP_PATH" "$WORKER_CID:$TMP_DB"
    MEDIA_ARG=""
    if [ -s "$MEDIA_TAR_PATH" ]; then
        docker cp "$MEDIA_TAR_PATH" "$WORKER_CID:$TMP_MEDIA"
        MEDIA_ARG="--media $TMP_MEDIA"
    fi

    echo ">>> Enviando backup para o Google Drive e registrando status..."
    # shellcheck disable=SC2086
    docker exec "$WORKER_CID" python -m shared.backup_drive upload --db "$TMP_DB" $MEDIA_ARG --local-dir "$BACKUP_DIR" || true
    docker exec "$WORKER_CID" rm -f "$TMP_DB" "$TMP_MEDIA" >/dev/null 2>&1 || true
else
    echo "[AVISO] tati_ai_celery_worker indisponível; backup mantido apenas localmente em $BACKUP_DIR."
fi

echo "=== [Tati_AI Backup] Concluído em $(date -Iseconds) ==="
