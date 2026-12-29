# Plano de Cutover e Deploy Imutável — `backend_2/` (VPS Produção)

**Infraestrutura alvo:** VPS Ubuntu 24.04 · 4 vCPU AMD EPYC 2.6 GHz · 6 GB RAM · 100 GB NVMe · Docker Swarm + Traefik v3.6 + PostgreSQL 18 (`pgvector`) + Redis 7 + Celery Worker/Beat + Hermes Agent + WAHA/Evolution + Grafana/Prometheus.

---

## 1. Checklist Obrigatório Pré-Cutover (Segurança & Integridade)

- [ ] **Manter `SECRET_KEY` / `JWT_SECRET_KEY` idênticas** à produção atual: segredos em `User.profile["staff_integrations"]` (Notion, HeyGen, Calendar, Hermes) são cifrados com Fernet derivado de `SECRET_KEY`.
- [ ] **Corrigir `GOOGLE_REDIRECT_URI` em `docker-stack.yml` (linhas 120 e 279):** alterar de `https://tati-ai.vercel.app/auth/google/callback` para `https://tati-ai-api.duckdns.org/auth/google/callback` (o SPA Vercel não possui rota de callback; o backend processa o callback e redireciona com token para o frontend).
- [ ] **Fechar porta pública `5432` do PostgreSQL** (`docker-stack.yml` serviço `db`): remover mapeamento externo `5432:5432` (ou restringir estritamente a `127.0.0.1:5432:5432` via túnel SSH quando necessário).
- [ ] **Rotacionar credenciais expostas no histórico:** substituir hash bcrypt hardcoded de Traefik/Prometheus por Docker Secrets / variável de ambiente rotacionada.
- [ ] **Validar variáveis de pagamento em produção:** confirmar `MP_SANDBOX_MODE=false`, `MP_WEBHOOK_SECRET` preenchido (em `DEBUG=False`, o webhook falha fechado com `401` sem secret) e `MP_ACCESS_TOKEN` de produção configurado.
- [ ] **Validar `ALLOWED_HOSTS` e `CORS_ALLOWED_ORIGINS`:** garantir `tati-ai-api.duckdns.org` em `ALLOWED_HOSTS` e `https://tati-ai.vercel.app`, `https://tati-hub.vercel.app` em `CORS_ALLOWED_ORIGINS` / `ALLOWED_FRONTEND_ORIGINS` (também usado pelo `OriginValidator` de WebSockets em `app/asgi.py`).
- [ ] **Backup lógico pré-cutover:** executar `pg_dump` do PostgreSQL 18 antes de atualizar os serviços Swarm.

---

## 2. Build Imutável (Eliminando `docker cp` / `docker commit`)

1. Construa e publique a imagem a partir de `backend_2/Dockerfile` com tag versionada imutável (ex.: `drf-v2.2.0`):
   ```bash
   docker build -f backend_2/Dockerfile -t ghcr.io/cai0sampai0/tati_ai:drf-v2.2.0 .
   docker push ghcr.io/cai0sampai0/tati_ai:drf-v2.2.0
   ```
2. Verifique antes do deploy que **não há migrations pendentes** no banco de produção:
   ```bash
   docker run --rm --network tati_ai_internal --env-file .env.prod \
     ghcr.io/cai0sampai0/tati_ai:drf-v2.2.0 \
     python manage.py showmigrations --plan
   ```
   > **Regra crítica:** todas as 19 migrations (`activities.0001..0007`, `dashboard.0001..0006`, `authentication.0001..0002`, `users.0001`, `chat.0001`, `notifications.0001`, `payments.0001`) devem constar como `[X]`. Nunca reexecute `activities.0006`.

---

## 3. Execução do Cutover (Zero-Downtime via Docker Swarm)

1. Atualize `APP_IMAGE_TAG=drf-v2.2.0` e aplique o stack (`app`, `celery_worker`, `celery_beat`):
   ```bash
   APP_IMAGE_TAG=drf-v2.2.0 docker stack deploy -c docker-stack.yml tati_ai
   ```
2. Monitore a convergência e os healthchecks:
   ```bash
   docker service ls
   docker service logs --tail 80 tati_ai_app
   docker service logs --tail 40 tati_ai_celery_worker
   ```
3. **Validação pós-cutover imediata (smoke tests em produção):**
   - `GET https://tati-ai-api.duckdns.org/health` → `200` (`Teacher Tati API (DRF)`)
   - Login + `GET /auth/me` + `GET /profile` no `tati-ai.vercel.app` e `tati-hub.vercel.app`
   - WebSockets `wss://tati-ai-api.duckdns.org/chat/ws` e `/notifications/ws` + SSE `/realtime/stream`
   - Hermes Agent em produção: `POST /dashboard/config/hermes/mcp` (`tools/list` → 64 tools) e `GET /agent/health`
   - Webhook Mercado Pago + Prometheus scrape `/metrics/prometheus` no Grafana

---

## 4. Plano de Rollback Imediato (< 60 segundos)

Como o esquema do PostgreSQL 18 e as 19 migrations permanecem 100% inalterados e compatíveis entre `backend/` e `backend_2/`, o rollback não requer nenhuma reversão de banco de dados:

```bash
# Reverte instantaneamente para a imagem anterior do backend Django Ninja
docker service update --rollback tati_ai_app
docker service update --rollback tati_ai_celery_worker
docker service update --rollback tati_ai_celery_beat
```
