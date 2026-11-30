# CURA LangGraph parity

`langgraph_non_document` exists and defaults to off. When it is on, ordinary, casual, and clarification turns are answered once by the graph and persisted once. Uploaded-document explanation and uploaded-document comparison stay on the native path either way.

It was turned on against the full suite. Golden personal, Bio-AI, nutrition, and safety cases diverged (117 failures), including missing evidence and follow-up metadata. The flag was returned to off so native answers stay in production. Public routes still enter through `ChatService`. `GRAPH_ACTIVE` stays false.

## Verified with the flag off

- Scripted native-versus-graph answers match for Vitamin B12, diabetes risk, fatty liver versus ALT, clarification, and a topic switch, with the model disabled.
- Document upload and explicit document answers still use the native document path.
- The token callback gate matches native chat.

## Deferred

- PDF retrieval parity is out of this milestone and is not why the flag is off.
- The flag stays off because non-document golden answers do not match when the graph replaces native execution.
- SSE bytes, live model calls, and deleting native modules are not done. The graph still calls those native functions.

Commit under test: the commit that adds this report.
Baseline tag: `cura-2.0-pre-langgraph`. `GRAPH_ACTIVE` remains false. Public chat and SSE routes still call `ChatService`.

## Fixes in this change

Document answers no longer stop at a structured “I couldn't find …” result when the uploaded text contains the requested word. `explain_uploaded_documents` continues into passage retrieval, then keeps the structured miss when no passage actually contains the question terms. An explicit document with no token overlap is not dumped as if it answered the question.

When the health provider is unavailable, the graph stores the same unavailable reply native chat stores, instead of ending with an empty answer.

Evaluation recording runs once for every persisted graph turn that has an answer and a plan, including turns that never call the answer model. Native and graph interaction counts match on the scripted conversations below.

## Tests that passed locally before the full suite

- `tests/unit/test_phase8_documents.py::test_graph_explains_the_uploaded_report_without_a_supplied_id`: a synthetic lipid PDF, no caller-supplied document id. The graph answer contains LDL and selects that document. A non-matching question (`ferritin zebra unrelated token xyzabc123`) says it could not find the marker and does not include 140.
- `tests/unit/test_phase8_documents.py::test_no_match_truthful` and `test_chat_document_question_retrieves_without_supershyft` passed with that change.
- `tests/unit/test_multiturn_parity.py`: Vitamin B12, diabetes risk, fatty liver, clarification, and topic switch. For each script, native and graph assistant answers are equal, message counts are `2 * turns`, interaction counts are equal, and the listed conversation-state fields are equal. Two members’ persisted messages stay on separate conversations.
- `tests/unit/test_stream_gate.py`: with the model disabled, no token callback is attached. With the model enabled, a general question receives the emitter callback and a chest-pain message does not.

## Not claimed

- SSE event bytes, first-token timestamps, and disconnect handling were not compared on the wire. Those events are still produced only by `app/api/routes/chat.py`, which is intentionally still bound to `ChatService`.
- Assembled model prompts, raw model JSON, and token totals were not compared. The parity runs set `enable_llm` false, so there is no model request to record. A live OpenRouter run was not started: `enable_llm` defaults false and this pass did not send member or synthetic profiles to a live model.
- Idempotent request replay and client disconnect remain API-boundary behaviour and were not reimplemented inside the graph.

## Suite

- Backend, with `langgraph_non_document` off: 2292 passed, 4 skipped. With the flag on, the same suite had 117 failures.
- Frontend: typecheck clean, 155 passed, production build succeeded, API contract check clean.
- Library structural validation passed (330 entries). Readiness blockers are unchanged.
- Pipeline: 137 modules, 35,457 lines. ChatService: 1,426 lines.
