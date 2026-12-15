# Project Structure — Sovereign AI Workbench

- **Date:** 2026-12-15
- **Phase / Day:** Phase 1 — Day 1 (Finalized Architecture Layout)
- **Repository Root:** `E:\Sovereign-AI-Workbench\sovereign-ai-workbench`

> **Day 1 Discipline:** In accordance with Day 1 rules, no empty Python module directories, stub services, or premature frontend scaffolding are created on disk today. Only directories containing genuine Day 1 deliverables (`backend/`, `infrastructure/postgres/`, `docs/`, `docs/progress/`) exist right now; remaining subdirectories are created incrementally as their corresponding roadmap days are executed.

---

## 1. Final Planned Repository Tree

```text
sovereign-ai-workbench/
├── .env.example                             # Day 1: Environment template (no real secrets)
├── .gitignore                               # Day 0: Python ignores (update with Node/Vite ignores pre-Phase 3, ADR-012)
├── docker-compose.yml                       # Day 1: Local PostgreSQL 16 + pgvector service definition
├── README.md                                # Day 0: Project overview & documentation index
├── MASTER_PROJECT_CONTEXT.md                # Day 0: Canonical scope, requirements, and trust boundaries
├── PROJECT_STATE.md                         # Live session recovery state
├── WORK_LOG.md                              # Chronological engineering log
├── NEXT_ACTIONS.md                          # Ordered task backlog
│
├── backend/                                 # FastAPI backend application & test suite
│   ├── requirements.txt                     # Day 1: Production/runtime Python dependencies
│   ├── requirements-dev.txt                 # Day 1: Development, linting, and pytest dependencies
│   ├── alembic.ini                          # Day 2/3: Alembic configuration (planned)
│   ├── alembic/                             # Day 3+: Database migration environment & revisions (planned)
│   │   ├── env.py
│   │   └── versions/
│   ├── app/                                 # Day 2+: FastAPI application package (planned)
│   │   ├── main.py                          # Day 2: FastAPI entrypoint, routers, lifespan, health checks
│   │   ├── api/                             # Day 2+: Versioned HTTP routers (health, auth, users, telemetry, agent, kb, audit)
│   │   ├── core/                            # Day 2+: Settings (Pydantic v2), logging, JWT, password hashing, RBAC, machine isolation
│   │   ├── db/                              # Day 2+: SQLAlchemy engine, session dependency, Base metadata
│   │   ├── models/                          # Day 3+: ORM models (User, UserMachineScope, Asset, TelemetryReading, Alert, MachineEvent, ErrorLog, MaintenanceRecord, AuditLog, Document, DocumentChunk)
│   │   ├── schemas/                         # Day 2+: Pydantic v2 request/response contracts
│   │   ├── services/                        # Day 5+: Shared business/audit services (e.g., AuditLogService)
│   │   ├── ai/                              # Day 8+: Provider interfaces, OllamaProvider, Task-Aware ModelRouter
│   │   ├── agent/                           # Day 10+: 9-tool allowlisted registry, ToolExecutor, ReAct planner (MAX_ITERATIONS=5), sanitizer, synthesizer
│   │   ├── simulator/                       # Day 6+: Deterministic 5-asset, 5-sensor, 6-fault telemetry engine
│   │   └── knowledge_base/                  # Day 15+: Upload validation, SHA-256 dedup, extractors, chunker, pgvector retriever
│   └── tests/                               # Day 2+: pytest suite (unit/, api/, integration/, security/)
│
├── frontend/                                # Day 20+: React + Vite + Tailwind + Lucide + Recharts console (planned)
│   ├── package.json                         # Frontend dependencies + Vitest / React Testing Library (ADR-011)
│   └── src/                                 # Components, pages, API client, auth context, SCADA dark theme
│
├── infrastructure/                          # Local deployment & database initialization scripts
│   └── postgres/
│       └── 01-enable-pgvector.sql           # Day 1: Idempotent `CREATE EXTENSION IF NOT EXISTS vector;` for fresh DB init
│
└── docs/                                    # Architecture, governance, setup, and daily progress reports
    ├── ARCHITECTURE.md
    ├── DECISIONS.md
    ├── DEPENDENCY_AND_MIGRATION_STRATEGY.md # Day 1: Alembic + pip dependency strategy
    ├── DEVELOPMENT_ROADMAP.md
    ├── DEVELOPMENT_RULES.md
    ├── ENVIRONMENT_AUDIT.md                 # Day 1: Local machine & toolchain verification
    ├── PROJECT_STRUCTURE.md                 # Day 1: This document
    ├── REPORTING_TEMPLATE.md
    ├── SETUP_GUIDE.md                       # Day 1: Local development setup instructions
    └── progress/
        ├── INITIALIZATION-REPORT.md
        ├── PROJECT-CONTEXT-RECOVERY-REPORT.md
        ├── PROJECT-RECONCILIATION-REPORT.md
        └── DAY-01-REPORT.md ... DAY-30-REPORT.md
```

---

## 2. Directory Responsibilities & Separation of Concerns

### Separation of Backend, Frontend, and Infrastructure
- **`backend/` (API, Security, Data, AI, Agent, RAG):** Owns all authentication, RBAC, machine-level isolation, telemetry simulation, PostgreSQL persistence, Ollama HTTP communication, allowlisted tool execution, and document ingestion. Nothing in `frontend/` or `infrastructure/` bypasses backend validation.
- **`frontend/` (Industrial SCADA Console):** Pure presentation and user workflow client built in Phase 3 (Days 20–21). Communicates strictly with FastAPI over HTTP/JSON using JWT bearer tokens; contains zero direct database or Ollama access.
- **`infrastructure/` & Root Compose (`docker-compose.yml`):** Owns container orchestration and database bootstrap configuration (`pgvector` initialization) decoupled from application source code.
- **`docs/` & `docs/progress/`:** Owns architectural baselines, ADRs, environment audits, setup guides, and auditable daily reports.

### Major Backend Module Responsibilities (Planned Days 2–19)
| Module | Planned Day(s) | Primary Responsibility |
| :--- | :--- | :--- |
| `backend/app/core/` | Days 2, 4, 5 | Pydantic Settings (`.env`), structured JSON/text logging, password hashing (`bcrypt`/`argon2`), JWT sign/verify, RBAC dependencies, machine-scope enforcement |
| `backend/app/db/` | Days 2, 3 | SQLAlchemy engine (`postgresql+psycopg`), session lifecycle, declarative base |
| `backend/app/models/` | Days 3, 15 | Relational + `pgvector` ORM entities (`User` including `department`, `UserMachineScope`, `Asset`, telemetry/alerts/events/logs/maintenance, `AuditLog`, `Document`, `DocumentChunk`) |
| `backend/app/schemas/` | Days 2–19 | Strict Pydantic v2 input/output validation schemas |
| `backend/app/api/` | Days 2–19 | FastAPI route handlers enforcing auth/RBAC before delegating to domain modules |
| `backend/app/services/` | Days 5+ | Cross-cutting services such as append-only `AuditLog` writer/query service |
| `backend/app/simulator/` | Day 6 | Deterministic telemetry generator (`CNC-001`..`MOTOR-001`), 6 fault profiles, explicit `is_simulated: true` tagging |
| `backend/app/ai/` | Days 8–9 | Abstract `TextGenerationProvider`, `EmbeddingProvider`, future multimodal interfaces, `OllamaProvider`, `ModelRouter` |
| `backend/app/agent/` | Days 10–13, 19 | 9 allowlisted read-only tools, `ToolExecutor` (machine lock + RBAC), ReAct loop (`MAX_ITERATIONS = 5`), prompt-injection sanitizer, 7-section report synthesizer |
| `backend/app/knowledge_base/` | Days 15–18 | Upload validation, SHA-256 dedup, `pypdf`/`python-docx`/text extractors with page numbers, chunking, `nomic-embed-text` indexing, permission-aware SQL+`pgvector` retrieval |

### Planned Locations of Migrations and Tests
- **Migrations:** `backend/alembic/` and `backend/alembic.ini` (configured in Day 2/3, with initial schema + `pgvector` extension migration on Day 3).
- **Backend Tests:** `backend/tests/` organized into unit, API, integration, and security suites (`pytest` + `pytest-asyncio` + `httpx` TestClient), starting Day 2.
- **Frontend Tests:** Co-located or under `frontend/src/` using Vitest and React Testing Library (`ADR-011`), starting Phase 3/4 (Days 20–22).

---

## 3. Day 1 Disk Footprint vs. Future Days

- **Created on Day 1:**
  - `.env.example`
  - `docker-compose.yml`
  - `infrastructure/postgres/01-enable-pgvector.sql`
  - `backend/requirements.txt`
  - `backend/requirements-dev.txt`
  - `docs/ENVIRONMENT_AUDIT.md`
  - `docs/PROJECT_STRUCTURE.md`
  - `docs/SETUP_GUIDE.md`
  - `docs/DEPENDENCY_AND_MIGRATION_STRATEGY.md`
  - `docs/progress/DAY-01-REPORT.md`
- **Deferred to Day 2+:** All `backend/app/`, `backend/alembic/`, `backend/tests/`, and `frontend/` source code files.
