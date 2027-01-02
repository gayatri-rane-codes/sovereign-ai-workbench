# DAY-18 REPORT — Grounded Diagnostic Synthesis (`P3-D4`)

## 1. Day & Phase Identification
- **Date:** 2027-01-02
- **Phase:** Phase 3 — RAG & Application Integration (Day 04 of Phase 3)
- **Day:** Day 18 of 30 (`P3-D4`)
- **Overall Day Status:** COMPLETED AND VERIFIED

## 2. Original Objectives
- Combine live machine/simulator telemetry evidence with permission-authorized P3-D3 Knowledge Base citations to synthesize grounded seven-section diagnostic reports (`ADR-005`) via local Ollama (`qwen2.5:3b`).
- Preserve telemetry provenance, Knowledge Base citations (`filename`, `page_number`, `version`, `machine_id`, `department`, `document_id`, `chunk_id`, `chunk_index`), strict separation of facts vs. hypotheses vs. advisory recommendations, and honest representation of unavailable evidence.
- Enforce deterministic anti-hallucination verification, confidence calibration, sanitization, RBAC/machine isolation, and safe failure handling without starting frontend development (`P3-D5` / Day 20).

## 3. Actual Implementation Details
- Created `backend/app/agent/synthesizer.py` implementing:
  - `VerifiedSensorReading`, `VerifiedCitation`, `DiagnosticEvidenceBundle`, and `EvidenceCollector` for tamper-resistant collection of factual telemetry readings, operational alerts/events/error logs/historical maintenance records, retrieved KB citations, missing evidence flags, and tool failures.
  - `validate_diagnostic_report_dict`, `parse_synthesized_report_json`, `strip_secret_patterns`, and `sanitize_report_item` shared cleanly with `planner.py` to avoid logic duplication.
  - `enforce_evidence_grounding` deterministic post-synthesis verification engine.
  - `GroundedDiagnosticSynthesizer` orchestrating `AITaskType.REPORT_SYNTHESIS` on `ModelRouter` with hardened prompts.
- Added `ModelRouter.has_route(...)` in `backend/app/ai/router.py` so `BoundedReActPlanner` invokes `AITaskType.REPORT_SYNTHESIS` cleanly when configured while preserving compatibility with reasoning-only test routers.
- Integrated `EvidenceCollector`, `GroundedDiagnosticSynthesizer`, `kb_excerpt_sanitized` injection auditing, and `enforce_evidence_grounding` directly into `BoundedReActPlanner` (`backend/app/agent/planner.py`) across both completed and `MAX_ITERATIONS=5` sessions, and exported symbols in `backend/app/agent/__init__.py`.

## 4. Seven-Section Diagnostic Synthesis Implementation
Preserved the authoritative `ADR-005` seven-section `DiagnosticReport` schema (`observed_telemetry`, `exact_sensor_readings`, `document_evidence_and_citations`, `root_cause_hypotheses`, `recommended_physical_checks`, `confidence`, `data_limitations`) storing synthesized results cleanly inside `DiagnosticSession.final_report_json`:
- **Observed Telemetry (`observed_telemetry`):** Machine operational status, fault profile, active alerts, events, error logs, historical maintenance status, or explicit no-telemetry note.
- **Exact Sensor Readings (`exact_sensor_readings`):** Exact measured readings with values, units, timestamps, and `is_simulated=true` provenance (deduplicated against concise LLM echoes), or `[]` cleanly with explicit data limitation when unmeasured.
- **Document Evidence & Citations (`document_evidence_and_citations`):** Canonical non-fabricated provenance lines (`filename`, `version`, `page_number` / `page n/a`, `machine_id`, `department`, `doc_id`, `chunk`, `chunk_id`, `score`) paired with sanitized excerpts, or explicit empty/failure notice.
- **Root Cause Hypotheses (`root_cause_hypotheses`):** Strictly framed as hypotheses supported by evidence, or explicit insufficient-evidence refusal when both telemetry and KB evidence are absent.
- **Recommended Physical Checks (`recommended_physical_checks`):** Advisory read-only inspections; any LLM-emitted claim of executed control/repairs is deterministically rewritten to advisory status.
- **Confidence (`confidence`):** Calibrated (`HIGH` | `MEDIUM` | `LOW`) against verified evidence completeness (`HIGH` disallowed when telemetry or KB evidence is missing or tools failed; `LOW` enforced on zero telemetry + zero KB or `MAX_ITERATIONS_REACHED`).
- **Data Limitations (`data_limitations`):** Missing telemetry, unfound/failed KB search, quarantined hallucinations, rewritten control claims, prompt-injection sanitization notices, and simulated data origin (`is_simulated=true`).

## 5. Evidence-Grounding Implementation
- `enforce_evidence_grounding` cross-checks numeric sensor tokens against `EvidenceCollector.measured_numeric_values` (tolerance `<= 0.05` after stripping machine IDs/timestamps), quarantining fabricated sensor claims into `data_limitations`.
- Filename mentions (`*.pdf`, `*.docx`, `*.txt`, `*.md`, `*.csv`) in `document_evidence_and_citations` are cross-checked against `evidence.cited_filenames`, dropping any unverified/hallucinated file reference with explicit limitation notice.
- Machine-control execution claims (`stopped spindle`, `changed PLC`, etc.) are rewritten to `"Advisory check only (no machine control or maintenance was executed): ..."`.

## 6. Agent & RAG Integration
- Existing P3-D3 `search_knowledge_base` tool and SQL `ADR-008` filtering feed authorized, sanitized excerpts and deterministic citations directly into `EvidenceCollector` inside `BoundedReActPlanner.run`.
- `ToolExecutionContext` preserves authenticated `current_user`, locked `target_machine_id`, and `model_router` across tool execution, planner reasoning, and synthesis without introducing any parallel retrieval path.
- Added propagation of `untrusted_content_sanitized` from `search_knowledge_base` into `PlannerExecutionResult.injection_events` so poisoned KB documents are audited via `AGENT_PROMPT_INJECTION_SANITIZED`.

## 7. Security & RBAC Verification
- Preserved JWT auth, `Capability.RUN_AGENTIC_DIAGNOSTICS`, `Capability.SEARCH_KNOWLEDGE_BASE`, `ADR-008` classification (`VIEWER` <= `INTERNAL`, `ENGINEER` <= `CONFIDENTIAL`, `RESTRICTED` `ADMIN`-only), department matching, machine-scope locking, secret redaction, and prompt-injection wrapping (`<UNTRUSTED_USER_REQUEST>`, `<UNTRUSTED_TOOL_DATA>`).
- Verified unauthorized `PRESS-001` and `RESTRICTED` documents never enter `REPORT_SYNTHESIS` prompts or `DiagnosticReport` outputs.

## 8. Files Created
- `backend/app/agent/synthesizer.py`
- `backend/tests/test_grounded_diagnostic_synthesis.py`
- `docs/progress/DAY-18-REPORT.md`

## 9. Files Modified
- `backend/app/ai/router.py`
- `backend/app/agent/planner.py`
- `backend/app/agent/__init__.py`
- `backend/tests/test_knowledge_base_postgres_integration.py`
- `PROJECT_STATE.md`
- `WORK_LOG.md`
- `NEXT_ACTIONS.md`

## 10. Files Deleted
- None

## 11. Database & Migration Changes
- No schema migration required; existing `DiagnosticSession.final_report_json`, `DiagnosticTrace`, `Document`, and `DocumentChunk` (`Vector(768)`) models support full P3-D4 persistence cleanly.

## 12. Dependencies Added or Removed
- None

## 13. Tests Executed & Exact Results
- **Full Unfiltered Host Suite (`.\.venv\Scripts\pytest.exe -v`):**
  - **122 passed, 0 failed, 0 skipped** in `138.01s` (`0:02:18`).
  - Includes 4 new Day 18 test functions in `tests/test_grounded_diagnostic_synthesis.py`, new live Day 18 synthesis E2E `test_live_day18_grounded_diagnostic_synthesis_postgres_and_ollama` in `tests/test_knowledge_base_postgres_integration.py`, and all P3-D1, P3-D2, P3-D3, Phase 1, and Phase 2 suites.
- **Sandboxed Suite (`.\.venv\Scripts\pytest.exe -m "not postgres and not ollama" -v`):**
  - **104 passed, 0 failed, 18 deselected** in `16.21s`.
- **Git Ignore & Secret Scan:**
  - `git check-ignore -v .env backend\.venv storage\documents\test.pdf`: all matched `.gitignore`.
  - Regex secret scan across `backend\app`, `backend\alembic`, `backend\tests`: `0` matches.

## 14. Ruff Results
- `.\.venv\Scripts\ruff.exe check app tests alembic`: **`All checks passed!`** (`0` errors)
- `.\.venv\Scripts\ruff.exe format --check app tests alembic`: **`108 files already formatted`**

## 15. Alembic Results
- `.\.venv\Scripts\alembic.exe current`: `0003_knowledge_base_documents (head)`
- `.\.venv\Scripts\alembic.exe check`: `No new upgrade operations detected.`

## 16. PostgreSQL & Ollama Integration Results
- Verified development DB `sovereign_workbench` remained untouched: `assets_count=5`, `docs_count=0`, `chunks_count=0`, `diag_sessions_count=0`, `audits_count=0`.
- Live PostgreSQL + Ollama (`qwen2.5:3b` + `nomic-embed-text:latest`) test `test_live_day18_grounded_diagnostic_synthesis_postgres_and_ollama` uploaded/indexed `cnc001_thermal_sop.pdf` (`CONFIDENTIAL`, `v2.4`, Page 3) and unauthorized `press001_restricted_secret.txt` (`RESTRICTED`), injected `OVERHEATING` telemetry on `CNC-001`, ran both direct `GroundedDiagnosticSynthesizer.synthesize` and full `POST /api/v1/diagnostic-sessions`, verified exact 5 sensor readings, Page 3 citation preservation, prompt-injection sanitization, zero `RESTRICTED` leakage, and PostgreSQL persistence (`DiagnosticSession`, `AuditLog`).

## 17. Bugs Discovered & Fixed
- Fixed `_CombinedKBDiagStore`/`_CombinedKBDiagFakeSession` MRO & sync-vs-async FastAPI override handling in `test_grounded_diagnostic_synthesis.py`.
- Observed during initial live `qwen2.5:3b` run that LLM concise sensor echoes + canonical provenance lines produced 10 `exact_sensor_readings` items and `"No missing-evidence flags."` echoed into `data_limitations`; fixed by deduplicating verified LLM echoes against canonical full-provenance readings, deduplicating canonical citations by `chunk_id`/`filename+page`, and changing empty missing-evidence block text to `"- None observed."`.

## 18. Known Limitations
- Frontend SCADA console (`P3-D5`–`P3-D6` / Days 20–21) and Phase 4 hardening/air-gap checks remain pending subsequent development days.
- `MultimodalVisionProvider` and `OCRProvider` remain inactive (`is_implemented = False`).

## 19. Git Commit Hashes
- Implementation commit: `b276bfb9f090c67d124d4ce20dbda33a17e2ea75` (`feat(agent): implement grounded seven-section diagnostic synthesis`) — recorded in follow-up state-sync commit.

## 20. Remote Push Verification
- Verified against `origin/main` via `git ls-remote origin refs/heads/main`.
