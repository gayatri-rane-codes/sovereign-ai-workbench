# 30-Day Development Roadmap — Sovereign AI Workbench

Execution adheres strictly to correctness, security, and verification over speed. No day is marked complete without running actual verification checks and producing its daily report under `docs/progress/DAY-XX-REPORT.md`.

---

## Phase 1 — Foundation (Days 1–7)

### Day 1: Repository Setup, Architecture Finalization & Environment Planning
- Verify Python 3.11+, Node.js, Docker/PostgreSQL 16 + `pgvector`, and Ollama availability.
- Finalize repository directory structure, `.env.example`, and `docker-compose.yml` for PostgreSQL 16 + `pgvector`.
- Confirm Alembic migration strategy and backend dependency lock/requirements.

### Day 2: Backend Scaffolding, Configuration Management & Database Connection
- Initialize FastAPI application (`backend/app/main.py`) with structured logging and Pydantic Settings configuration.
- Implement PostgreSQL 16 SQLAlchemy async/sync engine, session management, and `/health` / `/health/db` endpoints.
- Configure `pytest` harness and verify database connectivity.

### Day 3: Database Schema, Migrations, Asset Models & Telemetry Models
- Enable `pgvector` extension in initial Alembic migration.
- Implement core ORM models: `User` (including `department` attribute per ADR-008), `UserMachineScope`, `Asset`, `TelemetryReading`, `Alert`, `MachineEvent`, `ErrorLog`, `MaintenanceRecord`, `AuditLog`.
- Seed the five standard assets (`CNC-001`, `CNC-002`, `PRESS-001`, `PUMP-001`, `MOTOR-001`) with consistent identifiers and baseline metadata.

### Day 4: JWT Authentication, Password Security & User Management
- Implement password hashing (`bcrypt`/`argon2`), JWT issuance/validation, expiration handling, and `/auth/login`, `/auth/me` endpoints.
- Implement admin-only user creation/management endpoints and machine-scope assignment.
- Write unit and API tests covering valid login, invalid credentials, expired/tampered tokens, and inactive accounts.

### Day 5: RBAC, Permission Matrix, Machine Isolation & Audit Logging Foundation
- Implement backend RBAC dependencies (`VIEWER`, `ENGINEER`, `ADMIN`) and machine-level isolation checks.
- Implement append-only `AuditLog` writer capturing auth events, access denials, and administrative actions, plus read-only audit query endpoint (`ADMIN`).
- Write security tests verifying cross-machine isolation and role enforcement.

### Day 6: Telemetry Simulator, Fault Injection & Telemetry APIs
- Implement deterministic telemetry generator for all 5 assets and 5 parameters (`temperature`, `vibration`, `pressure`, `rpm`, `motor_current`).
- Implement all 6 fault scenarios (`NORMAL`, `OVERHEATING`, `HIGH_VIBRATION`, `LOW_PRESSURE`, `MOTOR_OVERCURRENT`, `COMBINED_OVERHEATING_VIBRATION`).
- Implement telemetry APIs (latest readings, history, alerts, events, error logs, maintenance records) and role-restricted fault injection API.
- Ensure every payload explicitly tags simulated origin.

### Day 7: Phase 1 Integration, Automated Tests & Phase Review
- Run full Phase 1 backend unit, API, and security test suite.
- Verify database migrations from clean state, Docker Compose startup, and seed reproducibility.
- Conduct Phase 1 review and document any gaps before Phase 2.

---

## Phase 2 — Agentic AI (Days 8–14)

### Day 8: Ollama Integration & Model Provider Architecture
- Define abstract provider interfaces (`TextGenerationProvider`, `EmbeddingProvider`, and future `MultimodalVisionProvider` / `OCRProvider`).
- Implement `OllamaProvider` via `httpx` with configurable local base URL, timeouts, and structured error handling.
- Verify local connectivity with `qwen2.5:3b` and experimentally evaluate its native tool-calling vs. structured JSON output reliability (ADR-010).

### Day 9: Model Router, Embeddings & Health Management
- Implement task-aware `ModelRouter` supporting `diagnostic_reasoning`, `report_synthesis`, and `embedding` (`nomic-embed-text`).
- Expose `/system/health` and `/system/sovereignty` endpoints reporting actual local service status, loaded models, and configuration boundaries.
- Write provider and router tests (both mocked unit tests and local integration checks).

### Day 10: Read-Only Tool Registry & Execution Framework
- Implement the 9 allowlisted read-only diagnostic tools:
  1. `get_machine_status`
  2. `get_latest_sensor_data`
  3. `get_sensor_history`
  4. `get_active_alerts`
  5. `get_machine_events`
  6. `get_error_logs`
  7. `get_maintenance_history`
  8. `get_machine_health`
  9. `search_knowledge_base` (stubbed cleanly until Phase 3 RAG indexing is wired)
- Enforce Pydantic v2 parameter schemas, execution timeouts, and structured tool outputs.

### Day 11: Agent Planner & ReAct Orchestration
- Implement bounded ReAct diagnostic planner enforcing `MAX_ITERATIONS = 5`.
- Generate safe execution traces (tool name, sanitized args, status, duration, summary) without exposing private chain-of-thought.
- Implement diagnostic session persistence/API endpoint.

### Day 12: RBAC-Aware Tool Execution & Machine Isolation
- Bind authenticated user context and target `machine_id` inside the `ToolExecutor` outside LLM control.
- Reject/block unauthorized machine IDs, enforce role permissions, and write audit records for every tool execution and denial.
- Write security tests proving the LLM cannot override `machine_id` or access unauthorized assets.

### Day 13: Prompt-Injection Defenses & Execution Boundaries
- Implement untrusted content wrappers, instruction-override pattern sanitization, output schema enforcement, and strict allowlist rejection.
- Add tests with malicious payloads embedded in error logs, maintenance notes, and user prompts.

### Day 14: Agent Integration, Automated Security Testing & Phase Review
- Execute end-to-end Phase 2 diagnostic tests against live local Ollama (`qwen2.5:3b`) and telemetry database.
- Review iteration bounds, trace safety, and RBAC enforcement.

---

## Phase 3 — RAG & Application Integration (Days 15–21)

### Day 15: Knowledge Base Architecture & Upload APIs
- Implement `Document` and `DocumentChunk` (`pgvector`) ORM models and Alembic migrations (after experimentally verifying `nomic-embed-text` output vector dimensions against local Ollama per ADR-009).
- Build upload API supporting `PDF`, `DOCX`, `TXT`, `MD`, `CSV` with file extension, MIME/signature, size, and metadata validation (`machine_id`, `machine_type`, `department`, `version`, `access_level`).
- Enforce role restrictions on upload, re-index, and delete.

### Day 16: Document Extraction & SHA-256 Deduplication
- Implement SHA-256 hashing and duplicate detection at upload.
- Implement local text extractors (`pypdf` preserving page numbers, `python-docx`, UTF-8 CSV/TXT/MD).
- Track document lifecycle states: `UPLOADED -> INDEXING -> INDEXED / FAILED`.

### Day 17: Chunking, Embeddings & pgvector Storage
- Implement configurable sliding-window/paragraph chunker preserving `page_number` and document metadata.
- Generate local embeddings via `nomic-embed-text` and store vectors in PostgreSQL `pgvector`.
- Support re-indexing and clean deletion of documents and associated chunks.

### Day 18: Permission-Aware Retrieval & Citations
- Implement vector similarity + metadata filtering enforcing `access_level`, department, and authorized `machine_id` scope in SQL before returning results.
- Wire `search_knowledge_base` tool in the Agent Tool Registry to live RAG retrieval.
- Implement semantic search testing endpoint and deterministic citation payloads (`filename`, `page_number`, `version`, `machine_id`).

### Day 19: Grounded Diagnostic Synthesis
- Implement final diagnostic synthesizer producing all 7 required sections: Observed Telemetry, Exact Sensor Readings, Document Evidence and Citations, Root Cause Hypotheses, Recommended Physical Checks, Confidence (`HIGH`/`MEDIUM`/`LOW`), and Data Limitations.
- Enforce strict separation between measured facts, retrieved evidence, and hypotheses.

### Day 20: Frontend Authentication, Dashboard & Asset Diagnostics
- Update `.gitignore` with Node.js/Vite/frontend exclusions prior to scaffolding (ADR-012).
- Scaffold React + Vite + Tailwind CSS + Lucide React + Recharts frontend with industrial console theme (`#0B0F19`, `#111827`, `#1E293B`, `JetBrains Mono`) and Vitest + React Testing Library test setup (ADR-011).
- Implement persistent `ON-PREMISE INFERENCE` and `READ-ONLY ADVISORY — NO ACTUATOR CONTROL` indicators.
- Build Modules 1–6: Authentication, Asset Overview Dashboard, Asset Diagnostic Details, Live Telemetry, Historical Charts, Alerts and Events.

### Day 21: Agent Workbench, Knowledge Manager & Full Integration
- Build Modules 7–15: Fault Injection Console, Agentic Diagnostic Workbench, Agent Execution Trace, Structured Diagnostic Reports, Knowledge Base Manager, Document Upload and Indexing, Semantic Search Testing, Audit Trail, System Health and Sovereignty Status.
- Verify frontend-to-backend integration across all roles.

---

## Phase 4 — Hardening (Days 22–28)

### Day 22: Frontend Refinement & Responsive Design
- Audit all 15 frontend modules for strict UI compliance (zero emojis, Lucide icons only, no fake buttons, responsive layout, clean monospace telemetry formatting, clear simulated-data badges).
- Add frontend unit/component tests using Vitest and React Testing Library (ADR-011).

### Day 23: RBAC & Machine Isolation Testing
- Comprehensive security test suite across API endpoints, telemetry, fault injection, diagnostic agent tools, RAG retrieval, and audit logs for `VIEWER`, `ENGINEER`, and `ADMIN`.

### Day 24: Prompt-Injection & Adversarial Document Testing
- Upload adversarial documents (PDF/TXT/MD/CSV containing embedded instruction overrides, fake tool calls, SQL payloads, and cross-machine exfiltration attempts) and verify containment.

### Day 25: RAG Accuracy & Diagnostic Grounding Evaluation
- Create evaluation suite verifying citation accuracy, page-number preservation, handling of missing knowledge (reporting `Data Limitations` rather than fabricating), and confidence calibration across all 6 fault scenarios.

### Day 26: Offline Execution & Network Dependency Verification
- Verify zero external network calls during inference, embedding, RAG ingestion, and frontend rendering (local fonts/assets check).
- Document verified vs unverified air-gap conditions truthfully.

### Day 27: Integration Testing & Bug Fixing
- Run full end-to-end integration scenarios (upload manual -> inject fault -> run agent diagnosis -> inspect trace, report, and audit trail) and resolve any discovered defects.

### Day 28: Documentation & Deployment Preparation
- Finalize `README.md`, operator setup guide, environment templates, Docker Compose verification, and API documentation.

---

## Final Days (Days 29–30)

### Day 29: Regression Testing, Installation Verification & Final Security Review
- Execute complete backend + frontend test suites from a fresh setup.
- Perform final security checklist audit (secrets scan, permission matrix verification, read-only boundary check).

### Day 30: Release Preparation, Demonstration Readiness & Completion Report
- Verify clean Git repository state, push verified release commit to `main`, and author `DAY-30-REPORT.md` and final completion summary.
