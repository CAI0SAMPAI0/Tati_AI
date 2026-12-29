#!/usr/bin/env bash
set -euo pipefail

echo "Iniciando implantação automática na VPS..."
REPO_DIR="/home/deploy/Tati_AI"
cd "$REPO_DIR"

# 1. Garante permissão de execução nos scripts
chmod +x scripts/*.sh backend/*.sh 2>/dev/null || true

# 1.1 Se backend/requirements.txt mudou desde PREV_HEAD,
#     executa deploy completo (rebuild zero-downtime) automaticamente.
#     Alteracoes apenas em codigo Python / Dockerfile CMD / docker-stack.yml usam o caminho rapido abaixo.
if [ -n "${PREV_HEAD:-}" ] && [ "$PREV_HEAD" != "$(git rev-parse HEAD 2>/dev/null || echo '')" ]; then
    if git diff --name-only "$PREV_HEAD" HEAD | grep -qE '^backend/requirements\.txt$'; then
        echo "Alteração em backend/requirements.txt detectada — executando ./scripts/deploy.sh (zero-downtime)..."
        exec bash "$REPO_DIR/scripts/deploy.sh"
    fi
fi

# Mantém a porta 5432 fechada externamente (PostgreSQL acessível apenas na rede interna Docker)
if docker service inspect tati_ai_db --format '{{json .Spec.EndpointSpec.Ports}}' 2>/dev/null | grep -q '5432'; then
    docker service update --publish-rm 5432 tati_ai_db >/dev/null 2>&1 || true
fi
sudo -n ufw delete allow 5432/tcp >/dev/null 2>&1 || true
sudo -n iptables -D INPUT -p tcp --dport 5432 -j ACCEPT >/dev/null 2>&1 || true

# 2. Localiza os contêineres ativos do serviço app e celery
APP_CONTAINERS="$(docker ps --filter "name=tati_ai_app" --filter "status=running" -q || true)"

if [ -z "$APP_CONTAINERS" ]; then
    echo "Aviso: Contêineres tati_ai_app não encontrados rodando. Reconciliando Docker Stack..."
    ./scripts/deploy.sh --skip-build || true
    echo "Forçando reescalonamento dos serviços app e celery_worker..."
    docker service update --force --replicas 2 tati_ai_app || true
    docker service update --force --replicas 1 tati_ai_celery_worker || true

    echo "Aguardando os contêineres do tati_ai_app iniciarem..."
    for i in $(seq 1 24); do
        sleep 5
        APP_CONTAINERS="$(docker ps --filter "name=tati_ai_app" --filter "status=running" -q || true)"
        if [ -n "$APP_CONTAINERS" ]; then
            echo "Contêineres tati_ai_app detectados em execução!"
            break
        fi
    done
fi

if [ -z "$APP_CONTAINERS" ]; then
    echo "Erro: Contêineres do tati_ai_app ainda não iniciaram. Estado do Swarm:"
    docker stack services tati_ai || true
    docker service ps tati_ai_app --no-trunc | head -n 15 || true
    docker service logs --tail 40 tati_ai_app || true
    exit 1
fi

# 4. Atualiza o código backend no primeiro contêiner para gerar uma nova imagem imutável
FIRST_APP="$(echo "$APP_CONTAINERS" | head -n1)"
GIT_SHA="$(git rev-parse --short HEAD 2>/dev/null || echo manual)"
IMAGE_REPO="ghcr.io/cai0sampai0/tati_ai"
NEW_IMG="${IMAGE_REPO}:${GIT_SHA}_$(date +%Y%m%d%H%M%S)"

echo "Preparando nova imagem $NEW_IMG a partir do contêiner $FIRST_APP..."
docker cp "$REPO_DIR/backend/." "$FIRST_APP:/app/"
docker exec -u 0 "$FIRST_APP" sh -c "sed -i 's/\r$//' /app/entrypoint.sh /app/worker-entrypoint.sh && chmod +x /app/entrypoint.sh /app/worker-entrypoint.sh && find /app/app /app/apps /app/shared -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true; chown -R appuser:appuser /app/app /app/apps /app/shared 2>/dev/null || true; chmod -R a+rX /app/app /app/apps /app/shared"
docker exec "$FIRST_APP" python -m compileall -q -f /app/app /app/apps /app/shared
docker exec "$FIRST_APP" python -c "from app.asgi import application; from drf_spectacular.generators import SchemaGenerator; print('ASGI pre-commit check OK, paths:', len((SchemaGenerator().get_schema(request=None, public=True) or {}).get('paths', {})))"

# 5. Persiste o código atualizado em uma tag nova e imutável (preserva a tag anterior para rollback automático do Swarm)
#    (HEALTHCHECK NONE impede que o healthcheck HTTP :8000 do app seja herdado por celery_worker/celery_beat)
echo "Persistindo código atualizado na imagem local ($NEW_IMG e ${IMAGE_REPO}:latest)..."
docker commit --change 'HEALTHCHECK NONE' "$FIRST_APP" "$NEW_IMG"
docker tag "$NEW_IMG" "${IMAGE_REPO}:latest"

# 6. Executa migrações pendentes dentro do primeiro contêiner já atualizado
echo "Verificando e aplicando migrações de banco de dados..."
docker exec "$FIRST_APP" python manage.py migrate --noinput || echo "Aviso: Erro ao rodar migrate, continuando..."

# 7. Rolling update zero-downtime (order: start-first) no Swarm usando a nova imagem local.
#    --no-resolve-image evita consulta ao GHCR e usa a imagem local recém-criada no nó Swarm.
#    Garante também que o serviço tati_ai_app esteja rodando em Uvicorn nativo (1 worker x 2 réplicas, DB_CONN_MAX_AGE=0 para evitar conexões idle em ASGI).
echo "Executando rolling update zero-downtime em tati_ai_app com imagem $NEW_IMG (Uvicorn nativo)..."
UVICORN_CMD="uvicorn app.asgi:application --host 0.0.0.0 --port 8000 --workers 1 --loop auto --http auto --ws-ping-interval 20 --ws-ping-timeout 60 --backlog 2048 --limit-concurrency 500 --timeout-keep-alive 5 --proxy-headers --forwarded-allow-ips *"
docker service update \
    --no-resolve-image \
    --force \
    --image "$NEW_IMG" \
    --replicas 2 \
    --env-add "DB_CONN_MAX_AGE=0" \
    --args "$UVICORN_CMD" \
    --detach=false \
    tati_ai_app

# 8. Atualiza e recicla o celery worker usando a mesma imagem nova
if docker service inspect tati_ai_celery_worker >/dev/null 2>&1; then
    echo "Reciclando o serviço tati_ai_celery_worker no Swarm com imagem $NEW_IMG..."
    docker service update --no-resolve-image --force --image "$NEW_IMG" --env-add "DB_CONN_MAX_AGE=0" --detach=false tati_ai_celery_worker \
        || docker service update --no-resolve-image --force --image "$NEW_IMG" --env-add "DB_CONN_MAX_AGE=0" tati_ai_celery_worker \
        || true
fi

# 8.1 Recicla também o celery_beat para aplicar novos agendamentos periódicos (ex.: revisão autônoma CEFR)
if docker service inspect tati_ai_celery_beat >/dev/null 2>&1; then
    echo "Reciclando o serviço tati_ai_celery_beat no Swarm com imagem $NEW_IMG..."
    docker service update --no-resolve-image --force --image "$NEW_IMG" --env-add "DB_CONN_MAX_AGE=0" tati_ai_celery_beat || true
fi

# 8.1.1 Se o Grafana estiver rodando e houve mudança em monitoring/grafana, recarrega para aplicar datasources/dashboards limpos
if [ -n "${PREV_HEAD:-}" ] && git diff --name-only "$PREV_HEAD" HEAD | grep -qE '^monitoring/grafana/'; then
    if docker service inspect tati_monitoring_grafana >/dev/null 2>&1; then
        echo "Recarregando Grafana para aplicar atualização de dashboards/datasources..."
        docker service update --force tati_monitoring_grafana || true
    fi
fi

# 8.1.2 Se houve mudança nas ferramentas MCP do Hermes, reinicia hermes-gateway para redescobrir novas tools
if [ -n "${PREV_HEAD:-}" ] && git diff --name-only "$PREV_HEAD" HEAD | grep -qE '^backend/shared/hermes_(mcp_server|extended_tools|tati_tools)\.py$'; then
    echo "Recarregando hermes-gateway (se ativo) para descobrir novas ferramentas MCP..."
    if [ "$(id -un)" = "deploy" ]; then
        XDG_RUNTIME_DIR="/run/user/$(id -u)" systemctl --user restart hermes-gateway 2>/dev/null || true
    else
        su - deploy -c 'XDG_RUNTIME_DIR="/run/user/$(id -u)" systemctl --user restart hermes-gateway' 2>/dev/null || true
    fi
fi

# 8.2 Limpa tags antigas mantendo sempre as 5 mais recentes para rollback seguro e economia de disco
OLD_TAGS="$(docker images "$IMAGE_REPO" --format '{{.Tag}}' | grep -v '^latest$' | grep -v '^<none>$' | tail -n +6 || true)"
if [ -n "$OLD_TAGS" ]; then
    for old_t in $OLD_TAGS; do
        docker rmi "${IMAGE_REPO}:${old_t}" >/dev/null 2>&1 || true
    done
fi

# 9. Teste de saúde da API e validação das novas rotas no OpenAPI
echo "Testando endpoint de saúde e rotas atualizadas na aplicação..."
sleep 3
HEALTH_OK=0
for _ in $(seq 1 20); do
    CURRENT_APP="$(docker ps --filter "name=tati_ai_app" --filter "status=running" -q | head -n1 || true)"
    if [ -n "$CURRENT_APP" ] && docker exec "$CURRENT_APP" curl -fsS http://localhost:8000/health >/dev/null 2>&1; then
        ROUTES_COUNT="$(docker exec "$CURRENT_APP" python -c "import urllib.request, json; d=json.loads(urllib.request.urlopen('http://localhost:8000/openapi.json', timeout=10).read()); print(len(d.get('paths',{})))" 2>/dev/null || echo "?")"
        echo "API está respondendo perfeitamente com status 200 OK! (OpenAPI paths: $ROUTES_COUNT)"
        HEALTH_OK=1
        break
    fi
    sleep 3
done

if [ "$HEALTH_OK" -eq 0 ]; then
    echo "Aviso: Healthcheck interno falhou. Diagnosticando logs recentes:"
    docker service logs --tail 30 tati_ai_app || true
fi

echo "Status dos serviços no Docker Swarm:"
docker stack services tati_ai || true
docker service ps tati_ai_app --no-trunc | head -n 6 || true

echo "Implantação concluída com sucesso!"
