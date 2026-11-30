# CURA LangGraph parity

`langgraph_non_document` defaults to off in production. The test environment turns it on. With the flag on, ordinary, casual, and clarification turns are answered once by the graph. Uploaded-document explanation and uploaded-document comparison stay on the native path. `GRAPH_ACTIVE` stays false. Public chat and SSE routes still enter through `ChatService`.

Baseline tag: `cura-2.0-pre-langgraph`. Backup branch: `backup/cura-2.0-native`.

## Original failure count

Enabling `langgraph_non_document` against the backend suite produced 117 failures. Those tests were not changed.

## Failure categories

The 117 failures were not 117 separate bugs. They grouped as:

- Response contract: the graph return omitted evidence, provenance, sources, `db_status`, escalation, model attribution, and development diagnostics.
- Evaluation: provenance and interaction ids were written before evidence was attached, or skipped after the graph persisted.
- Planning: the graph rebuilt the turn without the conversation, memory, context reference, and safety future the service had already started.
- Context: retrieval did not receive the conversation or follow-up memory, so report selection, rewrite, and explicit general-only requests diverged.
- Generation: diagnosis restraint, rewrite angle, and the low-risk token callback were not passed into the same reasoner.
- Streaming and persistence: preview events, experience blocks, and message ids were produced on a different service or emitter than the request.

## Root causes fixed

- The delegated response now keeps the graph answer and fills the native `ChatResponse` fields from that turn: evidence, provenance, follow-ups, sources, safety and grounding flags, escalation, retrieval status, model, and token-related meta.
- Evaluation runs once after that response is assembled, with the saved user and assistant message ids.
- The graph reuses the service plan, context reference, and in-flight safety classifier instead of planning and classifying a second time.
- Retrieval uses the same conversation, follow-up memory, and tone as native chat, then the service reads the plan back after general-only enforcement.
- The reasoner receives the diagnosis restraint and rewrite angle. Low-risk token streaming uses the request progress callback.
- Provider-unavailable replies keep `provider_unavailable` and the provider reason on `db_status`.

## Remaining failure count

Zero. Backend suite with `langgraph_non_document` enabled in tests: 2292 passed, 4 skipped.

## Backend with the flag disabled

The last full run with the flag off, at commit `086decf`, was 2292 passed, 4 skipped. This change does not alter the native branch that runs when the flag is off. Production config still has `langgraph_non_document` false.

## Backend with the flag enabled

2292 passed, 4 skipped, in the test environment where `tests/conftest.py` sets the flag true.

## Frontend and contract

- Typecheck clean.
- Frontend tests: 155 passed.
- Production build succeeded.
- API contract check clean.

## Remaining blockers

Production activation stays off. These checks are not done yet:

- Recorded-model prompt and token parity.
- Live-model quality verification.
- Wire-level SSE ordering, concurrency, idempotency, and client-disconnect handling.

Uploaded-PDF explanation and uploaded-document comparison remain on the native path.

## Changed Python files

- `backend/app/orchestration/graph.py`
- `backend/app/orchestration/state.py`
- `backend/app/pipeline/service.py`
- `backend/tests/conftest.py`

## Pipeline

137 pipeline modules, 35,561 lines. `ChatService` file: 1,536 lines.
