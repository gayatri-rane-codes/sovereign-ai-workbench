# System Architecture — Sovereign AI Workbench

## 1. Architectural Overview

The Sovereign AI Workbench is a modular, locally hosted, read-only industrial diagnostic platform. It isolates untrusted inputs (user prompts, uploaded manuals, simulated/logged machine messages) from privileged backend capabilities (database writes, authorization checks, telemetry state, and local LLM orchestration).

```
+-----------------------------------------------------------------------------------+
|                      Frontend Console (React + Vite + Tailwind)                   |
|  Auth | Asset Overview | Live Telemetry | Fault Console | Agent Workbench | KB    |
|  Audit Trail | System Health & Sovereignty Status                                 |
+-----------------------------------------+-----------------------------------------+
                                          | HTTPS / HTTP (Localhost / LAN, JWT)
                                          v
+-----------------------------------------------------------------------------------+
|                            FastAPI Application Layer                              |
|  +------------------+  +------------------+  +---------------------------------+  |
|  | Auth & RBAC      |  | Telemetry &      |  | Knowledge Base (RAG) Service    |  |
|  | Middleware       |  | Simulator API    |  | Upload -> Extract -> Chunk ->   |  |
|  | (JWT, Machine    |  | (Deterministic   |  | Embed -> pgvector + Citations   |  |
|  |  Scope, Audit)   |  |  Fault Engine)   |  |                                 |  |
|  +--------+---------+  +--------+---------+  +----------------+----------------+  |
|           |                     |                             |                   |
|           v                     v                             v                   |
|  +-----------------------------------------------------------------------------+  |
|  |                      Controlled Agentic Orchestrator                        |  |
|  |  Planner / ReAct Loop (MAX_ITERATIONS = 5) -> Grounded Report Synthesizer   |  |
|  |  +-----------------------------------------------------------------------+  |  |
|  |  | Safe Tool Executor (Allowlisted Read-Only Registry, Machine Lock,     |  |  |
|  |  | RBAC Check, Input Validation, Sanitization, Timeout, Safe Trace)      |  |  |
|  |  +-----------------------------------------------------------------------+  |  |
|  +--------------------------------------+--------------------------------------+  |
|                                         |                                         |
|  +--------------------------------------v--------------------------------------+  |
|  |                     Modular Local AI Provider Layer                         |  |
|  |  Task-Aware Model Router -> Ollama Provider (qwen2.5:3b, nomic-embed-text)  |  |
|  |  [Future Extension Point: Multimodal / OCR / Vision Models]                 |  |
|  +--------------------------------------+--------------------------------------+  |
+-----------------------------------------+-----------------------------------------+
                                          |
           +------------------------------+------------------------------+
           v                                                             v
+-----------------------------+                           +-------------------------+
| PostgreSQL 16 + pgvector    |                           | Local Ollama Runtime    |
| - Users & Machine Scopes    |                           | - qwen2.5:3b (text)     |
| - Assets & Telemetry        |                           | - nomic-embed-text      |
| - Alerts, Events, Maint.    |                           | - Local Model Weights   |
| - Docs, Chunks, Embeddings  |                           | - No External Egress    |
| - Immutable Audit Logs      |                           +-------------------------+
+-----------------------------+
```

## 2. Core Subsystems

### 2.1 Identity, Authentication, and Authorization
- **JWT Authentication:** Stateless signed access tokens with configurable expiration, password hashing using strong adaptive hashing (`bcrypt` / `argon2` via standard Python security libraries), and explicit backend token verification on every protected route.
- **Role-Based Access Control (RBAC):** Three roles — `VIEWER`, `ENGINEER`, `ADMIN`.
- **Machine-Level Isolation:** Every non-admin user has an explicit list of authorized `machine_id` assignments (`UserMachineScope`) and a `department` assignment on `User`. Requests targeting an unassigned `machine_id` are denied at the backend (`403 Forbidden`) and logged to the audit trail.
- **Document-Level Authorization:** Knowledge documents carry `access_level` (`PUBLIC`, `INTERNAL`, `CONFIDENTIAL`, `RESTRICTED`), `department`, and optional `machine_id` metadata. Per ADR-008, retrieval queries enforce a conjunction of role classification ceiling (`VIEWER`: up to `INTERNAL`; `ENGINEER`: up to `CONFIDENTIAL`; `ADMIN`: all), matching `department`, and authorized `machine_id` scope in SQL/pgvector before chunks are returned to either the user or the agent (so two users with the same role do not share identical access across differing departments or machines).
- **Immutable Audit Trail:** Security-relevant events (login attempts, access denials, fault injections, document uploads/deletions, diagnostic runs, tool invocations) are written to an append-only audit log table (no update/delete APIs exposed).

### 2.2 Industrial Telemetry Simulator
- **Assets:** `CNC-001`, `CNC-002`, `PRESS-001`, `PUMP-001`, `MOTOR-001`.
- **Parameters:** `temperature`, `vibration`, `pressure`, `rpm`, `motor_current`.
- **Fault Profiles:** `NORMAL`, `OVERHEATING`, `HIGH_VIBRATION`, `LOW_PRESSURE`, `MOTOR_OVERCURRENT`, `COMBINED_OVERHEATING_VIBRATION`.
- **Design:**
  - Deterministic seeded generator producing realistic operating baselines per asset class plus configurable fault curves and noise bounds.
  - Background/scheduled or step-driven tick generator writing historical time-series samples to PostgreSQL, evaluating threshold rules to emit alerts/events, and serving live polling/streaming endpoints.
  - Every telemetry record and API payload includes explicit simulation attribution (`is_simulated: true`, `data_origin: "SIMULATED"`).
  - Fault injection endpoint restricted to `ENGINEER` (for assigned machines) and `ADMIN`.

### 2.3 Modular AI Provider & Task-Aware Model Router
- **Provider Abstraction:** Abstract base interfaces for `TextGenerationProvider`, `EmbeddingProvider`, and future `MultimodalVisionProvider` / `OCRProvider`.
- **Initial Concrete Provider:** `OllamaProvider` communicating over local HTTP (`httpx`) to the local Ollama instance (`http://localhost:11434` by default, configurable via environment).
- **Initial Models:**
  - Reasoning & report synthesis: `qwen2.5:3b`
  - Dense embeddings: `nomic-embed-text`
- **Task-Aware Router:** Routes tasks (`diagnostic_reasoning`, `report_synthesis`, `embedding`, and future `ocr` / `image_understanding`) to configured local models, exposing model health/availability checks without hardcoding Ollama specifics into business logic.
- **Multimodal Readiness:** Interfaces and document pipeline hooks are structured so scanned PDFs, engineering diagrams, and image inputs can be routed to local vision/OCR models in later extensions without rewriting the orchestrator or API layer. Capabilities remain marked unimplemented until built and verified.

### 2.4 Controlled Agentic Diagnostic Engine
- **Execution Model:** Bounded ReAct-style planner loop (`MAX_ITERATIONS = 5`) coordinated by trusted Python backend code.
- **Allowlisted Read-Only Tool Registry:**
  1. `get_machine_status`
  2. `get_latest_sensor_data`
  3. `get_sensor_history`
  4. `get_active_alerts`
  5. `get_machine_events`
  6. `get_error_logs`
  7. `get_maintenance_history`
  8. `get_machine_health`
  9. `search_knowledge_base`
- **Security Controls inside Tool Executor:**
  - **Server-Side RBAC & Machine Locking:** The authenticated user context and target `machine_id` are bound outside the LLM prompt. Even if the LLM emits a different `machine_id` in a tool call, the Tool Executor rejects or clamps against the authorized scope and logs the violation.
  - **Strict Schema Validation:** Tool arguments validated with Pydantic v2 before execution; unknown tools or malformed parameters fail safely.
  - **Prompt-Injection Defense:** Retrieved RAG chunks, error logs, and maintenance notes are wrapped as untrusted data blocks, scanned/stripped for instruction-override patterns, and prevented from triggering unapproved tools.
  - **Timeouts & Iteration Caps:** Per-tool timeout, per-LLM-call timeout, and strict 5-iteration hard limit.
  - **Safe Execution Trace:** Records tool name, sanitized parameters, status (`SUCCESS`/`DENIED`/`ERROR`/`TIMEOUT`), duration in ms, and factual result summary. Private chain-of-thought is never returned to the client.
- **Grounded Diagnostic Synthesis:** Produces a structured 7-section report (ADR-005) containing: (1) Observed Telemetry, (2) Exact Sensor Readings, (3) Document Evidence and Citations, (4) Root Cause Hypotheses, (5) Recommended Physical Checks, (6) Confidence (`HIGH`/`MEDIUM`/`LOW`), and (7) Data Limitations.
- **Tool-Calling Strategy Verification (ADR-010):** The selected local model's (`qwen2.5:3b`) native tool-calling and structured-output capabilities via Ollama will be experimentally verified in Phase 2 before finalizing the ReAct planner protocol.

### 2.5 Local RAG Pipeline
- **Ingestion Flow:**
  1. Validate file extension (`PDF`, `DOCX`, `TXT`, `MD`, `CSV`), MIME/content signature, size limit, and metadata schema.
  2. Compute SHA-256 hash; reject or reference existing duplicates to prevent redundant indexing.
  3. Update document state (`UPLOADED` -> `INDEXING`).
  4. Extract text locally (`pypdf` with page numbers preserved, `python-docx`, UTF-8 text/MD/CSV readers).
  5. Split into configurable overlapping chunks retaining `page_number` and source metadata (`machine_id`, `machine_type`, `department`, `version`, `access_level`, `filename`).
  6. Generate embeddings locally via `nomic-embed-text` (the exact output vector dimension must be experimentally verified against the live local model before fixing the `pgvector` column dimension in migrations, per ADR-009).
  7. Persist chunks and vectors in PostgreSQL `pgvector`; transition status to `INDEXED` (or `FAILED` with safe error reason).
- **Retrieval Flow:**
  - Embed query locally -> filter by user `access_level`, authorized `machine_id`s, and optional metadata filters -> cosine similarity search in `pgvector` -> return chunks with document title, version, filename, and page number citations.

### 2.6 Frontend Operations Console
- **Architecture:** Single-page React + Vite application styled with Tailwind CSS using an industrial SCADA/observability aesthetic (`#0B0F19` primary canvas, `#111827` panels, `#1E293B` borders, Emerald/Amber/Crimson/Cyan semantic indicators, `JetBrains Mono` / `Fira Code` for machine IDs, timestamps, and sensor telemetry).
- **Persistent Safety Banners:** Always visible top-bar indicators showing `ON-PREMISE INFERENCE` and `READ-ONLY ADVISORY — NO ACTUATOR CONTROL`, plus truthful backend/Ollama connectivity health status.

## 3. Target Repository Layout (Planned)

```
sovereign-ai-workbench/
├── MASTER_PROJECT_CONTEXT.md
├── PROJECT_STATE.md
├── WORK_LOG.md
├── NEXT_ACTIONS.md
├── README.md
├── .gitignore                       # Python exclusions now; add Node/Vite exclusions pre-Phase 3 (ADR-012)
├── docker-compose.yml               # Planned (Phase 1)
├── .env.example                     # Planned (Phase 1)
├── docs/
│   ├── ARCHITECTURE.md
│   ├── DEVELOPMENT_ROADMAP.md
│   ├── DEVELOPMENT_RULES.md
│   ├── REPORTING_TEMPLATE.md
│   ├── DECISIONS.md
│   └── progress/
│       ├── INITIALIZATION-REPORT.md
│       └── DAY-01-REPORT.md ... DAY-30-REPORT.md
├── backend/                         # Planned (Phase 1+)
│   ├── app/
│   │   ├── api/                     # FastAPI routers
│   │   ├── core/                    # Config, security, JWT, RBAC, logging
│   │   ├── db/                      # Engine, base, migrations (Alembic)
│   │   ├── models/                  # SQLAlchemy ORM models
│   │   ├── schemas/                 # Pydantic v2 schemas
│   │   ├── services/
│   │   │   ├── simulator/           # Deterministic industrial telemetry engine
│   │   │   ├── ai/                  # Provider abstraction, Ollama client, router
│   │   │   ├── agent/               # Tool registry, executor, ReAct planner, synthesizer
│   │   │   ├── rag/                 # Ingestion, extraction, chunking, retrieval
│   │   │   └── audit/               # Immutable audit log writer & query service
│   │   └── main.py
│   ├── tests/                       # Unit, API, integration, security tests
│   └── pyproject.toml / requirements.txt
└── frontend/                        # Planned (Phase 3+)
    ├── src/
    │   ├── components/
    │   ├── pages/
    │   ├── services/
    │   ├── context/
    │   └── styles/
    └── package.json                   # Frontend unit/component tests: Vitest + React Testing Library (ADR-011)
```

## 4. Trust Boundaries & Data Flow Security

1. **Browser -> FastAPI:** Authenticated via JWT; all inputs validated via Pydantic v2; RBAC & machine scope checked before any service executes.
2. **FastAPI -> Ollama:** Only sanitized context, structured tool definitions, and explicitly authorized telemetry/RAG snippets are sent; LLM responses are parsed strictly and validated against allowlists.
3. **Uploaded Documents -> RAG Store -> LLM:** Documents are treated as untrusted input at ingestion (size/type validation, safe parsing) and at inference (structural data delimiters + prompt-injection filtering).
4. **FastAPI -> PostgreSQL:** Parameterized SQLAlchemy queries only; LLM never generates or executes SQL.
