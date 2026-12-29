# Teacher Tati AI — `backend_2/` (Django 5 + Django REST Framework)

Implementação padronizada em **Django 5 + Django REST Framework (DRF) + ADRF + Django Channels + Celery + Redis + PostgreSQL 18 (`pgvector`)**, migrada de forma incremental a partir de `backend/` (Django Ninja) com **100% de compatibilidade de contratos HTTP, SSE, WebSockets e Hermes Agent**.

---

## Status de Implementação

| Status | Escopo |
| :--- | :--- |
| **Implementado** | 442/442 rotas HTTP (montagem tripla `/`, `/api/`, `/api/v1/` com barra final opcional), 5/5 rotas WebSocket (`/chat/ws`, `/ws/chat`, `/notifications/ws`, `/ws/notifications`, `/payments/ws`), SSE (`/realtime/stream`, `/realtime/presence-sync`, `/chat/message/stream`, `/cefr/admin/extract-topics/stream`, `/dashboard/students/<username>/insight/stream`), 64 tools MCP JSON-RPC 2.0 do Hermes, `/agent/*` (12 rotas), 39 modelos Django + 19 migrations históricas intactas, 19 tasks Celery + 10 agendamentos Beat, Schema OpenAPI 3 (`/docs`, `/openapi.json` com 0 erros e 0 avisos), suíte de 69 testes validada em SQLite e PostgreSQL 18 + `pgvector`. |
| **Em desenvolvimento** | Validação manual final em staging/local antes do cutover de produção na VPS. |
| **Planejado** | Cutover imutável na VPS (`docker-stack.yml` apontando imagem construída a partir de `backend_2/Dockerfile`), encerramento de exposição pública da porta `5432`, migração definitiva WAHA → Evolution API. |
| **Depreciado** | Camada HTTP baseada em `django-ninja` em `backend/` (mantida congelada em `main` apenas até validação final do cutover). |

---

## 1. Arquitetura e Padrão DRF

```text
backend_2/
├── app/
│   ├── settings/           # base.py, development.py, production.py, test.py
│   ├── asgi.py             # ProtocolTypeRouter (HTTP + WS OriginValidator + Lifespan)
│   ├── celery.py           # Celery 5 + 10 agendamentos Beat
│   ├── exceptions.py       # custom_exception_handler (garante `detail` string p/ frontend/hub-core)
│   ├── middleware.py       # NormalizePath, RateLimit, Performance, StructuredLogging/Audit
│   ├── routing_utils.py    # compat_path + OptionalSlashRouter (`/?` sem redirect 301)
│   ├── schema.py           # TatiAutoSchema (OpenAPI 3 limpo, operationId único)
│   ├── urls.py             # Montagem tripla (/api/v1/, /api/, /) + protected_media_serve
│   ├── views.py            # Probes async (/health coalesced, /, /metrics, /metrics/prometheus, /app/version)
│   └── tests/              # Testes de sistema, middleware, segurança e integridade dos 39 modelos
├── apps/
│   ├── authentication/     # JWT, Refresh, 2FA, Google OAuth, Perfil, Permissões RBAC
│   ├── users/              # XP, Streak, Vocabulário, Trilhas de Aprendizagem, Avatar
│   ├── activities/         # Flashcards/SRS, Módulos, Podcasts, Games, News, Gramática, Speech (ADRF), Exames, Hub, Catálogo, CEFR Admin
│   ├── chat/               # Chat IA (ADRF + SSE), TTS/STT, Nivelamento, Simulações, ChatConsumer WS, RAG
│   ├── dashboard/          # Overview, Alunos (+ SSE), Exames, Conteúdo (ViewSets + APIViews), Trilhas, Hermes MCP/Bridge, `/agent/*`, RAG Materials, WhatsApp/WAHA/Evolution
│   ├── notifications/      # Notificações in-app, WebPush VAPID, E-mail, Cron HMAC, NotificationConsumer WS, SSE Realtime
│   └── payments/           # Mercado Pago PIX, Checkout Pro, Assinaturas, Reembolso 7 dias, Webhook HMAC
├── shared/                 # Exceções de domínio (`DomainHttpError`), async_db, cache, integrações Fernet, Hermes/Phase2
├── scripts/                # `benchmark_ninja_vs_drf.py` (benchmark reproduzível Ninja vs DRF)
├── requirements/           # `base.txt` e `dev.txt` (dependências enxutas e auditadas)
├── Dockerfile              # Build imutável para produção
├── entrypoint.sh           # Inicialização ASGI (Uvicorn)
└── worker-entrypoint.sh    # Inicialização Celery Worker / Beat
```

### Decisões Arquiteturais Registradas

1. **Escolha criteriosa de Views DRF:**
   - `rest_framework.views.APIView` para orquestração de serviços, fluxos multi-etapas, SSE e rotas com múltiplos aliases HTTP.
   - `adrf.views.APIView` exclusivamente para endpoints com I/O externo assíncrono (`chat`, `simulations`, `speech`), sem bloquear o event loop.
   - `rest_framework.viewsets.ViewSet` + `OptionalSlashRouter` para CRUDs uniformes (`simulations`, `games`, `news` em `apps/dashboard/views/content.py`).
   - FBVs restritas a probes assíncronas de baixíssimo overhead (`/health`, `/`, `/metrics*`, `/app/version`) e streams SSE (`/realtime/*`).
2. **Sem `SessionAuthentication` no DRF:** evita erros de CSRF em clientes SPA (`frontend/`, `hub-site/`), mobile Flutter, Hermes Agent e webhooks externos.
3. **Sem paginação global no DRF (`DEFAULT_PAGINATION_CLASS = None`):** preserva listas puras e envelopes JSON exatos esperados pelo frontend.
4. **Preservação do Banco e Migrations:** 39 modelos (29 `managed=False`, 10 `managed=True`) e todas as 19 migrations históricas mantidas intactas para compartilhamento seguro com o PostgreSQL 18 de produção sem reexecutar `activities.0006`.
5. **Segurança Endurecida:**
   - WebSocket `OriginValidator` (`ALLOWED_HOSTS + CORS_ALLOWED_ORIGINS + ALLOWED_FRONTEND_ORIGINS`) contra CSWSH.
   - Validação de `token_version` + rejeição de refresh tokens nos consumers WebSocket (`ChatConsumer`, `NotificationConsumer`) e SSE (`/realtime/*`).
   - Bloqueio de uploads `.svg` (Stored XSS) em `/flashcard-assets/*` e `/dashboard/flashcards/*` + sandbox `Content-Security-Policy` em `protected_media_serve`.
   - Sanitização anti path-traversal e limites explícitos de upload (`/cefr/admin/upload-material` 50 MB, `/admin/premium/upload` 100 MB, `/dashboard/trails/video/upload-manual` 100 MB).
   - Correção de IDOR + probing em `/catalog/checkout/<payment_id>/status`.
   - Bloqueio de escalação sandbox → produção em `/payments/sandbox/simulate-approve` e `/payments/mercadopago/webhook` quando `MP_SANDBOX_MODE=False`.
   - SSRF redirect hardening (`follow_redirects=False`) em `shared/agent_phase2_service.py`.

---

## 2. Execução Local (Desenvolvimento)

### Modo Híbrido Recomendado no Windows (Docker Infra + Uvicorn Local)

1. Suba os containers de infraestrutura (`tati_ai_db_dev`, `tati_ai_redis`, `tati_ai_hermes`, `tati_ai_evolution`):
   ```powershell
   docker compose -f docker-compose.backend2.yml up -d db redis hermes evolution
   ```
2. Instale dependências no `.venv`:
   ```powershell
   .\.venv\Scripts\pip.exe install -r backend_2\requirements\dev.txt
   ```
3. Inicie a API ASGI em `http://0.0.0.0:8000`:
   ```powershell
   $env:DJANGO_SETTINGS_MODULE="app.settings.development"
   $env:USE_LOCAL_DB="true"
   $env:POSTGRES_HOST="127.0.0.1"
   $env:REDIS_URL="redis://127.0.0.1:6379/0"
   $env:CELERY_BROKER_URL="redis://127.0.0.1:6379/0"
   $env:HERMES_API_URL="http://127.0.0.1:8642"
   $env:EVOLUTION_API_URL="http://127.0.0.1:8080"
   .\.venv\Scripts\uvicorn.exe app.asgi:application --app-dir backend_2 --host 0.0.0.0 --port 8000
   ```
   > **Nota Windows:** em automações/terminais compartilhados no Windows, evite `--reload` (o supervisor `BaseReload` dispara `CTRL_C_EVENT` no grupo de processos do console).

4. Celery Worker e Beat (em terminais separados, quando necessário):
   ```powershell
   $env:DJANGO_SETTINGS_MODULE="app.settings.development"
   .\.venv\Scripts\celery.exe -A app --workdir backend_2 worker -l info --pool=solo
   .\.venv\Scripts\celery.exe -A app --workdir backend_2 beat -l info
   ```

---

## 3. Testes Automatizados e Benchmark

```powershell
# 1. Verificação estática e validação OpenAPI 3 (0 warnings / 0 errors)
$env:DJANGO_SETTINGS_MODULE="app.settings.test"
.\.venv\Scripts\python.exe backend_2\manage.py check
.\.venv\Scripts\python.exe backend_2\manage.py spectacular --validate --fail-on-warn --file NUL

# 2. Suíte completa rápida (SQLite :memory: — 69 testes)
$env:DJANGO_SETTINGS_MODULE="app.settings.test"
.\.venv\Scripts\python.exe backend_2\manage.py test app apps.authentication apps.users apps.dashboard apps.chat apps.activities apps.notifications apps.payments --noinput -v 2

# 3. Suíte completa em PostgreSQL 18 + pgvector real (69 testes, inclui ArrayField e tabelas raw SQL)
$env:DJANGO_SETTINGS_MODULE="app.settings.test"
$env:TEST_USE_POSTGRES="true"
$env:USE_LOCAL_DB="true"
$env:POSTGRES_HOST="127.0.0.1"
.\.venv\Scripts\python.exe backend_2\manage.py test app apps.authentication apps.users apps.dashboard apps.chat apps.activities apps.notifications apps.payments --noinput -v 2

# 4. Benchmark reproduzível backend/ (Ninja) vs backend_2/ (DRF)
.\.venv\Scripts\python.exe backend_2\scripts\benchmark_ninja_vs_drf.py
```

---

## 4. Documentação da API e Contratos Críticos

- **Swagger UI:** `http://localhost:8000/docs` (ou `/api/v1/docs`)
- **OpenAPI 3 JSON:** `http://localhost:8000/openapi.json`
- **Hermes MCP JSON-RPC 2.0 (64 tools):** `POST /dashboard/config/hermes/mcp` (`Authorization: Bearer <HERMES_API_KEY>` ou `X-Hermes-Key` + `X-Hermes-Profile`)
- **Hermes Tool Bridge:** `POST /dashboard/config/hermes/tool-bridge`
- **Taty's Agent REST API:** `/agent/*` (12 endpoints)
- **WebSockets:** `/chat/ws`, `/ws/chat`, `/notifications/ws`, `/ws/notifications`, `/payments/ws` (subprotocolo `['access_token', '<jwt>']`)
- **SSE Realtime:** `/realtime/stream`, `/realtime/presence-sync`

Para o plano detalhado de deploy e cutover em produção na VPS, consulte [`docs/CUTOVER_AND_DEPLOY.md`](./docs/CUTOVER_AND_DEPLOY.md).


---

## 5. Resultados Reais do Benchmark (`backend/` Ninja vs `backend_2/` DRF)

Medido na mesma máquina local (1 worker Uvicorn, `DEBUG=False`, `ENABLE_RATE_LIMIT=false`, mesmo PostgreSQL 18 + Redis 7, processos executados sequencialmente sem disputa de CPU via [`scripts/benchmark_ninja_vs_drf.py`](./scripts/benchmark_ninja_vs_drf.py)):

| Cenário / Endpoint | `backend/` (Ninja) RPS | `backend_2/` (DRF) RPS | `backend/` p50 / p95 (ms) | `backend_2/` p50 / p95 (ms) | Erros (Ninja / DRF) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Misto realista — 15 usuários simultâneos (300 reqs)** | 83.3 | **90.5 (+8.6%)** | 153.1 / 394.2 | **151.6 / 214.0 (-45.7% p95)** | **0 / 0** |
| **Misto sob estresse — 50 usuários simultâneos (600 reqs)** | 86.1 | **85.2 (-1.0%)** | 515.4 / 772.7 | **532.8 / 781.1** | **0 / 0** |
| `GET /health` (15 conc., 100 reqs) | 176.7 | 158.8 | 81.9 / 97.1 | 87.9 / 108.7 | 0 / 0 |
| `GET /activities/games` (15 conc., 100 reqs) | 117.4 | 99.0 | 119.5 / 142.2 | 128.6 / 283.8 | 0 / 0 |
| `GET /simulation/scenarios` (15 conc., 100 reqs) | 113.4 | 108.2 | 125.5 / 150.4 | 135.3 / 146.6 | 0 / 0 |
| `GET /activities/ranking` (15 conc., 100 reqs) | 119.2 | 94.0 | 123.6 / 141.4 | 128.0 / 328.0 | 0 / 0 |
| `GET /catalog` (15 conc., 100 reqs) | 88.1 | **108.3 (+22.9%)** | 133.6 / 319.6 | **134.9 / 156.2** | 0 / 0 |
| `GET /auth/me` (15 conc., 100 reqs) | 83.3 | 67.9 | 181.6 / 212.0 | 190.0 / 399.5 | 11 / **0** |

- **Memória RSS medida do worker Python `backend_2` (Uvicorn em execução):** **146.8 MB** (com folga ampla para a VPS de 6 GB RAM).
- **Conclusão de engenharia:** na carga mista real (15 a 50 usuários simultâneos), o DRF apresenta **paridade técnica plena com o Django Ninja** (inclusive **+8,6% de throughput e -45,7% no p95** a 15 usuários simultâneos com 0 erros). O fator dominante de latência é o I/O de banco/Redis, não a camada HTTP DRF.
