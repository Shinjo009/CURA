# CURA LangChain / LangGraph migration plan

Status: initial design checkpoint; runtime remains native. Reference: `70fbafd6398350563dfbd83d5a117eb11e45fdcd` (`cura-2.0-pre-langgraph`, `backup/cura-2.0-native`). Main is the agreed integration branch; no history rewrite. This document is a starting inventory, not a completed dependency or functional-parity audit.

## 1. Verified entry points

- `backend/app/api/routes/chat.py`: both ordinary and SSE chat invoke ChatService.chat; consent, rate/token budget, idempotency and capacity checks are outside the service and must remain intact. SSE uses a bounded worker thread, per-worker SQLAlchemy session and identifier-aware streaming buffer.
- `backend/app/pipeline/service.py`: at the reference commit, chat (348), _step_execute (367), _step_shape (370), _step_finalize (388), _step_persist (395), _execute_chat (486), _cross_source (2153), _record_evaluation (2556). The four current stages are not sufficiently granular for the final graph.
- `backend/app/llm/factory.py`: approved model selection and OpenRouter gateway checks precede construction of the custom client.
- `backend/app/llm/openai_compatible.py`: structured JSON, provider-dependent format handling, reasoning removal, streaming and privacy-aware transport. Do not replace with a generic provider client until wire-level parity is demonstrated.
- `backend/requirements.lock`: production/CI installation contract. Do not add unresolvable or untested dependencies to it.

## 2. Proposed workflow

```mermaid
flowchart TD
  A[Authenticated request and existing API controls] --> B[Local safety gate]
  B -->|blocked| Z[Existing safe response and persistence path]
  B --> C[Conversation context and concurrent classifier / Jev]
  C --> D[Join safety before protected retrieval]
  D -->|blocked| Z
  D --> E[Resolve intent and evidence plan]
  E --> F{Specialized path?}
  F -->|provenance, clarification, deterministic comparison| G[Existing specialized result]
  F -->|ordinary or document| H[Authorized relevant retrieval]
  H --> I[Unified context and report identity]
  I --> J[Prompt and tier selection]
  J --> K[Approved generation or deterministic fallback]
  K --> L[Clinical safety, grounding, follow-up validation]
  G --> M[Response preparation]
  L --> M
  M --> N[Finalize and persist exactly once]
  Z --> O[Return response]
  N --> O
```

The diagram is the target, not a claim that these exact edges are implemented. Preserve early returns, ordering, request budget, language handling, route-dependent persistence, source metadata and streaming events. Some existing paths save messages inside execute; first inventory every write before moving persistence. Never replay a whole turn as a retry. Preserve the current local-rule emergency short circuit and classifier/routing overlap; no personal retrieval before the applicable safety decision. Retain deterministic fallback and explicit report paths without forcing a model call.

## 3. State and framework boundaries

Use a LangGraph StateGraph with per-request typed state referencing existing ChatRequest, QueryPlan, HealthContext, LLMStructuredOutput and ChatResponse contracts rather than parallel copies. State contains request-local question, resolved intent, evidence plan, retrieved context, model output, validation result and response. Keep authenticated principal, service dependencies, live SQLAlchemy session, progress callbacks and request budget in request-scoped runtime context, not serialized state. No checkpointer, store, external callbacks or graph retries that repeat writes; compile with checkpointer=False. Disable external tracing explicitly at invocation and verify no network egress to tracing services even when tracing environment variables are set. Do not enable graph state logs in production. Existing persistence remains authoritative. No production/member data in evaluation traces.

LangChain should initially integrate with the existing approved transport (model IDs, timeout, provider restrictions, DLP, retention policy, cache keys, JSON schema/object fallback and SSE). A generic model adapter is not automatically equivalent. Use compatible pinned versions and regenerate the lock using the project's supported Python version; install from scratch and test before making it mandatory. No dependency versions are approved by this document. No additional model calls, retries or agent loops without an explicit product decision.

## 4. Complete pipeline file inventory — provisional ownership

The following groups enumerate all 125 Python files present under backend/app/pipeline at the reference commit. These are proposed review buckets based on names and the inspected call sites, not verified per-file reachability or permission to delete. For each file, the implementation phase must record symbols, callers (including dynamic imports, configuration, scripts and tests), inputs/outputs, side effects, final owner and exact parity tests. All start in KEEP / NOT MIGRATED status.

### Workflow / infrastructure

- `__init__.py`
- `service.py`
- `stages.py`
- `observability.py`
- `dev_trace.py`
- `operations.py`

### Safety / validation

- `safety.py`
- `safety_classifier.py`
- `safety_messages.py`
- `red_flags.py`
- `urgency_guard.py`
- `dlp.py`
- `identity_filter.py`
- `line_safe.py`
- `clinical_postcheck.py`
- `clinical_thresholds.py`
- `clinician_handoff.py`
- `grounding.py`
- `numeric_grounding.py`
- `claim_check.py`
- `validator.py`
- `answer_judge.py`
- `answer_consistency.py`
- `quality_gate.py`
- `package_policy.py`
- `diet_rules.py`

### Routing / planning

- `intent.py`
- `planner.py`
- `query_planner.py`
- `semantic_plan.py`
- `evidence_planner.py`
- `response_planner.py`
- `source_routing.py`
- `questionnaire_intent.py`
- `questionnaire_relevance.py`
- `questionnaire_topics.py`
- `health_topics.py`
- `health_domains.py`
- `ontology.py`
- `lab_parameters.py`
- `turn_kinds.py`
- `task_contract.py`
- `topic_risk.py`
- `test_need.py`
- `package_matcher.py`

### Context / evidence / retrieval

- `context_builder.py`
- `context_merger.py`
- `evidence_inventory.py`
- `answer_evidence.py`
- `fact_envelope.py`
- `data.py`
- `retrieval_executor.py`
- `model_safe_context.py`
- `relevant_context.py`
- `recent_context.py`
- `personal_selection.py`
- `personal_profile.py`
- `personal_projection.py`
- `personalization_context.py`
- `personalization_layer.py`
- `general_personalization.py`
- `bio_ai_selection.py`
- `health_gateway.py`
- `health_sources.py`
- `health_snapshot.py`
- `health_timeline.py`
- `overview_cache.py`
- `document_context.py`
- `document_select.py`

### Prompts / generation

- `prompt_builder.py`
- `prompt_modules.py`
- `reasoning.py`
- `education_answer.py`
- `document_answer.py`
- `answer_shape.py`
- `language.py`
- `indic_terms.py`
- `medical_terms.py`
- `translation.py`

### Conversation / persistence

- `conversation_state.py`
- `conversation_title.py`
- `conversation_experience.py`
- `tone_signals.py`
- `quiet_mode.py`

### Response / follow-ups / provenance

- `composer.py`
- `presentation.py`
- `presentation_policy.py`
- `semantic_blocks.py`
- `visible_output.py`
- `markdown_tidy.py`
- `answer_polish.py`
- `response_mode.py`
- `experience_orchestrator.py`
- `followup_generator.py`
- `gap_words.py`
- `provenance.py`
- `supporting_content.py`
- `renderer.py`
- `recommendation_engine.py`
- `testing_option.py`

### Retained health-domain services

- `baselines.py`
- `cross_source.py`
- `derived.py`
- `diagnostic_catalog.py`
- `goal_progress.py`
- `health_gaps.py`
- `health_narrative.py`
- `health_overview.py`
- `health_patterns.py`
- `health_scenario.py`
- `health_story.py`
- `insight_candidates.py`
- `journey.py`
- `longitudinal.py`
- `me_service.py`
- `micro_insights.py`
- `narrative.py`
- `priority.py`
- `proactive_insights.py`
- `report_explainer.py`
- `starters.py`
- `suggestion_engine.py`
- `trend_engine.py`
- `unified_service.py`
- `unified_wording.py`

Beyond pipeline, retain API/auth/consent, contracts, integrations, providers, database/migrations, snapshot/cache, biomarkers, medical content, health explanation, retrieval, routing, documents, voice, i18n, frontend and operational scripts. These also require consumer checks before moving shared code.

## 5. Migration gates

1. Capture fresh-clone reference runs and synthetic request/response fixtures at the tagged commit; baseline reported 2270 backend passing, 4 skipped, 155 frontend passing. Those counts have not been independently rerun in this design pass.
2. Resolve/pin LangGraph and required LangChain dependencies in a reproducible lock. Build a real StateGraph with synthetic-only stage tests first; test tracing disabled, no checkpointing, conditional early exit and failure without duplicate persistence.
3. Extract genuine safety/routing/planning boundaries from _execute_chat into single-owner stages, preserving the current native path until graph parity. Inventory every early return and DB write, compare stage inputs and side effects. Do not simply wrap _execute_chat in one node as the final implementation.
4. Move retrieval/context and generation responsibilities incrementally, comparing actual outgoing requests (including model, evidence and privacy parameters), call counts and stream events. Preserve current HOUSE_CORE and document prompt exactly.
5. Move validation, follow-ups, composition and persistence. Verify user-to-CURA suggestions, max four, no manufactured replacements, identifiers suppressed in streaming/history, valid source traceability, and historical cards.
6. Switch both chat endpoints to the graph only after all parity gates pass. Remove superseded native code only after full reachability and test review. No permanent parallel execution or duplicate writes.
7. Fresh clone, full backend suite (unit/integration/acceptance/safety), frontend tests/typecheck/build, API contract, library validation, live synthetic model evaluation, concurrent member isolation, timeout/failure recovery, dependency security and latency/cost comparison. Record test failures honestly; do not delete functional coverage.

## 6. Functional parity matrix (acceptance obligations)

| Capability | Verification |
|---|---|
| General health education | No unnecessary personal data; identical prompt/evidence for recorded turns |
| Personal biomarkers / trends | Identity, units, range, date, historical selection and missing-status parity |
| Bio-AI | Same-date assessments remain separate, unique latest selection, no fabricated probabilities or attribution |
| Cross-source | Preserve numeric comparator, relevant reports and deterministic behavior |
| Nutrition / lifestyle | Verified preferences, notes without questionnaire, maintenance of healthy findings |
| Medical knowledge | Same curated passages, citation corpus and relationship selection; no content migration in this phase |
| Follow-ups | First-person, neutral, direct requests; safety, topic, privacy, dedupe, max four |
| Health exploration | Landing, starters, category cards, three-pointer definitions, metabolic age and guidance unchanged |
| Documents / voice / languages | Upload, OCR, document-only routing, STT, multilingual output unchanged |
| Streaming / history | SSE ordering, partial identifier sanitization, saved legacy message rendering, edit and feedback parity |
| Safety / privacy | Emergency early exits, unsafe medication/diagnosis, DLP, member isolation, consent, no external tracing |
| Failure paths | Jev fallback, malformed output, provider/model unavailable, timeout, idempotency, no duplicate writes |

Use identical synthetic inputs and recorded model outputs for deterministic comparison, then independent live-model evaluation for response quality. Include demo-user-001, eval-user-contrast, eval-user-iron, eval-user-metabolic. Record actual selected evidence, prompts, model settings, answer/follow-ups, source metadata, database writes, model calls and latency without exposing personal health information.

## 7. Deployment and rollback

Work on main in incremental commits as requested. Keep incomplete stages non-active and verify deployment is gated before activation. Do not force-push or rewrite history. The native tag and backup branch must remain untouched. Rollback by deploying the tagged native build or reverting migration commits normally; verify schema compatibility and prevent duplicate writes. No migrations to persistent health or conversation data without a separate reviewed plan.

## 8. Status / blockers

Reference main, backup branch and annotated tag target were independently verified over the GitHub connection. Selected source files and the full pipeline file tree were inspected. The current execution environment cannot clone the repository (DNS unavailable) or install/import LangGraph and LangChain. Therefore this milestone commits the design and inventory only. No runtime graph, dependency installation, test execution, deployment or functional parity is claimed. Next milestone requires a checkout with dependency installation and the real test suite available. Do not interpret this document as a completed migration or authorization to deploy unverified code.
