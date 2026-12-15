# Project Context Recovery Report — Sovereign AI Workbench

- **Date:** 2026-12-15
- **Project:** Sovereign On-Premise Agentic AI Workbench using Open-Weight Multimodal LLMs for Confidential Industrial Work
- **Classification:** Independent personal engineering project
- **Status:** Onboarding and context recovery completed — awaiting ChatGPT and project owner review before Phase 1 Day 1 execution

---

## A. Repository Verification

- **Opened Workspace Path:** `E:\Sovereign-AI-Workbench`
- **Actual Git Repository Root:** `E:/Sovereign-AI-Workbench/sovereign-ai-workbench` (`E:\Sovereign-AI-Workbench\sovereign-ai-workbench`)
- **Active Git Branch:** `main` (tracking `origin/main`, `remotes/origin/HEAD -> origin/main`; no other local or remote branches, no tags)
- **Remote Repository URL:** `https://github.com/gayatri-rane-codes/sovereign-ai-workbench.git` (both `fetch` and `push`)
- **Latest Commit (`HEAD`):** `4319317d2a1440e9e54b6570bd29878d1b83cded` (`docs(progress): add initialization report and finalize init state`, by Gayatri Rane on `Tue Dec 15 20:47:05 2026 +0530`)
- **Recent Commit History (all 3 commits in repository):**
  1. `4319317d2a1440e9e54b6570bd29878d1b83cded` — `docs(progress): add initialization report and finalize init state`
  2. `11e465837cf00c0c20ea4ab294692719fe2237ad` — `docs(init): initialize project context, architecture, roadmap, and tracking`
  3. `d575823afc32e8864f30ee524556725163d2db66` — `Initial commit`
- **Working-Tree Status (prior to creating this report):** Clean (`On branch main`, `Your branch is up to date with 'origin/main'`, `nothing to commit, working tree clean`)
- **Git Environment Note:** Invoking `git` against `E:\Sovereign-AI-Workbench\sovereign-ai-workbench` triggers a Windows ownership check (`fatal: detected dubious ownership in repository`) because the directory owner is `BUILTIN/Administrators` while the current user is `GAYATRI/Administrator`; read-only verification succeeded by passing `-c safe.directory=E:/Sovereign-AI-Workbench/sovereign-ai-workbench`.

---

## B. Documentation Inspection

All repository files outside `.git/` were enumerated and read completely:

| Document / File | Location | Read Status | Lines |
| :--- | :--- | :--- | :--- |
| `MASTER_PROJECT_CONTEXT.md` | `MASTER_PROJECT_CONTEXT.md` | Read completely | 150 |
| `PROJECT_STATE.md` | `PROJECT_STATE.md` | Read completely | 69 |
| `WORK_LOG.md` | `WORK_LOG.md` | Read completely | 65 |
| `NEXT_ACTIONS.md` | `NEXT_ACTIONS.md` | Read completely | 36 |
| `README.md` | `README.md` | Read completely | 50 |
| `.gitignore` | `.gitignore` | Read completely | 223 |
| `ARCHITECTURE.md` | `docs/ARCHITECTURE.md` | Read completely | 169 |
| `DECISIONS.md` | `docs/DECISIONS.md` | Read completely | 33 |
| `DEVELOPMENT_ROADMAP.md` | `docs/DEVELOPMENT_ROADMAP.md` | Read completely | 163 |
| `DEVELOPMENT_RULES.md` | `docs/DEVELOPMENT_RULES.md` | Read completely | 69 |
| `REPORTING_TEMPLATE.md` | `docs/REPORTING_TEMPLATE.md` | Read completely | 79 |
| `INITIALIZATION-REPORT.md` | `docs/progress/INITIALIZATION-REPORT.md` | Read completely | 95 |

- **Missing or Inaccessible Documents:** None. All documentation files referenced in the onboarding prompt were located in the repository and read in full.

---

## C. Project Understanding

### 1. Problem Being Solved
Industrial operations generate confidential machine telemetry, error logs, maintenance histories, standard operating procedures (SOPs), and proprietary engineering manuals. Transmitting this data to external cloud AI APIs creates intellectual property leakage, privacy/compliance exposure, and external network dependency risks. The project solves this by providing a 100% locally executable, read-only Agentic AI Workbench for industrial diagnostics and decision support.

### 2. Main Objectives
1. Operate entirely on-premise with zero external AI inference APIs.
2. Run open-weight locally hosted models via Ollama (with modular extension points for future local multimodal/OCR/vision models, without claiming multimodal features until built and verified).
3. Retrieve permission-filtered evidence from confidential industrial documents with source and page-level citations.
4. Access deterministic, explicitly labeled simulated live and historical machine telemetry.
5. Synthesize structured, evidence-grounded diagnostic reports that separate observed facts from hypotheses.
6. Enforce backend Role-Based Access Control (`VIEWER`, `ENGINEER`, `ADMIN`).
7. Enforce strict machine-level data isolation per user.
8. Defend architecturally against prompt injection from untrusted documents, logs, and user inputs.
9. Maintain immutable audit logs of security events, data access, and agent tool invocations.
10. Remain strictly read-only advisory with zero PLC actuator or physical machine-control capabilities.

### 3. Core Architecture
- **Frontend Console:** Single-page React + Vite + Tailwind CSS application communicating over HTTP/HTTPS with JWT authentication.
- **FastAPI Application Layer:**
  - Auth & RBAC Middleware (JWT validation, role checks, machine-scope enforcement, append-only `AuditLog`).
  - Telemetry & Simulator API (deterministic fault engine writing and serving simulated readings, alerts, events, error logs, and maintenance records).
  - Knowledge Base (RAG) Service (file validation, SHA-256 deduplication, local text extraction, chunking, local embedding, `pgvector` storage, permission-aware retrieval).
  - Controlled Agentic Orchestrator (ReAct planner loop capped at `MAX_ITERATIONS = 5`, trusted Python `ToolExecutor`, grounded report synthesizer).
  - Modular Local AI Provider Layer (`TextGenerationProvider`, `EmbeddingProvider`, future `MultimodalVisionProvider`/`OCRProvider`, `Task-Aware ModelRouter`, `OllamaProvider` via `httpx`).
- **Storage & Runtime:** PostgreSQL 16 + `pgvector` as the unified relational and vector store (ADR-004); local Ollama runtime (`qwen2.5:3b` and `nomic-embed-text`).
- **Trust Boundaries:** The LLM never queries PostgreSQL directly, never receives shell access, never chooses user permissions, and never operates actuators.

### 4. Technology Stack
- **Backend:** Python 3.11+, FastAPI, SQLAlchemy, Pydantic v2, `httpx`, `pypdf`, `python-docx`, Alembic.
- **Database:** PostgreSQL 16 with `pgvector`.
- **Local AI:** Ollama (`qwen2.5:3b` for reasoning/synthesis, `nomic-embed-text` for embeddings).
- **Frontend:** React, Vite, Tailwind CSS, Lucide React, Recharts.
- **Testing & Ops:** `pytest` (unit, API, integration, security), frontend testing tools, Docker Compose, `.env` configuration, structured logging.

### 5. Functional Modules (15 Required Frontend Console Modules)
1. Authentication
2. Asset Overview Dashboard
3. Asset Diagnostic Details
4. Live Telemetry
5. Historical Charts
6. Alerts and Events
7. Fault Injection Console
8. Agentic Diagnostic Workbench
9. Agent Execution Trace
10. Structured Diagnostic Reports
11. Knowledge Base Manager
12. Document Upload and Indexing
13. Semantic Search Testing
14. Audit Trail
15. System Health and Sovereignty Status

### 6. Industrial Simulator
- **Assets (5):** `CNC-001`, `CNC-002`, `PRESS-001`, `PUMP-001`, `MOTOR-001`.
- **Telemetry Parameters (5):** Temperature, Vibration, Pressure, RPM, Motor current.
- **Fault Scenarios (6):** `NORMAL`, `OVERHEATING`, `HIGH_VIBRATION`, `LOW_PRESSURE`, `MOTOR_OVERCURRENT`, `COMBINED_OVERHEATING_VIBRATION`.
- **Behavior & Controls:** Deterministic generation suitable for testing, historical storage/querying, explicit `is_simulated: true` / `data_origin: "SIMULATED"` attribution, and fault injection restricted to `ENGINEER` (assigned machines) and `ADMIN`.

### 7. Agent Tool Registry & Execution Guardrails
- **Allowlisted Read-Only Tools (9):**
  1. `get_machine_status`
  2. `get_latest_sensor_data`
  3. `get_sensor_history`
  4. `get_active_alerts`
  5. `get_machine_events`
  6. `get_error_logs`
  7. `get_maintenance_history`
  8. `get_machine_health`
  9. `search_knowledge_base`
- **Guardrails:** `MAX_ITERATIONS = 5` hard limit; server-side RBAC and machine-level isolation bound outside the LLM prompt; target `machine_id` locking; Pydantic v2 argument validation; per-tool and per-LLM timeouts; untrusted content wrapping/sanitization; safe execution trace (tool name, sanitized args, status, duration, summary — never private chain-of-thought); audit logging of all tool executions and denials.

### 8. RAG Workflow
- **Supported Formats:** `PDF`, `DOCX`, `TXT`, `MD`, `CSV`.
- **Ingestion Lifecycle:** `UPLOADED` -> `INDEXING` -> `INDEXED` | `FAILED`.
- **Pipeline:** Extension/MIME/size/metadata validation -> SHA-256 duplicate detection -> local extraction (`pypdf` preserving page numbers, `python-docx`, UTF-8 CSV/TXT/MD) -> configurable chunking preserving `page_number` and metadata (`machine_id`, `machine_type`, `department`, `version`, `access_level`, `filename`) -> local embedding via `nomic-embed-text` -> `pgvector` persistence.
- **Operations & Retrieval:** Upload, re-index, delete, status tracking, semantic search testing; SQL/pgvector authorization filtering by `access_level`, department, and authorized `machine_id` prior to returning chunks; traceable citations with filename and page number.

### 9. Authentication and RBAC
- **Authentication:** JWT signed with environment secret, strict `exp` and algorithm verification, adaptive password hashing (`bcrypt` or `argon2`).
- **Roles:** `VIEWER`, `ENGINEER`, `ADMIN`.
- **Permission Matrix (from `docs/DEVELOPMENT_RULES.md`):**
  - `VIEWER`: Read assigned assets/telemetry/alerts/events/logs/maintenance, run read-only diagnostics on assigned machines, search KB within access level & scope, view system health.
  - `ENGINEER`: All `VIEWER` capabilities on assigned machines + inject/reset simulated faults on assigned machines + upload/re-index/delete KB documents within scope.
  - `ADMIN`: Full access across all machines, user/role/machine-scope management, and read-only view of the immutable `AuditLog`.
- **Machine-Level Isolation:** Non-admin users are restricted to explicitly assigned `machine_id` scopes; unauthorized access attempts return `403 Forbidden` and are recorded in `AuditLog`.

### 10. Security Requirements
- Never send data to external AI APIs; never hardcode credentials or commit secrets.
- Never allow direct SQL generation/execution by the LLM, shell execution, or physical actuator control.
- Treat user prompts, uploaded documents, retrieved chunks, error logs, and maintenance notes as untrusted data; enforce prompt-injection defenses in code/architecture rather than relying solely on system prompts.
- Validate all inputs, test all security boundaries (RBAC, machine isolation, adversarial prompt injection), and never claim features complete without verified tests.

### 11. Frontend Standards
- **Visual Style:** High-precision industrial SCADA / operations console inspired by Linear, Grafana, and Palantir Foundry.
- **Palette & Typography:** `#0B0F19` primary background, `#111827` secondary panels, `#1E293B` crisp 1px borders; Emerald (Healthy), Amber (Warning), Crimson (Critical), Cyan (Informational); clean sans-serif UI text + `JetBrains Mono` / `Fira Code` for telemetry, timestamps, IDs, and logs.
- **Strict UI Rules:** Zero emojis anywhere in the UI; Lucide React icons exclusively; no decorative gradients, marketing banners, fake buttons, placeholder panels, or conversational filler.
- **Persistent System Indicators:** `ON-PREMISE INFERENCE` and `READ-ONLY ADVISORY — NO ACTUATOR CONTROL` always visible.

### 12. Expected Diagnostic Output
- Grounded, structured report separating observed facts from hypotheses, with `HIGH` / `MEDIUM` / `LOW` confidence and explicit `Data Limitations` when evidence is incomplete (never fabricating sensor values or citations).
- Note: Section structure differs slightly between the onboarding prompt (6 sections) and repository docs (7 sections) — recorded in **Section F**.

---

## D. Development Workflow

- **Four-Phase 30-Day Schedule (`docs/DEVELOPMENT_ROADMAP.md`):**
  - **Phase 1 (Days 1–7) — Foundation:** Environment/Docker, FastAPI scaffold, DB schema & Alembic migrations (`pgvector`), JWT auth, RBAC + machine isolation + `AuditLog`, deterministic telemetry simulator & APIs, Phase 1 review.
  - **Phase 2 (Days 8–14) — Agentic AI:** `OllamaProvider`, `ModelRouter` & embeddings, 9-tool read-only registry, ReAct planner (`MAX_ITERATIONS = 5`), RBAC tool isolation & machine locking, prompt-injection defense, Phase 2 review.
  - **Phase 3 (Days 15–21) — RAG & Application Integration:** KB upload APIs, extraction & SHA-256 dedup, chunking & `pgvector` storage, permission-aware retrieval & citations, grounded diagnostic synthesis, 15-module React/Vite/Tailwind frontend.
  - **Phase 4 (Days 22–28) — Hardening:** UI compliance & tests, RBAC/isolation suite, adversarial prompt-injection tests, RAG grounding evaluation, offline/no-egress verification, integration bugfixing, deployment docs.
  - **Final Days (Days 29–30):** Full regression & security audit, release verification, `DAY-30-REPORT.md`.
- **Daily Prompt Process:** Project owner requests one daily prompt from ChatGPT -> primary dev agent executes only that day's tasks -> tests & verifies -> updates tracking docs -> commits & pushes to `origin/main` -> writes `docs/progress/DAY-XX-REPORT.md` -> ChatGPT reviews before next day is authorized. Never skip tasks or advance autonomously.
- **Limit-Aware Recovery:** Maintain `PROJECT_STATE.md`, `WORK_LOG.md`, and `NEXT_ACTIONS.md` at every milestone and before limits; on resume, read state files and inspect Git/files first, then continue from the first incomplete task without restarting completed work.
- **GitHub Workflow:** Review `git status` and `git diff`, run relevant tests, verify zero secrets/unrelated files, use Conventional Commits, push to `origin/main`, verify remote SHA, and never force-push or rewrite history.
- **End-of-Day Reporting:** Save truthful daily report at `docs/progress/DAY-XX-REPORT.md` covering actual commands, exact test counts, security checks, limitations, commit hash, and push verification.

---

## E. Current Project State

- **Existing Initialization Work:** Stages 1–7 of project initialization are complete (`README.md`, `MASTER_PROJECT_CONTEXT.md`, `PROJECT_STATE.md`, `WORK_LOG.md`, `NEXT_ACTIONS.md`, `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, `docs/DEVELOPMENT_ROADMAP.md`, `docs/DEVELOPMENT_RULES.md`, `docs/REPORTING_TEMPLATE.md`, and `docs/progress/INITIALIZATION-REPORT.md`).
- **Existing Implementation:** None. No `backend/`, `frontend/`, `docker-compose.yml`, `.env.example`, Alembic migrations, or test suites exist yet.
- **Current Phase and Day:** Pre-Phase 1 — Day 0 (Initialization completed; onboarding/context recovery in progress).
- **Completed Tasks:** `INIT-01` through `INIT-07` (documentation initialization and GitHub sync).
- **Pending Tasks:** `P1-D1` through `P1-D7` (Phase 1), followed by Phases 2–4 and Days 29–30.
- **Known Blockers:** None blocking onboarding. Local runtime dependencies (Python 3.11+, Node.js, Docker / PostgreSQL 16 + `pgvector`, Ollama + `qwen2.5:3b` / `nomic-embed-text`) have not been probed yet and are scheduled for verification in Phase 1 Day 1.

---

## F. Identified Discrepancies

The following discrepancies, ambiguities, and environment observations were found without modifying existing documentation to resolve them:

1. **Workspace Root vs. Nested Git Repository Path:**
   - The onboarding prompt states the repository has been cloned and opened as the current workspace. In practice, the opened workspace is `E:\Sovereign-AI-Workbench`, while the cloned Git repository is nested inside it at `E:\Sovereign-AI-Workbench\sovereign-ai-workbench`.
   - Additionally, `PROJECT_STATE.md`, `WORK_LOG.md`, and `docs/progress/INITIALIZATION-REPORT.md` still list the earlier clone path (`C:\Users\Administrator\.gemini\antigravity\scratch\sovereign-ai-workbench`).
2. **Git Dubious Ownership Warning:**
   - Direct `git` commands in `E:\Sovereign-AI-Workbench\sovereign-ai-workbench` fail with `fatal: detected dubious ownership in repository` due to owner mismatch (`BUILTIN/Administrators` vs. `GAYATRI/Administrator`), requiring `-c safe.directory=E:/Sovereign-AI-Workbench/sovereign-ai-workbench` (or configuring `safe.directory`).
3. **Diagnostic Report Schema Count & Naming (6 Sections vs. 7 Sections):**
   - **Onboarding Prompt (Part 2.8)** specifies **6 sections**: *Observed Telemetry*, *Document Evidence & Citations*, *Root Causes*, *Recommended Checks*, *Confidence*, *Data Limitations*.
   - **Repository Documentation (`MASTER_PROJECT_CONTEXT.md` §6, `docs/ARCHITECTURE.md` §2.4, `docs/DEVELOPMENT_ROADMAP.md` Day 19)** specifies **7 sections**: *Observed Telemetry*, *Exact Sensor Readings*, *Document Evidence and Citations*, *Root Cause Hypotheses*, *Recommended Physical Checks*, *Confidence*, *Data Limitations*.
4. **Daily Report Requirements (Prompt Part 9 vs. `docs/REPORTING_TEMPLATE.md`):**
   - **Prompt Part 9** requires **21 numbered items**, including explicit items for *Tasks attempted*, *Outstanding blockers*, *Remaining tasks*, and separate *Bugs discovered* / *Bugs fixed*.
   - **`docs/REPORTING_TEMPLATE.md`** contains **20 sections** that combine *Bugs and Resolutions*, omit dedicated sections for *Tasks attempted*, *Outstanding blockers*, and *Remaining tasks*, and add *Files Deleted*, *Dependencies Added or Removed*, and *Final Repository State*.
5. **Stale Commit Reference in `PROJECT_STATE.md`:**
   - `PROJECT_STATE.md` lists `Last Successful Git Commit` as `11e465837cf00c0c20ea4ab294692719fe2237ad` (with a parenthetical note about the follow-up commit), whereas actual `HEAD` on `origin/main` is `4319317d2a1440e9e54b6570bd29878d1b83cded`.
6. **Unspecified Document `access_level` Hierarchy Mapping & User `department` Field:**
   - `docs/DEVELOPMENT_RULES.md` §3.1 defers the exact mapping between roles (`VIEWER`, `ENGINEER`, `ADMIN`) and document `access_level` values (`PUBLIC`, `INTERNAL`, `CONFIDENTIAL`, `RESTRICTED`) to Phase 1 Day 5 & Phase 3 Day 15.
   - `docs/ARCHITECTURE.md` §2.1 & §2.5 and `docs/DEVELOPMENT_ROADMAP.md` Day 18 require `department`-based filtering in RAG retrieval, yet Day 3's planned `User` model in `docs/DEVELOPMENT_ROADMAP.md` does not explicitly list a `department` field.
7. **Technical Details Deferred / Not Yet Specified in Architecture Docs:**
   - Embedding vector dimension for `nomic-embed-text` (needed for Day 3 / Day 15 `pgvector` schema migration).
   - Tool-calling protocol for `qwen2.5:3b` via Ollama (native tool-calling vs. structured JSON ReAct prompting, given 3B model reliability considerations).
   - Frontend testing tool selection (`pytest` is specified for backend, whereas frontend testing is left open as "Appropriate frontend testing tools").
   - `.gitignore` currently covers Python tooling only and lacks Node.js/Vite exclusions (e.g., `node_modules/`, `dist/`) needed by Phase 3.
8. **Minor Remote URL Notation Difference:**
   - `MASTER_PROJECT_CONTEXT.md`, `docs/DEVELOPMENT_RULES.md`, and `INITIALIZATION-REPORT.md` omit the `.git` suffix (`https://github.com/gayatri-rane-codes/sovereign-ai-workbench`), whereas the prompt and `origin` remote include `.git`.

---

## G. Understanding Confirmation

In my own technical understanding:

- **What the system does:** Sovereign AI Workbench is an on-premise, read-only industrial diagnostic workbench. It pairs a deterministic 5-asset, 5-sensor, 6-fault telemetry simulator with a local Retrieval-Augmented Generation (RAG) knowledge base and a bounded ReAct diagnostic agent, surfaced through an industrial SCADA-style React console.
- **Why it must run locally:** Industrial telemetry, error logs, maintenance records, and engineering manuals are confidential operational and IP assets that cannot be transmitted to third-party cloud LLM or embedding APIs due to confidentiality, regulatory, and availability constraints. Keeping inference (`qwen2.5:3b`), embeddings (`nomic-embed-text`), and vector storage (`PostgreSQL 16 + pgvector`) local ensures sensitive data stays on-premise.
- **How telemetry and RAG work together:** When diagnosing an asset (e.g., `CNC-001` under `OVERHEATING` or `COMBINED_OVERHEATING_VIBRATION`), the agent gathers live/historical telemetry, alerts, events, error logs, and maintenance history from PostgreSQL, and pairs those quantitative observations with troubleshooting procedures and limits retrieved via semantic + metadata-filtered search over ingested manuals, producing a cited, grounded diagnostic report.
- **How the agent uses restricted tools:** The LLM has zero direct database, shell, or PLC access. Instead, a trusted Python `ToolExecutor` exposes only 9 allowlisted read-only tools, validates arguments with Pydantic v2, locks queries to the target `machine_id`, caps execution at `MAX_ITERATIONS = 5`, sanitizes untrusted retrieved text/logs against prompt injection, and returns a safe execution trace without exposing private chain-of-thought.
- **How RBAC and machine isolation work:** Every protected endpoint enforces JWT authentication, role permissions (`VIEWER`, `ENGINEER`, `ADMIN`), and per-user authorized `machine_id` scopes in backend Python and SQL code before any service, tool, or vector query runs. Document retrieval additionally enforces `access_level`, department, and machine scope predicates inside PostgreSQL/pgvector, and all security events and tool calls are recorded in an append-only `AuditLog`.
- **Why the agent must remain read-only:** Automated LLM reasoning over potentially noisy telemetry or untrusted documents must never directly actuate industrial machinery, modify PLC setpoints, or execute write commands on physical equipment, as misdiagnosis or prompt injection could cause physical safety hazards or equipment damage. Therefore, the system strictly operates in a `READ-ONLY ADVISORY — NO ACTUATOR CONTROL` boundary.
- **How the application will be developed over 30 days:** Development follows four 7-day phases (Phase 1 Foundation, Phase 2 Agentic AI, Phase 3 RAG & Frontend Integration, Phase 4 Hardening) plus Days 29–30 for final regression, security review, and release readiness. Each day is executed strictly one day at a time upon a reviewed prompt, verified with real tests, committed and pushed to `origin/main`, and documented in `docs/progress/DAY-XX-REPORT.md` alongside updated state files (`PROJECT_STATE.md`, `WORK_LOG.md`, `NEXT_ACTIONS.md`).

---

## H. Next Action

Awaiting ChatGPT and project owner review before Phase 1 Day 1 execution.
