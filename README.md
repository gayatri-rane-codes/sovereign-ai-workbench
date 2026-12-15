# Sovereign AI Workbench

**Official Project Name:** Sovereign On-Premise Agentic AI Workbench using Open-Weight Multimodal LLMs for Confidential Industrial Work  
**Classification:** Independent personal engineering project  
**Current Status:** Initialization completed — awaiting Phase 1 Day 1 implementation

---

## Overview

Sovereign AI Workbench is a locally executable, read-only industrial diagnostic and decision-support platform designed for confidential manufacturing and plant operations. It combines open-weight local language and embedding models, local Retrieval-Augmented Generation (RAG), deterministic industrial telemetry simulation, and strict backend-enforced security controls so operational logs, telemetry, and proprietary manuals remain on-premise.

> **Operational Boundary:** This system is strictly **read-only advisory**. It never issues PLC commands, modifies machine setpoints, or operates physical actuators. All simulated telemetry is explicitly labeled as simulated.

---

## Key Architectural Pillars

- **Sovereign Local AI Runtime:** Uses Ollama (`qwen2.5:3b` for diagnostic reasoning/synthesis, `nomic-embed-text` for embeddings) behind a task-aware model router and modular provider interfaces designed to accommodate future local multimodal/OCR/vision models.
- **Deterministic Industrial Telemetry Simulator:** Models five assets (`CNC-001`, `CNC-002`, `PRESS-001`, `PUMP-001`, `MOTOR-001`) across five sensor channels (`temperature`, `vibration`, `pressure`, `rpm`, `motor_current`) and six fault scenarios (`NORMAL`, `OVERHEATING`, `HIGH_VIBRATION`, `LOW_PRESSURE`, `MOTOR_OVERCURRENT`, `COMBINED_OVERHEATING_VIBRATION`).
- **Controlled Read-Only Agentic Workflow:** Implements an allowlisted 9-tool read-only registry enforced by a trusted Python `ToolExecutor` (`MAX_ITERATIONS = 5`), server-side machine locking, untrusted content sanitization, prompt-injection defenses, and safe execution traces without exposing private chain-of-thought.
- **Permission-Aware Local RAG:** Supports `PDF`, `DOCX`, `TXT`, `MD`, and `CSV` ingestion with SHA-256 deduplication, page number preservation, local chunk embedding, PostgreSQL 16 + `pgvector` storage, metadata/access filtering, and page-level citations.
- **Security-First Backend:** JWT authentication, password hashing, RBAC (`VIEWER`, `ENGINEER`, `ADMIN`), machine-level data isolation, document-level authorization, and immutable audit logging.
- **Industrial Operations Console:** React + Vite + Tailwind CSS + Lucide React + Recharts UI styled for high-clarity industrial monitoring (`#0B0F19` / `#111827` / `#1E293B`), monospace telemetry readouts, and persistent `ON-PREMISE INFERENCE` and `READ-ONLY ADVISORY — NO ACTUATOR CONTROL` indicators.

---

## Planned Technology Stack

| Component | Planned Stack |
| :--- | :--- |
| **Backend** | Python 3.11+, FastAPI, SQLAlchemy, Pydantic v2, PostgreSQL 16, `pgvector`, `pypdf`, `python-docx`, `httpx` |
| **Local AI** | Ollama (`qwen2.5:3b`, `nomic-embed-text`, modular multimodal provider interface) |
| **Frontend** | React, Vite, Tailwind CSS, Lucide React, Recharts |
| **Testing & Ops** | `pytest`, Docker Compose, Alembic migrations, structured logging |

---

## Project Documentation & Continuity Index

- [MASTER_PROJECT_CONTEXT.md](MASTER_PROJECT_CONTEXT.md) — Canonical project scope, requirements, and boundaries
- [PROJECT_STATE.md](PROJECT_STATE.md) — Live recovery and milestone status
- [WORK_LOG.md](WORK_LOG.md) — Chronological engineering log
- [NEXT_ACTIONS.md](NEXT_ACTIONS.md) — Ordered engineering task backlog
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Subsystem architecture, trust boundaries, and target layout
- [docs/DEVELOPMENT_ROADMAP.md](docs/DEVELOPMENT_ROADMAP.md) — Structured 30-day execution roadmap
- [docs/DEVELOPMENT_RULES.md](docs/DEVELOPMENT_RULES.md) — Engineering, RBAC, UI, Git, and resume rules
- [docs/DECISIONS.md](docs/DECISIONS.md) — Architecture Decision Records (ADRs)
- [docs/REPORTING_TEMPLATE.md](docs/REPORTING_TEMPLATE.md) — Standard daily progress report template
- `docs/progress/` — Initialization and daily verification reports (`DAY-01-REPORT.md` to `DAY-30-REPORT.md`)
