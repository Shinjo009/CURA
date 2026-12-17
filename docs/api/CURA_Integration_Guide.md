# CURA integration guide

**Build:** `main` `b2d7c38`. Pair this with `CURA_API_Reference.md` and `openapi.json`.

## 1. Authenticate

Production: SuperShyft issues the access JWT. Send `Authorization: Bearer <token>` on every member call. CURA checks the signature with `AUTH_JWT_SECRET`, requires `exp`, and reads the subject from `AUTH_SUBJECT_CLAIM` (default `sub`), then `user_id`. That value must be the SuperShyft `users.user_id`. CURA does not log the member in and does not issue refresh tokens.

Optional: `POST /api/auth/session` with the same bearer sets `cura_session` for eight hours. Later calls may omit the header and send the cookie (`credentials: include`). The current CURA web app does not do this. It keeps the token in `localStorage` under `supershyft_access_token`.

Development only: `AUTH_PROVIDER=mock` plus `MOCK_USER_ID` or `X-Cura-User-Id`. Production startup refuses mock auth together with the SuperShyft health provider.

Never send `user_id` in the chat body. It is ignored.

## 2. Home

1. `GET /api/me` for the name, capabilities, and starters. `home.screen` says which home to open: `new_user`, `has_results`, or `unknown` (the report check was slow or failed: show a neutral welcome and ask again once, never the new user screen). For `new_user`, `home.new_user` carries the words for the opening choices.
2. `GET /api/conversations` for the sidebar.
3. `GET /api/me/biomarkers-overview` when the marker sheet opens.
4. `GET /api/conversations/{id}` when a past thread opens.

## 3. Chat

Create a conversation with `POST /api/conversations` when the member has no id yet. Send the message with `POST /api/chat/stream`.

Parse `text/event-stream`. Show `progress` as status. Render `answer` (or `complete`; they are the same JSON) as the finished reply. Show `follow_ups` as chips. On `error`, show `message` and do not treat the turn as saved unless a later `GET` conversation contains it.

Send `Idempotency-Key` if a retry must not run the turn twice. A disconnect does not cancel the server worker. Reconcile the conversation before retrying without a key.

`POST /api/chat` is the same turn as one JSON response. Use it for a client that cannot read SSE. `/cura/chat` and `/cura/chat/stream` are the old paths. New clients should use `/api/...`.

`context_ref` on the chat body is how a tapped card is attached. Example: `examples/context-ref.json`. Do not put the result number in that object.

## 4. Explore My Health

Call `GET /api/health-explanation/view` once. Render `overview`, and open a category or finding from `categories` and `findings` in that payload. Keep measured blood results distinct from Bio-AI assessments. A Bio-AI score is not a diagnosis.

The route is 404 unless the server sets `MEMBER_SNAPSHOT_ENABLED=true`. The code default is false. `GET /api/me/health-overview` still returns categories, but the current Explore screen does not switch to it.

`POST /api/health-explanation/refresh` rebuilds the overview. The current web app has no button for it. Refresh returns the overview object, not the full view. Call `GET /api/health-explanation/view` again if the client needs categories and findings after a refresh.

To ask about a card, `POST /api/chat/stream` with the question and a `context_ref` built from the view's ids. `GET /api/context/{type}/{id}` is optional host-side validation. It is not a substitute for the chat call, and it does not return the value.

## 5. Documents and voice

`POST /api/documents` as multipart. Poll `GET /api/documents/{id}` until processing finishes, then `GET .../facts` and `GET .../pages/{page}`. Outside development, a `document_worker.py` process must be running or jobs stay queued.

`POST /api/voice/transcribe` returns text. Send that text as a normal chat message. Voice does not answer the question.

## 6. Operations

Proxy `GET /health/live` and `GET /health/ready`. Do not buffer `POST /api/chat/stream`. Timeout must exceed `LLM_TIMEOUT_SECONDS`. `GET /metrics` needs `Authorization: Bearer <METRICS_TOKEN>` when that variable is set.

Production environment must set `ENABLE_LLM=true`, `LANGGRAPH_NON_DOCUMENT=true`, and `MEMBER_SNAPSHOT_ENABLED=true`. All three default to false. Confirm them on the server. This repository cannot see that process.

## 7. QA notes

Member A must not receive member B's conversation, document, or finding. A missing conversation id is not found, not an empty success. Removed routes in the API reference must 404.

Do not use a production member record for write tests. Chat writes to the CURA database. Document upload stores a file. SuperShyft reads are select-only when the database role is select-only.
