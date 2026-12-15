# MASTER_PROJECT_CONTEXT.md

## 1. Project Identity

- **Official Project Name:** Sovereign On-Premise Agentic AI Workbench using Open-Weight Multimodal LLMs for Confidential Industrial Work
- **Repository Name:** `sovereign-ai-workbench`
- **GitHub Repository:** https://github.com/gayatri-rane-codes/sovereign-ai-workbench
- **Default Branch:** `main`
- **Project Classification:** Independent personal engineering project
- **Current Lifecycle Stage:** Project Initialization (Pre-Phase 1 Day 1)

## 2. Core Mission & Scope

Build a 100% locally executable, on-premise Agentic AI Workbench for confidential industrial diagnostics and decision support. Industrial environments generate sensitive telemetry, maintenance records, proprietary SOPs, and engineering manuals that cannot safely be sent to external cloud AI services due to IP exposure, privacy/compliance risk, and internet dependency.

The workbench combines:
- Open-weight local LLMs via Ollama (`qwen2.5:3b` for reasoning/synthesis, `nomic-embed-text` for embeddings, plus modular extension points for future multimodal/OCR/vision models)
- Local Retrieval-Augmented Generation (RAG) backed by PostgreSQL 16 + `pgvector`
- Deterministic industrial telemetry simulation across five representative assets
- A controlled, read-only ReAct-style agentic diagnostic workflow with strict allowlisted tools and bounded execution (`MAX_ITERATIONS = 5`)
- Role-Based Access Control (RBAC), machine-level isolation, document-level authorization, prompt-injection defenses, and immutable audit logging
- An enterprise industrial operations console built with React, Vite, Tailwind CSS, Lucide React, and Recharts

## 3. Non-Negotiable Operational Boundaries

1. **Read-Only Advisory System:** The platform provides diagnostics and decision support only. It must **never** control physical machines, execute PLC commands, or operate actuators.
2. **Sovereign Local Execution:** All inference, embeddings, document extraction, vector storage, and retrieval run locally without external LLM or cloud API calls.
3. **Truthful Capability Reporting:** Multimodal/OCR features must not be claimed as active until their model and processing pipeline are implemented and verified. Air-gapped operation must not be claimed in the UI or docs unless actually verified.
4. **Explicit Simulation Labeling:** All simulated machine telemetry, alerts, and events must be explicitly labeled as simulated.
5. **Strict Grounding:** Diagnostic reports must never fabricate sensor readings, citations, document evidence, or maintenance history. Measured facts must be clearly separated from hypotheses and recommendations.
6. **Project Presentation Rule:** Present this project exclusively as an independent personal engineering project.

## 4. Technical Stack

| Layer | Technology |
| :--- | :--- |
| **Backend API** | Python 3.11+, FastAPI, SQLAlchemy, Pydantic v2, httpx |
| **Database & Vector Store** | PostgreSQL 16, `pgvector` |
| **Document Parsing** | `pypdf`, `python-docx`, standard CSV/text/Markdown parsers |
| **Local AI Runtime** | Ollama (`qwen2.5:3b`, `nomic-embed-text`, modular multimodal provider interface) |
| **Frontend Console** | React, Vite, Tailwind CSS, Lucide React, Recharts |
| **Testing & Verification** | `pytest` (unit, API, integration, security), frontend tests (proposed: Vitest, React Testing Library) |
| **Infrastructure** | Docker Compose, database migrations, `.env` configuration, structured logging, health checks |

## 5. Industrial Assets & Telemetry Simulation Specification

### Simulated Assets
- `CNC-001`
- `CNC-002`
- `PRESS-001`
- `PUMP-001`
- `MOTOR-001`

### Monitored Sensor Parameters
- Temperature
- Vibration
- Pressure
- RPM
- Motor current

### Fault Scenarios
- `NORMAL`
- `OVERHEATING`
- `HIGH_VIBRATION`
- `LOW_PRESSURE`
- `MOTOR_OVERCURRENT`
- `COMBINED_OVERHEATING_VIBRATION`

Requirements: deterministic data generation, historical telemetry storage/querying, configurable simulation behavior, role-restricted fault injection (`ENGINEER` / `ADMIN` with machine access), consistent machine IDs, and explicit `is_simulated` labeling.

## 6. Agentic Diagnostic Workflow & Tool Registry

The LLM has **no** direct PostgreSQL access, **no** shell access, **no** arbitrary code execution, and **no** PLC/actuator access. All machine and knowledge access flows through a backend-enforced Tool Executor with an allowlisted read-only registry:

1. `get_machine_status`
2. `get_latest_sensor_data`
3. `get_sensor_history`
4. `get_active_alerts`
5. `get_machine_events`
6. `get_error_logs`
7. `get_maintenance_history`
8. `get_machine_health`
9. `search_knowledge_base`

### Execution Guardrails
- `MAX_ITERATIONS = 5` (hard cap, never exceeded)
- RBAC and machine-level isolation enforced server-side before tool execution
- Authorized `machine_id` locking (the model cannot pivot to unauthorized machines)
- Server-side input validation and execution timeouts
- Untrusted content sanitization and prompt-injection defense on retrieved docs/logs
- Safe execution trace exposed (tool name, sanitized arguments, status, duration, result summary) without exposing private chain-of-thought

### Structured Diagnostic Report Schema
Every diagnostic report must contain:
1. **Observed Telemetry**
2. **Exact Sensor Readings**
3. **Document Evidence and Citations**
4. **Root Cause Hypotheses**
5. **Recommended Physical Checks**
6. **Confidence:** `HIGH` | `MEDIUM` | `LOW`
7. **Data Limitations**

## 7. Local RAG Specification

- **Supported Formats:** `PDF`, `DOCX`, `TXT`, `MD`, `CSV`
- **Pipeline:** Upload validation -> SHA-256 duplicate detection -> Local text extraction with page number preservation -> Configurable chunking -> Local embedding generation (`nomic-embed-text`) -> `pgvector` storage -> Metadata filtering & permission-aware retrieval -> Citation generation
- **Required Metadata:** `machine_id`, `machine_type`, `department`, `version`, `access_level`, `filename`, `page_number`
- **Status Lifecycle:** `UPLOADED` -> `INDEXING` -> `INDEXED` / `FAILED`
- **Operations:** Upload, re-index, delete, status tracking, semantic search testing
- **Trust Model:** All uploaded documents are treated as untrusted data.

## 8. Security & Access Control Model

- **Authentication:** JWT-based authentication with secure password hashing, token expiration, and strict backend validation.
- **Roles:** `VIEWER`, `ENGINEER`, `ADMIN`
- **Enforcement:** Backend RBAC, machine-level isolation (per-user authorized machine scopes), multi-dimensional document-level authorization (`role` classification ceiling, `access_level`, `department`, and `machine_id` scope — ADR-008), immutable audit logging, file upload validation, secret management, and safe error handling.
- **Trust Boundary:** The LLM never decides user permissions; trusted backend services enforce all authorization before invoking tools or returning retrieved chunks.

## 9. Frontend Console Modules & Visual Standards

- **Palette:** Primary `#0B0F19`, Secondary `#111827`, Borders `#1E293B`; Semantic status colors: Emerald (Healthy), Amber (Warning), Crimson (Critical), Cyan (Informational)
- **Typography:** Clean enterprise sans-serif UI + `JetBrains Mono` / `Fira Code` for telemetry, timestamps, IDs, and readings
- **Strict UI Rules:** Zero emojis, Lucide React icons exclusively, no generic AI marketing copy, no decorative gradients, no unnecessary animations, no fake buttons or placeholder modules
- **Persistent Indicators:** `ON-PREMISE INFERENCE` and `READ-ONLY ADVISORY — NO ACTUATOR CONTROL`
- **15 Required Modules:**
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

## 10. 30-Day Execution Structure & Governance

- **Phase 1 (Days 1–7):** Foundation (repo/architecture, backend scaffold, DB/migrations, JWT auth, RBAC/audit, telemetry simulator, phase review)
- **Phase 2 (Days 8–14):** Agentic AI (Ollama provider, model router/embeddings, tool registry, planner/ReAct loop, RBAC tool isolation, prompt-injection defense, phase review)
- **Phase 3 (Days 15–21):** RAG & Application Integration (KB upload APIs, extraction/SHA-256 dedup, chunking/pgvector, permission-aware retrieval/citations, grounded synthesis, frontend core, full integration)
- **Phase 4 (Days 22–28):** Hardening (frontend polish, RBAC/isolation tests, adversarial/injection tests, RAG accuracy evaluation, offline verification, integration bugfixing, deployment docs)
- **Final Days (Days 29–30):** Regression & security review, release readiness & completion report

All progress, decisions, and handoffs are tracked across `PROJECT_STATE.md`, `WORK_LOG.md`, `NEXT_ACTIONS.md`, `docs/DECISIONS.md`, and daily reports in `docs/progress/`.
