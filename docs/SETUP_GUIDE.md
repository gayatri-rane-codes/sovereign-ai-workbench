# Local Development Setup Guide — Sovereign AI Workbench

- **Date:** 2026-12-15
- **Current Stage:** Phase 1 — Day 1 (Infrastructure & Configuration Planning)
- **Repository Root:** `E:\Sovereign-AI-Workbench\sovereign-ai-workbench`

> **Important Status Notice:** The Sovereign AI Workbench application (FastAPI backend, Alembic migrations, telemetry simulator, agentic orchestrator, RAG pipeline, and React frontend) is **not yet implemented or operational** as of Day 1. This guide covers environment preparation and planned local infrastructure only.

---

## 1. Required Software

| Component | Minimum Requirement | Host Status (Day 1 Audit) | Notes |
| :--- | :--- | :--- | :--- |
| **Python** | `3.11+` | `3.11.9` (`PASS`) | Used with an isolated virtual environment (`backend/.venv`) starting Day 2 |
| **Docker & Docker Compose** | Docker Engine + Compose v2+ | CLI `29.7.2`, Compose `v5.5.1`; Daemon currently stopped (`FAIL`) | Required to run PostgreSQL 16 + `pgvector` container |
| **PostgreSQL 16 + `pgvector`** | PostgreSQL `16` + `vector` extension | Containerized via `docker-compose.yml` | No native Windows PostgreSQL install needed |
| **Ollama** | Local runtime + `qwen2.5:3b`, `nomic-embed-text` | `0.40.22` running on `127.0.0.1:11434`; both models present (`PASS`) | Strictly local inference; no external AI API keys used |
| **Node.js & npm** | Node `20+` / `22+` LTS | Node `v24.19.0`, npm `11.17.0` (`PASS`) | Needed starting Phase 3 (Day 20) for React + Vite frontend |
| **Git** | Git for Windows | `2.56.1.windows.1` (`PASS`) | Repository-specific `safe.directory` configured (`ADR-007`) |

---

## 2. Planned Local Development Ports

| Service | Host / Bind | Port | Purpose |
| :--- | :--- | :--- | :--- |
| **FastAPI Backend** | `127.0.0.1` | `8000` | REST API, JWT auth, simulator, agent, RAG endpoints (implemented Days 2–19) |
| **Vite Frontend Console** | `127.0.0.1` | `5173` | React SCADA operations console (implemented Days 20–21) |
| **PostgreSQL 16 + `pgvector`** | `127.0.0.1` | `5432` | Relational + vector store (`docker-compose.yml`, configurable via `POSTGRES_PORT`) |
| **Ollama Local API** | `127.0.0.1` | `11434` | Local LLM (`qwen2.5:3b`) and embeddings (`nomic-embed-text`) |

---

## 3. Environment Configuration (`.env`)

1. Ensure you are inside the repository root:
   ```powershell
   cd E:\Sovereign-AI-Workbench\sovereign-ai-workbench
   ```
2. Copy the template file (never commit `.env` to Git; `.env` is excluded by `.gitignore`):
   ```powershell
   Copy-Item .env.example .env
   ```
3. Generate a cryptographically random `JWT_SECRET_KEY`:
   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
4. Replace `JWT_SECRET_KEY`, `POSTGRES_PASSWORD`, and the matching password inside `DATABASE_URL` in `.env` with local development values. Never reuse production secrets or commit credentials.

---

## 4. Database Preparation (`docker-compose.yml`)

1. Verify `C:\` has sufficient free disk space for Docker Desktop WSL2 images/volumes (Day 1 audit measured `4.94 GB` free on `C:\` and `121.49 GB` free on `E:\`).
2. Start Docker Desktop and wait until `docker info` succeeds.
3. Validate the Compose configuration:
   ```powershell
   docker compose config
   ```
4. When ready to start PostgreSQL (Day 2/3):
   ```powershell
   docker compose up -d postgres
   docker compose ps
   ```
5. Verify the `pgvector` extension is enabled inside `sovereign_workbench`:
   ```powershell
   docker compose exec postgres psql -U workbench_app -d sovereign_workbench -c "SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';"
   ```
   If not yet enabled, run:
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   ```
   *(Note: `infrastructure/postgres/01-enable-pgvector.sql` runs automatically only on first initialization of a fresh database volume; Alembic Day 3 migrations will also run `CREATE EXTENSION IF NOT EXISTS vector;` idempotently.)*

---

## 5. Local Ollama Verification

Verify the local Ollama service and models without making any external API calls:

```powershell
ollama --version
ollama list
Invoke-RestMethod -Uri http://127.0.0.1:11434/api/tags
```

Expected models:
- `qwen2.5:3b`
- `nomic-embed-text:latest`

---

## 6. Planned Backend Virtual Environment (Day 2+)

Dependency installation and backend scaffolding begin on **Day 2** (not executed on Day 1):

```powershell
python -m venv backend\.venv
.\backend\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt -r backend\requirements-dev.txt
```

---

## 7. Components Not Yet Implemented (As of Day 1)

- FastAPI application (`backend/app/main.py`) and `/health` endpoints — planned Day 2
- Alembic initialization, ORM models, and asset seeds — planned Day 3
- JWT authentication, RBAC, machine isolation, and immutable `AuditLog` — planned Days 4–5
- Telemetry simulator and fault injection APIs — planned Day 6
- Ollama provider, `ModelRouter`, 9-tool agent registry, ReAct planner, and prompt-injection defenses — planned Days 8–14
- Knowledge base ingestion, `pgvector` RAG retrieval, and 7-section diagnostic synthesis — planned Days 15–19
- React + Vite + Tailwind industrial operations console — planned Days 20–22
