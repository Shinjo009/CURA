# Operations

## Run

From a clean checkout, on the server, without a container:

```
cd backend
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/alembic upgrade head
WEB_CONCURRENCY=4 .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers ${WEB_CONCURRENCY:-4} --proxy-headers --no-server-header
```

## SuperShyft reconciliation

This is a read-only check. It does not migrate, update, or delete health rows, and it does not change which stored column CURA displays.

From `backend/`, with a read-only SuperShyft role and the authorised numeric test member ids:

```
SUPERSHYFT_DATABASE_URL='postgresql://reader@host:5432/supershyft' \
  .venv/bin/python scripts/reconcile_supershyft.py --user-ids 101,102
```

The script prints one JSON report. Each biomarker lists the `blood_parameters` value, the `digital_data` value, and the CURA value, with report id and date. Bio-AI rows list the stored score, classification, and metabolic age beside the value CURA copies. Exit 0 means every compared field matches. Exit 1 means the JSON contains a discrepancy. Exit 2 means the URL or member ids were missing, or the read failed. A missing URL does not invent rows.

Do not point `DATABASE_URL` at the SuperShyft database. Do not run `alembic` against it.

Document jobs use the same environment:

```
cd backend
.venv/bin/python scripts/document_worker.py
```

Run the API as a supervised process (systemd or an equivalent). Restart the process after a deploy. Wire the reverse proxy to `GET /health/live` and `GET /health/ready`. Terminate HTTPS at the proxy. Proxy `POST /api/chat/stream` without buffering, and allow the request to run at least as long as `LLM_TIMEOUT_SECONDS`. Logs go to the process supervisor. The production environment file must set `ENABLE_LLM=true`, `LANGGRAPH_NON_DOCUMENT=true`, and `MEMBER_SNAPSHOT_ENABLED=true`. Those three default to false in code. Explore My Health needs the snapshot flag. Confirm the values on the server. A local `.env` does not prove them.
Dependencies are pinned in `backend/requirements.lock`. To update them, edit
`requirements.txt` and run `pip-compile --strip-extras --no-header --output-file=requirements.lock requirements.txt`.

## Document workers

Outside development the API only queues uploaded documents (`DOCUMENT_WORKER_MODE=external`).
Run one or more workers with the same environment as the API:

```
cd backend
.venv/bin/python scripts/document_worker.py
```

Workers claim jobs atomically, so several can run at once. If a worker dies, its job is
picked up again after `DOCUMENT_JOB_LEASE_SECONDS`. After `DOCUMENT_JOB_MAX_ATTEMPTS`, the job
and its document are marked failed and the member sees a "please upload again" message.

## Capacity controls

| Setting | Default | Meaning |
| --- | --- | --- |
| `WEB_CONCURRENCY` | 4 | Uvicorn worker processes |
| `MAX_IN_FLIGHT_CHATS` | 32 | Chats a single process handles at once. Beyond this, Cura returns 429 with a `Retry-After` header |
| `WORKER_THREADS` | 64 | Thread pool for sync handlers. Keep it above `MAX_IN_FLIGHT_CHATS` × 2, because streaming uses an extra thread |
| `LLM_TIMEOUT_SECONDS` | 30 | Model call timeout. The safe fallback answer is used after it |
| `MEMBER_DAILY_TOKEN_BUDGET` | 0 | Daily model tokens per member. 0 means no limit |

Set these from the load test (`scripts/load/chat_mix.js`, run with k6), not by guesswork.

## Metrics and alerts

`GET /metrics` serves Prometheus metrics. Set `METRICS_TOKEN` and scrape it with that bearer token.

| Metric | Suggested alert |
| --- | --- |
| `cura_http_request_seconds{route="/api/chat"}` | p95 above 8 s for 10 min |
| `cura_http_requests_total{status=~"5.."}` | over 1% of requests for 5 min |
| `cura_chat_total{fallback="yes"}` | over 5% of chats for 15 min |
| `cura_chat_shed_total` | any sustained increase (add capacity) |
| `cura_safety_flags_total{flag="safety_classifier_unavailable"}` | any increase (the safety model is down) |
| `cura_stage_seconds` | breakdown by stage (jev, retrieval, llm, validation, compose) |
| `cura_llm_cost_usd_total` | daily spend above budget (monthly spend alert, plan 6.7) |

## Logs

Uvicorn writes to standard output. Production keeps those lines in the service journal (`journalctl -u cura`). There is no separate application log file or log-rotation setting in this repository. Journal retention is a server decision (`journald.conf`, `SystemMaxUse` and `MaxRetentionSec`) and needs infrastructure approval.

Production chat lines record a hash of the member id, the conversation id, intent, and timings. They do not record the question, the answer, measurements, or the raw member id. The development trace (`cura.trace`) and response-trace files are written only when `APP_ENV=development` and, for the files, `RESPONSE_DIAGNOSTICS=true`. Both default off. Leave `RESPONSE_DIAGNOSTICS` and `CURA_MODEL_ROUTING_DEBUG` unset in production.

## Backups

Deleting a row in CURA does not delete that row from a database backup. How long backups are kept, and whether they are encrypted, is an infrastructure decision. Do not delete production backups from this application.

## Scheduled jobs

Documents are eligible 60 days after creation. Conversations are eligible 60 days after `updated_at`. A new message moves `updated_at` forward. The purge deletes the CURA row, cascaded messages, extracted document facts, page chunks, feedback, and the stored file. It does not delete SuperShyft records, Redis idempotency keys, application logs, or provider logs. A row exactly 60 days old is kept, because the comparison is strictly older than the cutoff.

Run the existing script once a day at 02:00 in the server timezone. It is not running in production until this timer is enabled on that machine.

```
sudo useradd --system --home /opt/cura --shell /usr/sbin/nologin cura || true
sudo tee /etc/systemd/system/cura-purge.service >/dev/null <<'EOF'
[Unit]
Description=CURA daily retention purge
After=network.target

[Service]
Type=oneshot
User=cura
Group=cura
WorkingDirectory=/opt/cura/backend
EnvironmentFile=/opt/cura/backend/.env
ExecStart=/opt/cura/backend/.venv/bin/python scripts/purge_expired.py
NoNewPrivileges=true
PrivateTmp=true
EOF
sudo tee /etc/systemd/system/cura-purge.timer >/dev/null <<'EOF'
[Unit]
Description=Run CURA retention purge daily at 02:00

[Timer]
OnCalendar=*-*-* 02:00:00
Persistent=true
Unit=cura-purge.service

[Install]
WantedBy=timers.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now cura-purge.timer
systemctl status cura-purge.timer
journalctl -u cura-purge.service -n 50
```

`Persistent=true` runs a missed job after the machine was off. `Type=oneshot` does not overlap with itself. Adjust `WorkingDirectory`, `User`, and `EnvironmentFile` to the real deploy paths. The same `.env` as the API supplies the database URL and the 60-day settings.

Before calling automated deletion active, on the server: confirm `User=cura`, confirm `EnvironmentFile` is the production env, run `sudo systemctl start cura-purge.service` once, then `systemctl status cura-purge.service` and `journalctl -u cura-purge.service` show success. A failed run stays in the journal; it does not page anyone by itself. Automated deletion is not active until that check has been done on the production host. Redis persistence (`appendonly`, RDB snapshots) is also a server setting. Keys expire on their TTL, but a Redis dump can hold a copy until the next rewrite.

- Document and conversation retention use `DOCUMENT_RETENTION_DAYS` and
  `CONVERSATION_RETENTION_DAYS`.
- Terminal processing-job and operational-audit retention are disabled by
  default. Set `PROCESSING_JOB_RETENTION_DAYS` or `AUDIT_RECORD_RETENTION_DAYS`
  only after the applicable operational, medical-safety, and legal retention
  policies are approved.
