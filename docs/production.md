# Production implementation and operations

## Gap matrix used for implementation

| Requirement | Before | Current status | Implementation |
| --- | --- | --- | --- |
| Blood / Bio-AI context | Present | COMPLETE | Canonical provider DTOs, minimal HealthContext, evidence |
| General health isolation | Present | COMPLETE | LLM-only general path; no personal/document retrieval |
| Health Scenario | Placeholder flag | COMPLETE | Composite provider + deterministic engine + evidence |
| Nutrition validation | Missing | COMPLETE | Candidate model + deterministic policy engine |
| Ask Cura | Missing | COMPLETE | Validated identifier-only `context_ref` and context endpoint |
| Pre/post safety | Partial | COMPLETE for defined policy | Pre-gate, post-review, critical-status escalation |
| Numeric grounding | Dead code | COMPLETE | Personal LLM output validated with deterministic fallback |
| Structured LLM output | Missing | COMPLETE | JSON Schema when supported; parse failures are internal; one repair retry; deterministic fallback |
| Jev orchestration | Chat-completion JSON prompt | COMPLETE | OpenRouter typed Decisions API + CURA validation + deterministic fallback |
| Conversation meaning | Topic only | PARTIAL | Semantic state/report/topic persistence; no fact caching |
| Production auth | Missing | COMPLETE for shared-secret JWT | JWT provider; OIDC/JWKS remains deployment-specific |
| Redis controls | Missing | COMPLETE when configured | Rate limit/idempotency; bounded dev fallback |
| SSE | Missing | COMPLETE | `/api/chat/stream` emits `progress` stages then `complete`/`answer` |
| Cura PostgreSQL | Models only | COMPLETE, not live-verified | Alembic baseline; separate DB guard |
| SuperShyft canonical API | DB bridge | DEFERRED | Awaiting canonical upstream API contract |
| Native provider token streaming | Missing | CONFIGURED | `/api/chat/stream` emits `token` events when `CHAT_STREAMING_MODE=tokens_answer` and the question is outside the high-risk list. `complete_only` sends the checked answer only. The same gate covers native chat and LangGraph. |
| Clinical validation | Not in scope | DEFERRED | Requires clinical governance outside software tests |

## Production environment

```dotenv
APP_ENV=production
AUTH_PROVIDER=supershyft_jwt
AUTH_JWT_SECRET=use-a-secret-manager
AUTH_JWT_ISSUER=https://your-supershyft-issuer
AUTH_JWT_AUDIENCE=cura
DEV_AUTH_HEADER=false

DATABASE_URL=postgresql+psycopg://cura_app:...@cura-db/cura
HEALTH_PROVIDER=supershyft
SUPERSHYFT_DATABASE_URL=postgresql+psycopg://read_only:...@supershyft-db/supershyft

REDIS_URL=redis://redis:6379/0
REDIS_REQUIRED=true
ENABLE_LLM=true
# Required for Explore My Health. The code default is false. Tests keep it false.
MEMBER_SNAPSHOT_ENABLED=true
# Non-document chat uses LangGraph only when this is true. The code default is false.
LANGGRAPH_NON_DOCUMENT=true
LLM_PROVIDER=openrouter
OPENROUTER_API_KEY=use-a-secret-manager
OPENROUTER_BASE_URL=https://openrouter.ai/api
JEV_ENABLED=true
JEV_MODEL=typesafe/jev-1.13
MEDICAL_LLM_MODEL=openai/gpt-4o-mini
```

Secrets belong in a secret manager, never a tracked `.env`.

`OPENROUTER_BASE_URL` remains the normal `/api` base used by the medical
LLM. The Jev adapter derives OpenRouter's official
`/api/alpha/decisions` endpoint; no second API key or configuration system is
required.

## Runtime deployment without containers

Supported runtime: Python 3.13 and Node.js 22 for the frontend build. Node is
needed only to build `frontend/dist`. The API process does not need Node.

Deploy from a clean checkout of the release commit. Install locked backend
dependencies, run Alembic against the CURA application database (never the
SuperShyft database), and start uvicorn. Build the frontend with the
deployment `VITE_*` values and serve `frontend/dist` from the reverse proxy.
Keep tests, evaluation scripts, and governance documents in Git. Do not copy
`.venv`, `node_modules`, `backend/var`, local databases, or upload caches onto
the server from a developer machine.

```bash
cd backend
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 4 --proxy-headers --no-server-header
```

```bash
cd frontend
npm ci
npm run build
```

The reverse proxy terminates HTTPS, forwards `/api/` to `127.0.0.1:8000`, and
serves the frontend build as static files. Do not buffer
`POST /api/chat/stream`. Set the proxy timeout above the model timeout.
Supervise the API, `scripts/document_worker.py`, and the daily
`scripts/purge_expired.py` with the same environment file. Inject secrets at
runtime. Keep PostgreSQL, Redis, and uploaded documents on durable storage
outside the application directory.

Before traffic, check `/health/live`, `/health/ready`, authentication, an
authorised member read, one chat, and the document worker. See operations and
security. `LANGGRAPH_NON_DOCUMENT` selects the non-document LangGraph path.
Uploaded-document turns keep their existing execution path. Do not infer the
live flag from a checkout. The code defaults for `ENABLE_LLM`,
`LANGGRAPH_NON_DOCUMENT`, and `MEMBER_SNAPSHOT_ENABLED` are false. A developer
`.env` is not the production process. Inspect the server environment before
calling those flags enabled. Explore My Health stays empty when
`MEMBER_SNAPSHOT_ENABLED` is false, because `GET /api/health-explanation/view`
returns 404.

Before traffic is enabled, verify the production configuration, image build,
migration status, readiness, authentication, authorised member data access,
chat/SSE, and the configured document worker. See the operations and security
documents. The `LANGGRAPH_NON_DOCUMENT` deployment flag selects the existing
non-document LangGraph path; uploaded-document paths retain their existing
execution behavior. Do not infer the live flag from a source checkout.

## Migrations and startup

```bash
cd backend
python -m pip install -r requirements.txt
alembic -c alembic.ini upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

For local development:

```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

Frontend:

```bash
cd frontend
npm install
npm run build
npm run dev
```

## Verification

```bash
cd backend
./.venv/bin/python -m pytest tests -q
cd ../frontend && npm run build
```

## Manual credential rotation (operators)

Do this outside the application. Cura cannot rotate provider secrets from code.

1. Rotate the OpenRouter API key.
2. Rotate the SuperShyft read-only database password.
3. Revoke the previous credentials.
4. Replace production secret-manager values (`OPENROUTER_API_KEY`, `SUPERSHYFT_DATABASE_URL`, `AUTH_JWT_SECRET`, `DOCUMENT_ENCRYPTION_KEY`).

## SuperShyft database role

Application-level `SELECT`-only checks are defense in depth. Production credentials must be a database role with:

- SELECT only
- no INSERT / UPDATE / DELETE
- no DDL (`CREATE` / `ALTER` / `DROP`)
- no schema modification

## Document retention

Uploaded PDFs are owner-scoped. `DOCUMENT_RETENTION_DAYS` defaults to 60, counted from upload. `CONVERSATION_RETENTION_DAYS` defaults to 60, counted from the last update. `HEALTH_DATA_CACHE_SECONDS` and `MEMBER_SNAPSHOT_TTL_SECONDS` default to 1200 (20 minutes). Those caches expire; they do not delete SuperShyft records. Production local storage requires `DOCUMENT_ENCRYPTION_KEY`. Durable extraction jobs are stored in `processing_jobs` and drained on startup.

The daily purge is not active until operations install and enable the timer in `docs/operations.md` and a successful run is visible in `journalctl -u cura-purge.service`. Do not enable it until the retention values on the server have been checked and a dry review of eligible rows is done. Database backups, OpenRouter logs, and Redis persistence files are outside this purge. Provider training-deny is not a claim of zero retention.

## API inventory

Product routes are under `/api`. Older chat aliases remain.

| Method | Path | Used by |
| --- | --- | --- |
| POST | `/api/auth/session` | SuperShyft host, optional cookie |
| POST | `/api/chat`, `/api/chat/stream` | Load tests; the web app uses stream |
| POST | `/cura/chat`, `/cura/chat/stream` | Older clients; same handlers |
| POST, GET | `/api/conversations` | New chat and the sidebar |
| GET, DELETE | `/api/conversations/{id}` | Open and delete a thread |
| POST | `/api/conversations/{id}/rewind` | Edit a sent message |
| POST | `/api/feedback` | Answer rating |
| GET | `/api/me` | Home profile and capabilities |
| GET | `/api/me/biomarkers-overview` | Marker sheet |
| GET | `/api/me/health-overview` | Fallback when the snapshot view is absent |
| GET | `/api/me/health-overview/{category_id}` | Same fallback, one category |
| GET | `/api/health-explanation/view` | Explore My Health |
| POST | `/api/health-explanation/refresh` | Rebuild the snapshot overview |
| POST, GET | `/api/documents` | Upload and list |
| GET, DELETE | `/api/documents/{id}` | Status and delete |
| GET | `/api/documents/{id}/facts` | Review extracted values |
| GET | `/api/documents/{id}/pages/{page}` | Source page |
| POST | `/api/voice/transcribe` | Microphone |
| GET | `/api/context/{type}/{id}` | Host validation of a tapped card |
| GET | `/api/health`, `/health` | Configuration probes |
| GET | `/health/live`, `/health/ready` | Process checks |
| GET | `/metrics` | Prometheus, bearer token when `METRICS_TOKEN` is set |

These routes were removed in `9c56185` and are not part of the web app. Confirm with the SuperShyft team before treating that as safe for every deployed client:

- `GET /api/capabilities`
- `GET /api/health-snapshot`
- `GET /api/me/body-systems`
- `GET /api/me/bio-ai-risks`
- `GET /api/me/goals`
- `PUT /api/me/goals`
- `GET /api/health-explanation/overview`
- `GET /api/health-explanation/categories/{category_id}`
- `GET /api/health-explanation/findings/{finding_id}`

## Rollback

Do not move existing tags. To return the API surface to the pre-cleanup commit, check out `cura-2.0-pre-api-cleanup` (`db1f375`) and redeploy that commit. `cura-2.0-production-release` remains the earlier native-deploy tag. `cura-2.0-post-api-cleanup` is the cleanup commit.

## Streaming

`POST /api/chat/stream` emits `status` then `complete` after the full safety/grounding pipeline. It is not native token streaming.

## Auth pairing

Startup always refuses `AUTH_PROVIDER=mock` with `HEALTH_PROVIDER=supershyft` when `APP_ENV=production`, even if `ALLOW_MOCK_AUTH_WITH_REAL_HEALTH=true`. Development/test may opt in with that flag plus `MOCK_USER_ID`.

## Security invariants

- Production never trusts `X-Cura-User-Id`.
- `context_ref` never accepts medical values.
- Every provider query is scoped by the authenticated principal.
- SuperShyft SQL is parameterized and SELECT-only.
- PDFs are owner-scoped and treated as untrusted evidence.
- The LLM has no provider, SQL, filesystem, credential, or identity access.
- Recommendations are not visible until deterministic policy approval.
- Current health facts are never sourced from conversation memory.

## Known limitations

These are current product limits. They are not resolved.

- A first message that only names a biomarker or assessment, without wording that it is the member's own result, can be answered as general education.
- That general explanation can use a teaching score, such as 60, which is not the member's score.
- Closing a chat with a short phrase such as "enough" or "ok" can start a new greeting instead of ending the conversation.
- Informal and Hinglish first turns are less reliable than an explicit "what is my …" question.

## Assistant quality flag

`ASSISTANT_QUALITY_V2` (default true) enables operation metadata, diagnosis-restraint
retrieval, JSON Schema structured output, and the answer-quality gate. Set
`ASSISTANT_QUALITY_V2=false` to roll back those paths without reverting Jev,
safety, or SuperShyft isolation. `LLM_JSON_SCHEMA_OUTPUT=false` keeps JSON-object
mode without a strict schema.

`OPENROUTER_DATA_COLLECTION_DENY` is not zero retention. Production personal-health
LLM should set `OPENROUTER_ZERO_DATA_RETENTION=true` only after confirming the
gateway's ZDR-eligible providers, and `REQUIRE_ZDR_FOR_PERSONAL_HEALTH=true` to
fail closed when that policy is missing.
