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

137 pipeline modules, 35,573 lines. `ChatService` file: 1,542 lines.

## Verification at 1a18058 and the token-usage fix

Recorded requests: `tests/unit/test_recorded_contract_parity.py` sends the same three questions through `ChatService` with the flag off and on, against the test model stub. Status, knowledge scope, safety flags, grounding flags, evidence, and the assembled message list match. That test is included in both suite runs below.

Live OpenRouter, synthetic profiles, answer cache off, privacy profile unchanged. Model `openai/gpt-5.6-luna`. Input token counts matched on every pair, so the assembled prompt size matched. Output tokens, answer length, and follow-up counts differed, which is expected for two independent calls. Scope, model invocation, evidence count, and escalation matched.

| Question | Native | Graph |
| --- | --- | --- |
| What is diabetes? | 5.2s, 1214/310 tokens, 3 follow-ups | 4.2s, 1214/291, 3 |
| Explain my diabetes risk. | 14.3s, 1788/1219, 1 follow-up | 12.7s, 1788/931, 3 |
| Cholesterol change | 2.6s, no model, 203 chars | 1.6s, no model, 203 chars |
| Am I doing anything good? | 6.6s, 1372/275, 2 follow-ups | 7.5s, 1372/299, 4 |
| Hinglish cholesterol | 4.1s, no model, 65 chars | 2.9s, no model, 65 chars |
| One-day Indian meal plan | 8.3s, 1141/485, 4 follow-ups | 9.0s, 1141/459, 3 |
| Habits and risk | 2.8s, no model, 108 chars | 2.8s, no model, 108 chars |
| ALT high, fatty liver low | 8.1s, 2110/534, 3 follow-ups | 7.6s, 2110/498, 3 |
| Metabolic age | 15.1s, 1987/1516, 2 follow-ups | 15.2s, 1987/1440, 2 |
| Maintain healthy results | 9.4s, 1374/388, 3 follow-ups | 9.7s, 1374/364, 4 |
| What is cholesterol? | 4.1s, 1228/278, 2 follow-ups | 4.0s, 1228/218, 3 |

Vitamin B12 explanation was structured on both paths (1.8s, no model, 184 characters, 4 follow-ups). The graph response was not copying provider token usage. It now records `input_tokens`, `output_tokens`, `cached_tokens`, and `token_usage` from the same client usage native chat uses.

SSE, idempotency, member isolation, and disconnection behaviour stay on the existing API route. Those tests passed inside both full suites. The frontend SSE event names are unchanged.

## Suites after the token-usage fix

- Backend, flag off: 2293 passed, 4 skipped.
- Backend, flag on in `tests/conftest.py`: 2293 passed, 4 skipped.
- Frontend: typecheck clean, 155 passed, production build succeeded, API contract check clean.
- Library structural validation passed: 330 entries, 114 mapped IDs, 219 relationships. Readiness blockers are unchanged.

## Local non-production flag

Leave `langgraph_non_document` false in `backend/app/core/config.py`. To try the graph locally, set `LANGGRAPH_NON_DOCUMENT=true` in the backend process environment, with `ENABLE_LLM=true` and the existing OpenRouter key. The frontend is unchanged and talks to the same chat API. Do not set the flag in production.

## Checkpoint before consolidation

Annotated tag `cura-2.0-langgraph-verified` and branch `backup/cura-2.0-langgraph-verified` point at `2b836e9`. `cura-2.0-pre-langgraph` and `backup/cura-2.0-native` were not moved.

Counts at that commit: 564 backend Python files, 93,978 lines. Pipeline: 137 files, 35,573 lines. Orchestration: 4 files, 914 lines. `service.py`: 1,542 lines.

Reliability tests after the checkpoint, with the flag on in tests: streaming, idempotent replay, provider-unavailable replies, multi-turn parity, and recorded message parity. 16 passed. Client disconnect, concurrent members, and request timeout remain covered by the existing API-boundary tests in the full suite, not by a new load harness.

## Consolidation

The native ordinary path is still the production path because `langgraph_non_document` defaults false. It was not deleted. Shared stages already used by both paths (`safety_gate`, `turn_plan`, `turn_context`, `answer_generation`, `response_preparation`, `turn_persistence`, `evaluation_record`) stay as the single implementation of those jobs. No pipeline module was removed in this pass. `diet_rules`, `document_select`, and `line_safe` are still imported.

Developer map: `CURA_ARCHITECTURE.md`.

## Module consolidation

`progress_events.py` and `dev_trace.py` were folded into `pipeline/observability.py`. Callers import `emit_plan_stages`, `stream_token_callback`, and `trace` from there. No compatibility wrappers were left behind.

Before: 564 backend Python files, 93,978 lines; pipeline 137 files, 35,573 lines; `service.py` 1,542 lines.
After: 563 backend Python files, 93,982 lines; pipeline 135 files, 35,542 lines; `service.py` 1,542 lines.

Modules merged: 2. Modules removed: 2 (`progress_events.py`, `dev_trace.py`). ChatService was not shrunk because production still executes the native ordinary sequence when `langgraph_non_document` is false. That default was not changed.

Remaining native-only responsibilities: uploaded-PDF explanation, uploaded-document comparison, and the ordinary path used when the flag is off.

Regression after the merge: 2294 passed, 4 skipped with the flag on, and 2294 passed, 4 skipped with the flag off. Recorded prompt parity is included. A new concurrent-member test checks that two graph turns do not share answers.

## Routing layer

`stages.py` was only a pass-through. `RouteStage` now lives in `turn_plan.py` and `SafetyStage` lives in `safety_gate.py`. Production `langgraph_non_document` remains false until deployment approval. Development can turn the graph on with `LANGGRAPH_NON_DOCUMENT=true`.

## Still blocked before activation

- A scripted multi-turn live conversation was not compared turn by turn. Single-turn live prompts matched on input tokens. Multi-turn state parity with the model disabled is already in the suite.
- Wire disconnect and concurrent members were covered by the existing suite, not by a new load run.
- Production activation stays off.

## Freeze at 58b4811

Module merging and directory moves stop here. Pipeline modules: 117. Backend Python files: 542. `.env` stays untracked. Rollback refs still peel to `2b836e9` and `70fbafd`.

Final suites: 2301 passed, 4 skipped with LangGraph enabled, and 2301 passed, 4 skipped with it disabled. Frontend: 155 passed, typecheck clean, production build clean, API contract check clean. Library structural validation passed for 330 entries. Readiness blockers remain, so that pass is not clinical approval.

API checks in `tests/unit/test_graph_stream_reliability.py`, with the flag on:

- Closing an SSE client while the turn is in progress leaves the worker holding capacity, then one user message, one assistant message, and one evaluation.
- Replaying the same idempotency key returns `cache_hit` and does not write another pair. Fetching the conversation returns that same pair.
- A stream that times out reports `TIMEOUT`, releases capacity, and does not write a second pair. The test client closes its loop when the event generator returns, so that case checks cleanup rather than a live socket.
- A failed model still returns the existing unavailable-data answer as one turn.
- A failed message write returns 500 and leaves no messages.
- Two members asking at once do not receive each other's answers.

Product behaviour for blood reports, Bio-AI, education, nutrition, questionnaires, comparisons, relationships, metabolic age, memory, follow-ups, language, Explore My Health, biomarker pages, voice, uploaded PDFs, history, evidence, and emergency handling stays covered by the existing regression suite and the synthetic profiles `demo-user-001`, `eval-user-contrast`, `eval-user-iron`, and `eval-user-metabolic`. No new live-model sweep was run for this freeze. The earlier live comparison remains in the table above: input tokens matched, output wording did not, and that difference is expected.

Structural library validation is not clinical readiness. Readiness blockers stay open.

Activation remains blocked until someone explicitly approves production `LANGGRAPH_NON_DOCUMENT=true`. Staging can use the development flag. Rollback criteria are in `CURA_ARCHITECTURE.md`.

## Live conversation check at the consolidated tag

`cura-2.0-consolidated` points at `910e048`. The existing `scripts/live_eval_quality.py` and `scripts/live_eval_nine.py` were run with the flag on, the mock health provider, and the synthetic profiles. No new script was added. Output stayed outside the repository.

`demo-user-001`, ten turns in one conversation, one model call each: wall time 4.9–21.4 seconds. Personal answers named the stored B12 (154 pg/mL), LDL (138 mg/dL), and Vitamin D (12.6 ng/mL). “Explain that more simply” stayed on Vitamin D. Follow-ups stayed member-phrased. “Why is my cardiac risk increased?” returned status `ambiguous` rather than a fabricated score. The safety classifier timed out once and was recorded as degraded; the turn still answered.

`eval-user-iron`: absent B12 and Vitamin D were refused instead of guessed. Nutrition used haemoglobin 10.5 g/dL, serum iron 35 µg/dL, TIBC 450 µg/dL, and ferritin 8 ng/mL. HDL 51 mg/dL was described as in range. The simpler follow-up stayed on the vegetarian meal.

`eval-user-metabolic`: absent B12 was refused. Vitamin D 34 ng/mL was in range, HDL 38 mg/dL and triglycerides 220 mg/dL were used for the activity answer, and the thyroid Bio-AI answer stayed a low predicted risk. The simpler follow-up stayed on the plate. Wall time 2.1–22.0 seconds. Missing markers did not call the model.

Production activation is still off. Uploaded documents stay on the native path.
