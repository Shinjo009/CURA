# CURA architecture

Verified checkpoint: tag `cura-2.0-security-hardened` and branch `backup/cura-2.0-security-hardened`. Earlier checkpoints stay where they are: `cura-2.0-consolidated` at `910e048`, `cura-2.0-langgraph-verified` and `backup/cura-2.0-langgraph-verified` at `2b836e9`, and `cura-2.0-pre-langgraph` and `backup/cura-2.0-native` at `70fbafd`. Production `langgraph_non_document` stays false.

## Repository

- `backend/app/api` — HTTP routes. Auth, rate limits, and capacity stay here.
- `backend/app/pipeline` — one package. Planning, context, generation, validation, and persistence cross-import, so they stay in this directory. `module_inventory.py` records which file owns which responsibility. Subpackages were not added.
- `backend/app/orchestration` — LangGraph state and the non-document graph.
`stages.py` is gone. Routing lives on `RouteStage` in `turn_plan.py`. The local safety check lives on `SafetyStage` in `safety_gate.py`.
- `backend/app/llm` — OpenRouter client and model registry.
- `backend/app/medical_content` — Medical Knowledge Library.
- `frontend` — Vite and React. It talks to the same chat API either way.

## Request lifecycle

`POST /api/chat` and `POST /api/chat/stream` call `ChatService.chat`. That method shapes, finalizes, and records the turn.

`ChatService._execute_chat` plans the turn, starts the safety classifier, then `choose_execution` picks a path:

- `document` and `cross_source` stay native, including uploaded PDFs.
- `ordinary`, `casual`, and `clarification` use the graph only when `langgraph_non_document` is true.
- Otherwise those turns stay on the native sequence in `ChatService`.

```mermaid
flowchart TD
  api[Chat API] --> service[ChatService.chat]
  service --> plan[build_turn_plan]
  plan --> choose[choose_execution]
  choose --> docs[Native document or cross-source]
  choose --> flag{langgraph_non_document}
  flag -->|off| native[Native ordinary path]
  flag -->|on| graph[LangGraph]
  graph --> safety[local_safety]
  safety --> route[route_and_plan]
  route --> join[join_classifier]
  join --> retrieve[retrieve_context]
  join --> special[specialised or source_execution]
  retrieve --> generate[generate_answer]
  generate --> persist[persist]
  native --> shape[shape and finalize]
  persist --> shape
  docs --> shape
```

## LangGraph nodes

The graph is compiled with no checkpointer and no external tracing. `GRAPH_ACTIVE` is false, so `invoke_chat_graph` is not a public production switch. The service calls it only for the non-document flag.

Nodes: `local_safety`, `blocked`, `route_and_plan`, `join_classifier`, `specialised`, `source_execution`, `retrieve_context`, `generate`, `persist`.

When the service already planned the turn, the graph reuses that plan and the in-flight safety future. Generation uses `ReasoningService` and `complete_structured_answer`. Validation uses `prepare_validated_response`. Persistence uses `save_ordinary_turn` or `save_exchange`, then the service records evaluation once.

## Models, Jev, and health data

Jev is optional and off in tests. When it is on, `turn_plan` calls it before retrieval. A failed or low-confidence route must not pull personal data for a general question.

Member data comes from the configured health provider. Tests use the mock provider. `MemberSnapshot` is unchanged.

Answers go through OpenRouter. Personal-health calls use the approved-model list and the privacy profile. `HOUSE_CORE` in `prompt_modules.py` is the chat system prompt.

Medical passages come from the library through the existing retrieval used by context construction. The graph does not add a second knowledge client.

## Uploaded documents

`explain_uploaded_documents` and `run_cross_source` stay on the native path. The graph can call those functions from `source_execution`, but the service does not send document or cross-source turns to the graph while the non-document flag is the only switch.

## Local setup

From `backend/.env`, without committing secrets:

- `ENABLE_LLM=true` and the existing OpenRouter key for live answers.
- `LANGGRAPH_NON_DOCUMENT=true` to send ordinary, casual, and clarification turns through the graph.
- Leave that flag unset or false for the production native path.

Backend: `./scripts/run_backend.sh` (http://127.0.0.1:8000). Frontend: `npm run dev` in `frontend` (http://127.0.0.1:5173).

## Tests

```bash
cd backend && PYTHONPATH=.:.. .venv/bin/python -m pytest tests -q --tb=line
```

`tests/conftest.py` turns `langgraph_non_document` on for the suite. To run the suite on the native path, set that assignment false for the run and restore it. Frontend: `tsc --noEmit`, `npm test`, `npm run build`, `npm run check:api`.

## Where to change behaviour

Both paths call the same functions. Do not add a second answer client or a second system prompt.

| Change | File |
|---|---|
| Intent or routing | `turn_plan.py`, `execution_path.py`, `intent.py` |
| Personal health context | `turn_context.py`, `context_builder.py`, `personalization_context.py` |
| Model configuration | `app/llm` and `app/core/config.py` |
| System prompt | `prompt_modules.py` (`HOUSE_CORE`) |
| Follow-up questions | `followup_generator.py` |
| Clinical safety | `safety_gate.py`, `safety.py`, `clinical_postcheck.py` |
| Response formatting | `response_preparation.py`, `markdown_tidy.py`, `answer_shape.py` |
| Conversation memory | `conversation_state.py` |
| Uploaded documents | `document_execution.py`, `document_context.py` |
| Evaluation and debugging | `evaluation_record.py`, `observability.py` |

Longitudinal calculations live in `baselines.py`. Recommendations live in `recommendation_engine.py`. Translation stays in `translation.py` so the planner does not import the HTTP client. Provider reads stay in `health_gateway.py`.

## Debugging a turn

Development meta includes the plan, model, and retrieval fields. Compare `meta.llm_called`, `knowledge_scope`, `input_tokens`, evidence, and follow-ups between flag off and flag on. Token counts come from the OpenRouter client usage on both paths.

## Rollback

```bash
git switch -c restore-consolidated cura-2.0-consolidated
```

Security freeze rollback:

```bash
git switch -c restore-security-hardened cura-2.0-security-hardened
```

The earlier graph checkpoint remains `cura-2.0-langgraph-verified`. Native-only rollback remains `cura-2.0-pre-langgraph` and `backup/cura-2.0-native`. Do not move those refs.

A closed or timed-out stream does not free `chat_capacity` until the worker finishes and closes its database session. The in-flight cap stays 32, so a disconnect cannot start an extra background chat. Model calls use the remaining request budget, which cannot exceed `request_timeout_seconds`.

## Activation

`langgraph_non_document` is false in `backend/app/core/config.py`. That is the production setting. Do not turn it on in production without an explicit approval.

| Environment | Setting |
|---|---|
| Development | `LANGGRAPH_NON_DOCUMENT=true` and `ENABLE_LLM=true` in `backend/.env`, using the existing OpenRouter key |
| Staging | The same two variables in the staging process environment, after this baseline is deployed |
| Production | Approved, not applied. This repository builds an image in CI and does not deploy it. `langgraph_non_document` stays false until a host sets `LANGGRAPH_NON_DOCUMENT=true`. Rollback is that variable set to false. |

The graph nodes stay `local_safety`, `blocked`, `route_and_plan`, `join_classifier`, `specialised`, `source_execution`, `retrieve_context`, `generate`, and `persist`. Uploaded PDFs stay on the native path.

Watch these after a staging enablement, and roll back to `cura-2.0-consolidated` if any of them move:

- Chat error rate and `LLM_UNAVAILABLE` responses.
- Answer latency against the native path.
- Model calls per turn, and input, output, and cached tokens.
- Persistence errors and duplicate user/assistant pairs.
- Emergency and safety-flag replies.
- One member's marker values appearing in another member's answer.
- Streams that stay open past the request timeout or emit two `complete` events.

Medical library structural validation is separate from clinical readiness. A structural pass does not clear the readiness blockers.
