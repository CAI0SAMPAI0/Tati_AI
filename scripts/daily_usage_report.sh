#!/usr/bin/env bash
set -euo pipefail

REPORT_DIR="${REPORT_DIR:-/home/deploy/backups/tati_ai/usage_reports}"
mkdir -p "$REPORT_DIR"
STAMP="$(date +%Y%m%d)"
REPORT_FILE="${REPORT_DIR}/usage_${STAMP}.txt"

DB_CID="$(docker ps --filter "name=tati_ai_db" --filter "status=running" -q | head -n 1 || true)"

if [ -z "$DB_CID" ]; then
    echo "[ERRO] Container tati_ai_db não está em execução."
    exit 1
fi

echo "=== Relatório de Uso Diário - Tati_AI ($(date)) ===" > "$REPORT_FILE"
echo "" >> "$REPORT_FILE"

docker exec "$DB_CID" psql -U tati_user -d tati_ai -c "
SELECT 
    username AS \"Aluno\",
    SUM(duration_minutes) AS \"Total Minutos\",
    COUNT(*) AS \"Sessões\"
FROM study_sessions 
WHERE created_at >= CURRENT_DATE 
GROUP BY username 
ORDER BY \"Total Minutos\" DESC;
" >> "$REPORT_FILE" 2>&1

echo "" >> "$REPORT_FILE"
echo "=== Fim do Relatório ===" >> "$REPORT_FILE"

cat "$REPORT_FILE"
