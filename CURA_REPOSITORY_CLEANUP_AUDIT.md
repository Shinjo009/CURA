# CURA repository cleanup audit

Updated after Batch 6. This is the current working tree, not a deletion plan.

## Size

| | Start of cleanup (Batch 1) | After Batch 6 edits |
|---|---|---|
| Tracked files | 928 | 832 with this audit (831 without it; root `package.json` and `package-lock.json` removed) |
| Text lines | 328396 | 316602 before this audit |
| Pipeline Python modules | about 130 | 125 |

Batches 1–5 also removed LangChain, A2UI skills, historical captures and screenshots, the legacy prompt strings, nutrition and Bio-AI card builders, and the manufactured follow-up engine. Backend dependency removal in Batch 1 dropped `langchain-core` and the packages that existed only for it. Batch 6 removes the unused root JavaScript test package. The frontend package is unchanged.

## Ordinary chat path

`POST /api/v1/chat` → `ChatService.chat` → Jev or the deterministic planner → context build (MemberSnapshot when enabled) → one answer-model call → safety and grounding → `ResponseComposer` → save.

When the model wrote the answer, and the question is not a report overview and not “show all results”, the composer no longer builds theme cards, measurement cards, or narrative summaries. It keeps the response mode, the answer text, safety, grounding, and follow-up checks. Explicit report tables and deterministic report explanations still use `build_structured_response`.

Saved messages that already contain cards still render in the frontend. New ordinary answers do not add those cards.

## Pipeline ownership

| Responsibility | Owner |
|---|---|
| Routing | Jev, with the deterministic planner as fallback |
| What to retrieve | `query_planner`, `semantic_plan`, `evidence_planner`, `evidence_inventory` |
| Member context | `context_builder`, snapshot assembly, `model_safe_context` |
| Answer call | `reasoning` and `prompt_builder` (`HOUSE_CORE`) |
| Safety and numbers | `validator`, `grounding`, `clinical_postcheck` |
| Wording cleanup | `answer_polish`, `markdown_tidy`, `visible_output` |
| Cards and tables | `presentation` and `narrative`, only for report tables and deterministic report text |
| Follow-ups | Model questions, then `followup_generator` checks |
| Landing starters | `suggestion_engine` |
| Documents | `document_answer` |
| Library | `medical_content/library` via `medical_registry` |
| Citations | `retrieval/medical.py` and `hybrid.py` |

## Scripts (`backend/scripts/`)

| Script | Class |
|---|---|
| `e2e_synthetic_chat.py` | KEEP |
| `live_eval_quality.py`, `live_eval_nine.py` | KEEP |
| `live_jev_routing.py` | KEEP |
| `latency_suite.py` | KEEP |
| `library_answer_quality.py` | KEEP |
| `prompt_audit.py` | KEEP |
| `trace_answers.py` | KEEP |
| `document_worker.py`, `purge_expired.py`, `run_api.sh` | KEEP |
| `model_routing_report.py` | KEEP |
| `ux_trace.py`, `semantic_examples.py` | CONSOLIDATE later into `trace_answers.py` |
| `phase44_quality.py` | ARCHIVE candidate; overlaps the synthetic runner |

None of these were deleted in this batch. They still run distinct checks.

## Remaining candidates

| Item | Class |
|---|---|
| `HOUSE_CORE`, document prompt, Jev, retrieval, library, snapshot cache | KEEP |
| Historical card views (`RiskExplanationView`, `NutritionPlanCards`, `PresentedAnswer`, `ThemeCards`) | KEEP |
| Medical duplicate loaders (`education.py`, citation corpus, relationship map, category rules) | REQUIRES PRODUCT DECISION |
| Overlapping planners and context builders | REQUIRES PRODUCT DECISION |
| `ux_trace.py` and `semantic_examples.py` | CONSOLIDATE |
| `phase44_quality.py` | ARCHIVE |
| Root `package.json` | DELETE (done; frontend owns the same test dependencies) |

## Debt

On an empty-context CRP question, `build_structured_response` took 1.313 ms and the thin response took 0.517 ms (400 calls). Ordinary model-written turns skip about 0.8 ms of presentation work. The model call still dominates latency.

Ordinary chat still runs polish, unit formatting, and follow-up filters after the model answers. That is safety and grounding, not card construction. Several planner modules still overlap in name and were left separate so retrieval does not change. Cross-source comparisons stay on the numeric comparator and return no follow-up questions.
