# Dependency, Docker Compose, and Alembic Migration Strategy

- **Date:** 2026-12-15
- **Phase / Day:** Phase 1 — Day 1
- **Python Baseline:** `3.11.9` (verified in `docs/ENVIRONMENT_AUDIT.md`)

---

## 1. Docker Compose & PostgreSQL 16 + `pgvector` Strategy (`docker-compose.yml`)

- **Image Choice:** `pgvector/pgvector:pg16` — trusted official `pgvector` image explicitly pinned to PostgreSQL 16 (never unpinned `latest`).
- **Port Configuration:** Bound strictly to loopback (`127.0.0.1:${POSTGRES_PORT:-5432}:5432`) so the database is not exposed on external/LAN interfaces during local development.
- **Credentials:** Passed solely via environment variables (`POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`); `docker-compose.yml` uses `${POSTGRES_PASSWORD:?...}` so PostgreSQL refuses to boot without an explicitly configured `.env` password rather than silently using a hardcoded password.
- **Persistent Storage:** Named Docker volume `sovereign_workbench_postgres_data` mounted at `/var/lib/postgresql/data` to preserve database state across container restarts.
- **Dedicated Network:** Isolated bridge network `sovereign_workbench_net`.
- **Health Check:** `pg_isready -U ${POSTGRES_USER:-workbench_app} -d ${POSTGRES_DB:-sovereign_workbench}` (`interval: 10s`, `timeout: 5s`, `retries: 5`, `start_period: 10s`).
- **Restart Policy:** `unless-stopped`, suited for local development.
- **Extension Initialization:** Mounting `./infrastructure/postgres/01-enable-pgvector.sql` into `/docker-entrypoint-initdb.d/` runs `CREATE EXTENSION IF NOT EXISTS vector;` on fresh volume creation. Because init scripts do not re-run on pre-existing volumes, Alembic Day 3 migrations must also execute `CREATE EXTENSION IF NOT EXISTS vector;` idempotently.
- **Startup & Shutdown Commands:**
  - Validate: `docker compose config` (with `.env` present)
  - Start: `docker compose up -d postgres`
  - Stop (preserving volume): `docker compose down` *(never pass `-v` unless intentionally wiping local dev data)*
- **Day 1 Environment Limitation:** Docker Desktop daemon was not running during Day 1 audit (`npipe:////./pipe/dockerDesktopLinuxEngine` unavailable) and `C:\` had `4.94 GB` free. PostgreSQL was **not** started on Day 1; Compose syntax validation (`docker compose config`) is recorded in `DAY-01-REPORT.md`.

---

## 2. Backend Dependency Strategy (`backend/requirements.txt` & `backend/requirements-dev.txt`)

Runtime and development dependencies are separated cleanly into `backend/requirements.txt` and `backend/requirements-dev.txt`. Dependencies were **not** installed on Day 1 per Day 1 rules; compatibility will be verified upon virtual environment creation on Day 2.

### Package Evaluation & Selection Rationale

| Package | Role | Constraint | Selection Rationale |
| :--- | :--- | :--- | :--- |
| `fastapi` | Web API framework | `>=0.115.0,<1.0.0` | Approved stack; full Pydantic v2 integration |
| `uvicorn[standard]` | ASGI server | `>=0.30.0,<1.0.0` | Standard FastAPI production/dev server |
| `python-multipart` | Form & file uploads | `>=0.0.12,<1.0.0` | Required by FastAPI for OAuth2 form login (Day 4) and document upload (Day 15) |
| `pydantic` / `pydantic-settings` | Validation & `.env` config | `>=2.9.0,<3.0.0` / `>=2.5.0,<3.0.0` | Approved Pydantic v2 schema and settings stack |
| `sqlalchemy` | ORM & SQL Core | `>=2.0.30,<2.1.0` | Approved ORM; parameterized SQL preventing SQL injection |
| `psycopg[binary]` | PostgreSQL 16 driver | `>=3.2.0,<4.0.0` | Modern `psycopg` v3 (`postgresql+psycopg://`); `[binary]` avoids Windows C-compiler build issues |
| `pgvector` | Vector column & distance ops | `>=0.3.5,<1.0.0` | Official SQLAlchemy `Vector` integration |
| `alembic` | Database migrations | `>=1.13.3,<2.0.0` | Approved migration tool |
| `httpx` | HTTP client | `>=0.27.0,<1.0.0` | Approved async/sync client for local Ollama API and FastAPI test client |
| `PyJWT` | JWT sign/verify | `>=2.9.0,<3.0.0` | Chosen over `python-jose` (stale maintenance/CVE history); clean HS256 support on Python 3.11+ |
| `pwdlib[argon2]` | Password hashing | `>=0.2.1,<1.0.0` | Chosen over `passlib` (which breaks against `bcrypt>=4.1` and relies on deprecated `crypt`); provides Argon2id hashing |
| `pypdf` | PDF text extraction | `>=5.0.0,<6.0.0` | Approved local PDF reader preserving page numbers |
| `python-docx` | DOCX text extraction | `>=1.1.2,<2.0.0` | Approved local Word parser |
| `pytest` / `pytest-asyncio` | Test runner | `>=8.3.0,<9.0.0` / `>=0.24.0,<1.0.0` | Approved backend unit, API, integration, and security test framework |
| `ruff` | Linter / formatter | `>=0.7.0,<1.0.0` | Lightweight static verification tool |

### Lock File Strategy
- Once `backend/.venv` is created and dependencies are installed and verified on Day 2, an exact freeze (`pip freeze > backend/requirements.lock.txt`) or `pip-compile` lock can be generated from the verified environment. No lock file is committed on Day 1 because installation has not yet been executed.

---

## 3. Alembic Database Migration Strategy

- **Alembic Responsibility:** Manages all relational and `pgvector` schema evolution (`users`, `user_machine_scopes`, `assets`, `telemetry_readings`, `alerts`, `machine_events`, `error_logs`, `maintenance_records`, `audit_logs`, `documents`, `document_chunks`). Direct ad-hoc DDL outside migrations is avoided.
- **Migration Directory:** `backend/alembic/` with configuration in `backend/alembic.ini` (initialized on Day 2/3; **no schema or models created on Day 1**).
- **Environment-Based Database URL:** `backend/alembic/env.py` will read `DATABASE_URL` from the application's Pydantic Settings (`.env` / environment variables) rather than hardcoding credentials in `alembic.ini`.
- **SQLAlchemy Model Integration:** `target_metadata` in `env.py` will import the shared declarative `Base.metadata` and all ORM models so `alembic revision --autogenerate` accurately detects schema changes, with manual review of every generated revision.
- **Initial Migration & `pgvector` Strategy (Day 3):**
  - The initial migration will execute `op.execute("CREATE EXTENSION IF NOT EXISTS vector;")` idempotently before creating vector-dependent tables.
  - Note (`ADR-009`): Before finalizing the fixed `VECTOR(N)` dimension on `DocumentChunk` (Day 15), the exact embedding vector length produced by local `nomic-embed-text` will be experimentally verified.
- **Upgrade & Downgrade Practices:**
  - Every revision must implement both `upgrade()` and reversible `downgrade()` operations.
  - Forward migrations run via `alembic upgrade head`.
- **Migration Testing Strategy:**
  - Phase 1 Day 7 and Phase 4 Day 29 verification will test `alembic upgrade head` against a clean empty database, verify `alembic downgrade` / re-upgrade behavior on non-destructive dev revisions, and confirm idempotent asset seeding (`CNC-001`..`MOTOR-001`).
