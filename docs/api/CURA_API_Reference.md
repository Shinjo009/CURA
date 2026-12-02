# CURA API Reference

**Build:** `main` `b2d7c38` | **Audience:** SuperShyft backend, frontend, mobile, QA | **Base URL:** the deployed host. Paths below are absolute on that host. There is no CURA `/v1` prefix.

The field-level contract is `docs/api/openapi.json`, exported from the running FastAPI app. This document explains how to call it. Do not invent fields that are absent from that file.

## Shared rules

**Authentication.** Member routes use `get_principal`. Production sends `Authorization: Bearer <SuperShyft access JWT>`. The same token is accepted from the `cura_session` cookie after `POST /api/auth/session`. Development may use `AUTH_PROVIDER=mock` and `X-Cura-User-Id`. Production rejects mock auth and that header. `user_id`, phone, and email in a JSON body are dropped and never used as identity.

**Errors.** Application errors use:

```json
{"error": {"code": "UNAUTHORIZED", "message": "Authentication required", "details": {}}}
```

Codes include `VALIDATION_ERROR` (400), `UNAUTHORIZED` (401), `FORBIDDEN` (403), `CONSENT_REQUIRED` (403), `NOT_FOUND` (404), `AMBIGUOUS_DATA` (409), `RATE_LIMITED` (429), `OVERLOADED` (429, `Retry-After` header), `PROVIDER_UNAVAILABLE` (503), `VOICE_UNAVAILABLE` (503), `LLM_UNAVAILABLE` (503), `INTERNAL_ERROR` (500). FastAPI validation errors use its 422 body, not this envelope.

**Consent.** Only chat routes call `require_consent`. When consent is enforced and the current version is not accepted, chat returns 403 `CONSENT_REQUIRED` with `details.consent_version`. Other member reads do not require consent.

**Headers.** `Authorization` as above. `X-Request-Id` is optional and echoed into chat metadata. `Idempotency-Key` applies to both chat routes. `Content-Type: application/json` for JSON bodies. Document and voice uploads are `multipart/form-data`.

## Authentication and consent

### POST /api/auth/session

Creates an httpOnly cookie `cura_session` from the bearer token. Max age 8 hours. `Secure` is on outside development. `SameSite=lax`. Path `/`. Response: `{"status":"ok","user_id":"<subject>"}`. Requires a bearer token. No body. No consent. The CURA web app does not call this. A host may. 401 if the bearer is missing or invalid.

### GET /api/consent

Auth required. No body. Response fields: `version`, `notice`, `required`, `accepted`, `accepted_version`. `required` follows `consent_enforced()`. Reads the CURA consent table. No LLM. No SuperShyft read.

### POST /api/consent

Body: `version` (string, required), `accepted` (boolean, required), `language` (string, optional). Writes one consent row and returns the same shape as GET. The web app calls GET then POST only after chat returns `CONSENT_REQUIRED`, and only if the member confirms.

## Chat

### POST /api/chat and POST /cura/chat

`/cura/chat` is the same handler. Prefer `/api/chat`.

Body (`ChatRequest`, extra fields ignored):

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| message | string | required | The member's text |
| conversation_id | string or null | null | Existing thread. Omitted creates one inside the turn only when the service does so; the web app creates one first |
| language | string or null | null | Set when the member picked a language |
| language_mode | string | `auto` | `manual` when the app sends a chosen locale |
| document_ids | string[] | `[]` | Owned uploads to include |
| context_ref | object or null | null | See Context reference. Values are identifiers, not lab numbers |

Consent required when enforced. Rate limit and token budget apply. On success, 200 `ChatResponse`: `conversation_id`, `answer`, `evidence`, `follow_ups`, `recommendations`, `meta`, `provenance`, and optional `presentation`, `experience`, `testing_option`, `semantic`. `follow_ups` items have at least `text`. The full meta object is in OpenAPI. When public meta is enabled, meta is reduced to the public field set.

Side effects: reads SuperShyft when the question is personal, reads CURA conversations and documents, writes the user and assistant messages. May call the medical model when `ENABLE_LLM=true`. `LANGGRAPH_NON_DOCUMENT` selects the non-document graph. Both default false in code.

Idempotency: the same member, key, and body returns the stored response and sets `meta.cache_hit`. A different body with the same key is not a replay. The web app uses stream, not this route. Load tests post here.

### POST /api/chat/stream and POST /cura/chat/stream

Same request, consent, rate limit, and idempotency as `/api/chat`. Response is `text/event-stream` with `Cache-Control: no-cache` and `X-Accel-Buffering: no`. Each event is:

```
event: <name>
data: <json>

```

Order:

1. `status` — `{"state":"started","request_id":"...","streaming":"<mode>"}`.
2. Zero or more of `progress`, `preview`, `experience_block`, `token`.
3. Either `error`, or `complete` followed by `answer`.

`progress` carries a stage payload (`stage`, `message_key`, and related flags). `token` is `{"text":"..."}` only when the stream mode emits tokens. The production path runs the full pipeline and then emits `complete`. `complete` and `answer` are the same `ChatResponse` JSON. `error` is `{"code","message"}` and does not use the HTTP error envelope, because the stream has already started. A worker timeout emits `error` code `TIMEOUT`.

If the client disconnects, the worker is kept until it finishes so capacity is released and the turn can still be stored. Retry by sending the message again. Use `Idempotency-Key` to replay a finished turn: a cache hit emits `status`, one `progress` with stage `COMPLETE`, then `complete` and `answer`, and does not run the pipeline again.

Consent failure and rate-limit failure happen before the stream opens and use the JSON error envelope.

Example: `docs/api/examples/chat-stream.sse`. The progress stage names in that file are illustrative of the frame, not a guaranteed stage list for every turn.

## Conversations and feedback

All require auth. No consent check. They read and write the CURA database only.

| Method | Path | Body | Success | Frontend |
| --- | --- | --- | --- | --- |
| POST | `/api/conversations` | none | `ConversationDetail`: `id`, `title`, `messages` (empty), `suggested_questions` | First send, when no id exists |
| GET | `/api/conversations` | none | list of `{id,title,updated_at}` | Sidebar |
| GET | `/api/conversations/{conversation_id}` | none | `ConversationDetail` with messages. Suggestions only when there are no messages | Open a thread |
| DELETE | `/api/conversations/{conversation_id}` | none | `{"ok":true}` | Sidebar delete |
| POST | `/api/conversations/{conversation_id}/rewind` | `{"keep": <int >= 0>}` | `{"ok":true}` | Edit a sent message |
| POST | `/api/feedback` | `conversation_id`, `rating` required; `message_id`, `comment` optional. All strings | `{"ok":true}` | Rating control |

Another member's id returns not found. There is no pagination.

## Member reads

Auth required. No consent check. No medical-model call.

- `GET /api/me` — profile, capabilities, starters. Optional query `language`. Reads SuperShyft profile, blood, Bio-AI, lifestyle, and whether CURA goal rows exist. Home uses this.
- `GET /api/me/overview` — latest markers with history for the marker sheet. Built from the personal snapshot service, not MemberSnapshot.
- `GET /api/me/health-overview` — unified category list. Can call wording generation when the snapshot flag is off. The current Explore screen does not call it. It remains the data fallback.
- `GET /api/me/health-overview/{category_id}` — one category, or 404 `That health category has no results.` The current Explore screen does not call it.

## Explore My Health

### GET /api/health-explanation/view

Auth required. No body. Requires `MEMBER_SNAPSHOT_ENABLED=true`. Otherwise HTTP 404 `Member snapshot is disabled.` The code default is false.

Success is `HealthView`:

- `state`: `ready`, `partial`, or `unavailable`.
- `snapshot_version`, `schema_version`, `registry_version`, `built_at`.
- `availability` for blood and Bio-AI sources.
- Dates, `display_name`, `metabolic_age`, `metabolic_age_insight`.
- `measured_count`, `risk_count`.
- `overview`: category cards. Blood values are measured. Bio-AI items are predicted assessments, not diagnoses.
- `categories`: map of category id to detail, including findings.
- `findings`: map of finding id to one biomarker or assessment.
- `related_keys`, `suggested_questions`.

The web app loads this once. It does not call a per-category or per-finding route. Cache: server snapshot TTL is `member_snapshot_ttl_seconds` (default 1200 seconds, 20 minutes). The web client treats the view as fresh for five minutes. A missing report is `availability` plus `state` of `partial` or `unavailable`, not an invented zero.

Tapped questions: build a `context_ref` from ids in this payload (`marker_code`, `risk_code`, `report_id`, `category_id`, `finding_id`, `snapshot_version`) and send it on `POST /api/chat/stream` with the question text. Do not put the numeric result in the reference. The server loads the value for the authenticated member.

### POST /api/health-explanation/refresh

Auth required. No body. With the snapshot flag on, rebuilds the snapshot (`refresh=true`) and returns `UnifiedOverview` (the overview slice, not the full `HealthView`). With the flag off, it builds that overview from the providers directly and may use wording generation. No current screen calls it. Use it when a client must not wait for the TTL.

## Documents and voice

Auth required. No consent check.

- `POST /api/documents` — multipart file field `file`, optional form field `conversation_id`. Queues extraction. In development the API may run the job in-process. Outside development, `scripts/document_worker.py` must be running. Returns `DocumentOut`.
- `GET /api/documents` — `{documents: [...]}`.
- `GET /api/documents/{document_id}` — one document's status.
- `GET /api/documents/{document_id}/facts` — extracted values after processing.
- `GET /api/documents/{document_id}/pages/{page}` — one page. `page` is an integer.
- `DELETE /api/documents/{document_id}` — 204. Owner only.
- `POST /api/voice/transcribe` — multipart `audio`, optional form `language`, form `language_mode` default `auto`. Returns `transcript`, `text` (same string), `language`, `detected_language`, `confidence`, `language_mode`. This is speech to text. Send `transcript` to chat separately. 503 `VOICE_UNAVAILABLE` when speech is not configured.

## Context

### GET /api/context/{context_type}/{object_id}

Auth required. Query `source` default `supershyft` (`supershyft` or `user_uploaded`). Optional query `report_id`. Confirms the object belongs to the member and returns a `ContextRef`. It does not return the lab value. Supported types: `uploaded_document`, `blood_marker`, `blood_report`, `bio_ai_report`, `bio_ai_risk`, `health_scenario`, `nutrition_item`. Unknown type is 400. Missing owned object is 404. The web app does not call this. It sends `context_ref` on chat, and chat still resolves data as that member.

`ContextRef` fields and limits are in `backend/app/contracts/context_ref.py` and OpenAPI. `displayed_sections` keeps only known section labels. Example: `docs/api/examples/context-ref.json`.

## Process routes

No member auth, except metrics.

| Method | Path | Returns | Notes |
| --- | --- | --- | --- |
| GET | `/api/health` | status, llm flag, jev flag, database and Redis configuration | Not in the member UI |
| GET | `/health` | shorter configuration probe | |
| GET | `/health/live` | `{"status":"ok"}` | Proxy liveness |
| GET | `/health/ready` | configuration including `health_provider` | Proxy readiness. Does not prove a successful SuperShyft query |
| GET | `/metrics` | Prometheus text | Hidden from OpenAPI. If `METRICS_TOKEN` is set, require `Authorization: Bearer <token>` or the response is 401 |

## Removed routes

These are not registered. A client that still calls them receives 404:

`GET /api/capabilities`, `GET /api/health-snapshot`, `GET /api/me/body-systems`, `GET /api/me/bio-ai-risks`, `GET /api/me/goals`, `PUT /api/me/goals`, `GET /api/health-explanation/overview`, `GET /api/health-explanation/categories/{category_id}`, `GET /api/health-explanation/findings/{finding_id}`.

## What was not re-executed for this document

Schemas and status codes were taken from the route handlers, Pydantic models, and `app.openapi()` at `b2d7c38`. A full live pass of upload, OCR, voice, and every error code was not repeated while writing these files. The local web smoke that did run loaded Home and Explore and did not call the removed routes.
