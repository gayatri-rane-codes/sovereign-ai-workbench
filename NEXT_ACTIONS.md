# NEXT_ACTIONS.md

Ordered backlog of upcoming engineering tasks. Only tasks verified complete should be marked `DONE`.

---

## Immediate Initialization Closure (Current Session)

| Task ID | Description | Priority | Dependencies | Completion Criteria | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| INIT-05 | Update `README.md` and verify cross-document consistency, zero forbidden terms, and zero secrets | High | Stage 4 files | Professional `README.md` consistent with architecture & rules; grep checks pass | DONE |
| INIT-06 | Stage, commit, and push initialization documentation to `origin/main` | High | INIT-05 | Commit created on `main`, pushed to GitHub, remote SHA verified | DONE |
| INIT-07 | Create `docs/progress/INITIALIZATION-REPORT.md` and update final commit reference | High | INIT-06 | Complete initialization report saved on disk; stop before Day 1 | DONE |
| INIT-08 | Complete project onboarding/context recovery (`PROJECT-CONTEXT-RECOVERY-REPORT.md`) | High | INIT-07 | Repository & all docs inspected; Sections A–H report saved | DONE |
| INIT-09 | Reconcile approved ADRs (`ADR-005`–`ADR-012`), doc authorization matrix, reporting template, and state files | High | INIT-08 + Review | Reconciled docs validated, committed (`27edcff5f682f616a85f0b4ec6907345ae5a944c`), pushed to `origin/main`, and `PROJECT-RECONCILIATION-REPORT.md` saved | DONE |

---

## Phase 1 — Foundation (`COMPLETED AND VERIFIED`)

| Task ID | Description | Priority | Dependencies | Completion Criteria | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| P1-D1 | Verify local toolchain (Python 3.11+, Docker, Postgres/pgvector, Ollama), finalize repo layout, create `.env.example` and `docker-compose.yml` | High | INIT-07 + Owner Approval | Toolchain report recorded, Compose validates cleanly, `DAY-01-REPORT.md` written & pushed | DONE |
| P1-D2 | Scaffold FastAPI backend, Pydantic v2 settings, structured logging, SQLAlchemy DB connection, `/health` endpoint, `pytest` setup | High | P1-D1 | FastAPI boots locally, DB health check passes, initial pytest passes, `DAY-02-REPORT.md` pushed | DONE |
| P1-D3 | Create Alembic migrations, `pgvector` extension, core ORM models, and deterministic asset seeds (`CNC-001`..`MOTOR-001`) | High | P1-D2 | Migrations apply cleanly on empty DB; 5 assets seeded idempotently; tests pass | DONE |
| P1-D4 | Implement password hashing, JWT auth (`/auth/login`, `/auth/me`), and admin user/machine-scope management | High | P1-D3 | Auth & token expiration/tamper tests pass | DONE |
| P1-D5 | Implement RBAC (`VIEWER`/`ENGINEER`/`ADMIN`), machine-level isolation, and immutable `AuditLog` foundation | High | P1-D4 | Security tests verify cross-machine denial and audit recording | DONE |
| P1-D6 | Implement deterministic telemetry simulator (5 assets, 5 sensors, 6 fault scenarios), fault injection API, and telemetry query APIs | High | P1-D5 | All readings tagged simulated; fault injection restricted to authorized roles; tests pass | DONE |
| P1-D7 | Phase 1 integration tests, clean DB migration check, and Phase 1 review | High | P1-D6 | Full Phase 1 `pytest` suite passes without skipped/relaxed assertions | DONE |

---

## Phase 2 — Agentic AI (`COMPLETED AND VERIFIED`)

| Task ID | Description | Priority | Dependencies | Completion Criteria | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| P2-D1 | Define `TextGenerationProvider` / `EmbeddingProvider` / future multimodal interfaces, implement `OllamaProvider` (`httpx`), verify `qwen2.5:3b` & `ADR-010` benchmark | High | P1-D7 + Owner Approval | Interfaces & `OllamaProvider` unit + live Ollama tests pass; `ADR-010` evaluated (`DAY-08-REPORT.md`) | DONE |
| P2-D2 | Implement task-aware `ModelRouter` (`diagnostic_reasoning`, `report_synthesis`, `embedding`), `/system/health` & `/system/sovereignty`, router tests | High | P2-D1 | Router & health/sovereignty endpoints pass mocked and live local checks | DONE |
| P2-D3 | Implement the 9 allowlisted read-only diagnostic tools, Pydantic v2 parameter schemas, and structured tool outputs | High | P2-D2 | All 9 read-only tools registered, validated, and tested | DONE |
| P2-D4 | Implement bounded ReAct diagnostic planner (`MAX_ITERATIONS = 5`), safe execution traces, and session persistence | High | P2-D3 | Bounded ReAct loop and session trace tests pass | DONE |
| P2-D5 | Implement RBAC-aware `ToolExecutor`, target-machine locking inside agent execution, and per-tool audit enforcement | High | P2-D4 | Unauthorized/cross-machine tool attempts blocked and audited | DONE |
| P2-D6 | Implement prompt-injection defenses, untrusted content wrappers, and sanitization across agent/log inputs | High | P2-D5 | Adversarial payload tests pass cleanly | DONE |
| P2-D7 | Execute Phase 2 end-to-end integration & security testing against live Ollama and telemetry DB; Phase 2 review | High | P2-D6 | Full Phase 2 pytest & live security checks pass with zero skips | DONE |

---

## Phase 3 — RAG & Application Integration (`IN PROGRESS`)

| Task ID | Description | Priority | Dependencies | Completion Criteria | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| P3-D1 | Implement `Document` & `DocumentChunk` (`pgvector(768)`) ORM models, `0003` migration, validated upload/list/detail/delete APIs, and role-gated `re-index` (`501`) | High | P2-D7 + Owner Approval | Models, migrations, validation, delete/reindex role restrictions, and tests pass | DONE |
| P3-D2 | Implement local document text extraction, deterministic chunking, `nomic-embed-text` `pgvector(768)` indexing, and status lifecycle | High | P3-D1 + Owner Approval | Extraction, chunking, embeddings, and `INDEXED`/`FAILED` lifecycle pass unit & PostgreSQL+Ollama tests | DONE |
| P3-D3 | Implement permission-aware `pgvector` semantic retrieval, `ADR-008` SQL predicates, deterministic source citations, and `search_knowledge_base` agent/API integration | High | P3-D2 + Owner Approval | Vector similarity search with SQL `ADR-008`/machine scope filtering, citations, `/search` endpoint, and agent tool tests pass (`117 passed`) | DONE |
| P3-D4 | Implement grounded 7-section diagnostic synthesis uniting measured telemetry and retrieved KB citations | High | P3-D3 + Owner Approval | Synthesizer enforces factual/citation separation and confidence/limitation rules across scenarios (`122 passed`) | DONE |
| P3-D5 | Scaffold React + Vite + Tailwind CSS SCADA frontend (`ADR-011`, `ADR-012`), auth, asset dashboard, live/historical telemetry, alerts/events | High | P3-D4 + Owner Approval | Frontend `.gitignore` exclusions added, UI scaffolding builds & tests pass | PENDING |

---

## Future Phases (High-Level Queued Milestones)

- **Phase 3 (Days 15–21):** Local RAG pipeline (`PDF`, `DOCX`, `TXT`, `MD`, `CSV`), SHA-256 deduplication, `pgvector` storage, permission-aware retrieval + citations, grounded 7-section diagnostic synthesis, and 15-module React/Vite/Tailwind industrial console.
- **Phase 4 (Days 22–28):** Frontend polish, comprehensive RBAC/isolation & adversarial prompt-injection tests, RAG grounding evaluation, offline/no-egress verification, integration bugfixing, deployment documentation.
- **Final Days (Days 29–30):** Full regression & security audit, release commit/push verification, `DAY-30-REPORT.md`.
