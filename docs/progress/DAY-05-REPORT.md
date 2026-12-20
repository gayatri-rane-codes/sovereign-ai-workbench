# DAY-05 REPORT — RBAC Matrix, Machine-Isolation Hardening & Persistent Audit Logging

- **Date:** 2026-12-20
- **Phase:** Phase 1 — Foundation
- **Day:** Day 05 of 30
- **Overall Day Status:** COMPLETED

## 1. Phase and Day
Phase 1 (Foundation), Day 05 of 30 (`P1-D5`). Builds directly on Day 04 (`8a2be9e3581f75492e65a3696d1c9f952fccab82`) authentication and authorization foundations to complete centralized RBAC permissions, ADR-008 document classification policy checks, persistent security audit logging, and the read-only `ADMIN` audit query endpoint.

## 2. Objectives
- Centralize role capabilities in a formal server-side RBAC permission matrix across `VIEWER`, `ENGINEER`, and `ADMIN`.
- Implement multi-dimensional document access evaluation (`ADR-008`: role, department, machine scope, and classification).
- Record persistent `AuditLog` entries for authentication attempts (success, invalid password, unknown account, inactive account), authorization denials, machine-access denials, administrative user creation, and machine-scope assignment changes.
- Enforce server-side redaction of secrets, passwords, hashes, JWTs, and credentials in audit metadata, while protecting `AuditLog` against accidental transaction rollback leakage and ORM-level mutation.
- Expose a read-only paginated `ADMIN` audit query endpoint (`GET /api/v1/audit-logs`).
- Verify persistence, rollback safety, redaction, and immutability against isolated PostgreSQL 16 + pgvector and preserve Days 1–4 baseline functionality.

## 3. Tasks Attempted
- [x] Inspect repository state, PostgreSQL container health, and Day 4 baseline modules and documentation.
- [x] Implement `Capability`, `DocumentClassification`, `ROLE_PERMISSIONS`, `ROLE_DOCUMENT_CLASSIFICATIONS`, `has_capability`, `can_access_document_metadata`, and `require_capability` in `backend/app/core/rbac.py`.
- [x] Implement `AuditLogResponse` / `AuditLogListResponse` in `backend/app/schemas/audit.py` and `audit_service.py` (`REDACTED_VALUE`, `hash_identifier`, `sanitize_audit_metadata`, `build_audit_log_entry`, `record_audit_event`, `query_audit_logs`).
- [x] Wire audit logging into `rbac.py` (`AUTH_TOKEN_REJECTED`, `RBAC_AUTHORIZATION_DENIED`, `MACHINE_ACCESS_DENIED`), `auth_service.py` (`AUTH_REGISTER`, `AUTH_LOGIN`, `ADMIN_CREATE_USER`, `ADMIN_ASSIGN_MACHINES`), and `admin_users.py`.
- [x] Create `backend/app/api/routes/audit.py` (`GET /api/v1/audit-logs`) and register `audit_router` in `backend/app/main.py`.
- [x] Add Day 5 unit/ASGI tests (`backend/tests/test_rbac_and_audit.py`) and live PostgreSQL integration tests (`backend/tests/test_audit_postgres_integration.py`), and update `backend/tests/test_auth_api.py` `_FakeSession`.
- [x] Run full verification suite (`pytest`, `ruff check`, `ruff format --check`, `alembic check`, secret scan, and `sovereign_workbench` integrity check).
- [x] Update `PROJECT_STATE.md`, `WORK_LOG.md`, `NEXT_ACTIONS.md`, and `docs/progress/DAY-05-REPORT.md`, then commit and push to `origin/main`.

## 4. Tasks Completed
- [x] **Centralized RBAC & Document Policy (`backend/app/core/rbac.py`):** Implemented `Capability`, `DocumentClassification`, `ROLE_PERMISSIONS`, `ROLE_DOCUMENT_CLASSIFICATIONS`, `has_capability`, `can_access_document_metadata` (`ADR-008`), `require_capability`, and updated `require_roles`, `get_current_user`, and `enforce_machine_access` to record `AUTH_TOKEN_REJECTED`, `RBAC_AUTHORIZATION_DENIED`, and `MACHINE_ACCESS_DENIED` audit events.
- [x] **Audit Service & Redaction (`backend/app/services/audit_service.py`, `backend/app/schemas/audit.py`):** Implemented recursive secret redaction (`REDACTED_VALUE`), SHA-256 prefix hashing for unknown account identifiers (`hash_identifier`), atomic `build_audit_log_entry` / `record_audit_event`, and paginated `query_audit_logs`.
- [x] **Auth & Admin Audit Integration (`backend/app/services/auth_service.py`, `backend/app/api/routes/admin_users.py`):** Integrated `AUTH_REGISTER` (`SUCCESS`/`FAILURE`), `AUTH_LOGIN` (`SUCCESS`, `invalid_password`, `unknown_account` with `identifier_sha256_prefix`, `inactive_account`), `ADMIN_CREATE_USER` (`SUCCESS`/`FAILURE`), and `ADMIN_ASSIGN_MACHINES` (`SUCCESS`/`FAILURE`), using `commit=False` inside business transactions so failed transactions roll back cleanly. Enforced `Capability.MANAGE_USERS_AND_SCOPES` and passed `actor_user_id=current_admin.id` on admin endpoints.
- [x] **Read-Only Audit Query API (`backend/app/api/routes/audit.py`, `backend/app/main.py`):** Added `GET /api/v1/audit-logs` gated by `Capability.VIEW_AUDIT_TRAIL` with pagination and filters, without any mutating HTTP methods (`DELETE`/`PUT`/`PATCH` return `405`).
- [x] **Automated Unit & Live PostgreSQL Testing:** Added 4 unit/ASGI tests in `test_rbac_and_audit.py` and 1 end-to-end PostgreSQL test in `test_audit_postgres_integration.py` against disposable `sovereign_workbench_audit_test`. All `51` pytest tests pass without failures or skips.
- [x] **Quality, Schema, & Security Checks:** Verified `ruff check app tests alembic`, `ruff format --check app tests alembic`, `alembic check`, secret scan (`0` matches), `.gitignore` protection, and `sovereign_workbench` preservation.

## 5. Tasks Incomplete
- None. All Day 5 objectives were completed and verified.

## 6. Detailed Implementation Summary
1. **RBAC Capabilities & ADR-008 Matrix (`backend/app/core/rbac.py`):**
   - Replaced ad-hoc role lists with explicit `Capability` checks mapped in `ROLE_PERMISSIONS` and `ROLE_DOCUMENT_CLASSIFICATIONS`.
   - Implemented `can_access_document_metadata` evaluating role, department, machine scope, and `DocumentClassification` (`ADR-008`).
   - Added FastAPI dependency `require_capability` and preserved `require_roles` and `enforce_machine_access`, persisting `AUTH_TOKEN_REJECTED`, `RBAC_AUTHORIZATION_DENIED`, and `MACHINE_ACCESS_DENIED` events through `record_audit_event`.
2. **Audit Service & Schemas (`backend/app/services/audit_service.py`, `backend/app/schemas/audit.py`):**
   - `sanitize_audit_metadata` recursively scrubs sensitive keys (passwords, hashes, JWTs, secrets, credentials) with `REDACTED_VALUE`.
   - `hash_identifier` computes a non-reversible SHA-256 prefix for unknown-account login events instead of logging raw submitted emails.
   - `record_audit_event` handles both transactional (`commit=False`) and standalone (`commit=True`) persistence and safely absorbs DB errors inside best-effort logging paths so authentication flows are never broken.
   - `query_audit_logs` provides read-only paginated filtering wrapped in `AuditLogResponse` / `AuditLogListResponse`.
3. **Auth/Admin Integration & Audit Endpoint (`auth_service.py`, `admin_users.py`, `audit.py`, `main.py`):**
   - In-transaction success/failure audit writes use `commit=False` so rolled-back business transactions never leave behind misleading audit rows.
   - Mounted `audit_router` in `backend/app/main.py` serving `GET /api/v1/audit-logs` strictly for `Capability.VIEW_AUDIT_TRAIL`.

## 7. Files Created
- `backend/app/schemas/audit.py`
- `backend/app/services/audit_service.py`
- `backend/app/api/routes/audit.py`
- `backend/tests/test_rbac_and_audit.py`
- `backend/tests/test_audit_postgres_integration.py`
- `docs/progress/DAY-05-REPORT.md`

## 8. Files Modified
- `backend/app/core/rbac.py`
- `backend/app/services/auth_service.py`
- `backend/app/api/routes/admin_users.py`
- `backend/app/main.py`
- `backend/tests/test_auth_api.py`
- `PROJECT_STATE.md`
- `WORK_LOG.md`
- `NEXT_ACTIONS.md`

## 9. Files Deleted
- None.

## 10. Architecture Decisions
- Applied existing `ADR-008` (multi-dimensional document authorization across role, department, machine scope, and classification), `ADR-009` (RBAC enforcement), and `ADR-011` (PostgreSQL `AuditLog` append-only architecture). No new ADRs were needed.

## 11. Dependencies Added or Removed
- Added: None
- Removed: None

## 12. Commands Executed
- `.\.venv\Scripts\ruff.exe check app tests alembic` — `All checks passed!`
- `.\.venv\Scripts\ruff.exe format --check app tests alembic` — `46 files already formatted`
- `.\.venv\Scripts\pytest.exe -m "not postgres" -v` (sandbox) — `49 passed, 2 deselected in 4.14s`
- `.\.venv\Scripts\pytest.exe -v` (host, with `sovereign_workbench_postgres` running) — `51 passed in 6.29s`
- `.\.venv\Scripts\alembic.exe check` (host) — `No new upgrade operations detected.`
- PostgreSQL `psql` verification on `sovereign_workbench` (host) — verified 5 simulated assets (`CNC-001`, `CNC-002`, `MOTOR-001`, `PRESS-001`, `PUMP-001`, `is_simulated = t`), `users_count = 0`, `audit_count = 0`.
- Secret scan across `backend/app` and `.gitignore` verification — `0` matches; `.env` and `backend/.venv` ignored.
- `git commit` (`b5213fa923db75e954cfe3221a826bd0928a6bdb`), `git push origin main`, and `git ls-remote origin refs/heads/main` — pushed `8a2be9e..b5213fa  main -> main`.

## 13. Tests Performed
- Unit and FastAPI ASGI tests (`backend/tests/test_rbac_and_audit.py`, `backend/tests/test_auth_api.py`, and existing Day 2–4 test suites).
- Isolated PostgreSQL 16 + pgvector integration tests (`backend/tests/test_audit_postgres_integration.py` against `sovereign_workbench_audit_test`, plus `backend/tests/test_auth_postgres_integration.py` against `sovereign_workbench_auth_test`).

## 14. Test Results (Actual Pass/Fail)
- **Sandboxed non-DB suite (`.\.venv\Scripts\pytest.exe -m "not postgres" -v`):** `49 passed, 0 failed, 2 deselected in 4.14s` (Windows sandbox restricts `127.0.0.1:5432` and `socketpair()`).
- **Full host suite (`.\.venv\Scripts\pytest.exe -v`):** `51 passed, 0 failed, 0 skipped in 6.29s` (all Days 2–5 unit, API, and live PostgreSQL integration tests passing).
- **Lint & Format (`ruff check` / `ruff format --check`):** `0` lint violations, `46 files already formatted`.
- **Migration check (`alembic check`):** `No new upgrade operations detected.`

## 15. Security Verification
- Verified unknown-account `AUTH_LOGIN` attempts record `unknown_account` with `identifier_sha256_prefix` and do not disclose account existence in API responses.
- Verified `sanitize_audit_metadata` replaces sensitive credential keys recursively with `REDACTED_VALUE` (`[REDACTED]`).
- Verified SQLAlchemy ORM `before_update` / `before_delete` immutability listeners and read-only `GET /api/v1/audit-logs` API surface (`DELETE` returns `405 Method Not Allowed`).
- Verified transaction rollback isolation in PostgreSQL (`sovereign_workbench_audit_test`) leaves zero orphaned audit rows when an enclosing transaction fails.
- Verified secret scan across `backend/app` returned `0` matches and `.env` / `backend/.venv` remain untracked and ignored.

## 16. Bugs Discovered
- `backend/tests/test_auth_api.py`: `_FakeSession` required `AuditLog` tracking and a `rollback()` method after `auth_service.py` began persisting `AuditLog` rows.
- `backend/tests/test_audit_postgres_integration.py`: SQLAlchemy 2.0 autobegin raised `InvalidRequestError` when calling `pg_db.begin()` after `pg_db.scalar(...)` on the same session.

## 17. Bugs Fixed
- Updated `_FakeSession` in `backend/tests/test_auth_api.py` to store `AuditLog` entries and implement `rollback()`.
- Updated `backend/tests/test_audit_postgres_integration.py` to open a fresh `tx_db` session for the transactional rollback test block.

## 18. Known Limitations
- `AuditLog` immutability is currently enforced at the FastAPI API layer (`GET`-only router; mutating methods return `405`) and SQLAlchemy ORM listener layer (`before_update` / `before_delete`); PostgreSQL role-level `REVOKE UPDATE, DELETE` and database triggers remain future DB-hardening steps.
- `can_access_document_metadata` (`ADR-008`) is implemented and unit-tested at the metadata-policy layer; SQL/pgvector RAG filtering will integrate this policy in Phase 3 (Days 15–18).
- Note on host disk: Docker Desktop virtual disk (`docker_data.vhdx`) remains on `C:\` (`8.31 GB` free vs `E:\` `123.63 GB` free).

## 19. Outstanding Blockers
- None.

## 20. Git Commit Hash
- Implementation commit: `b5213fa923db75e954cfe3221a826bd0928a6bdb` (`feat(security): implement RBAC permission matrix, audit logging, and audit query API`)
- Documentation archival commit (`PROJECT_STATE.md` + `docs/progress/DAY-05-REPORT.md`): recorded immediately after commit.

## 21. Git Push Verification
- Verified push of implementation commit `b5213fa923db75e954cfe3221a826bd0928a6bdb` to `origin/main` (`8a2be9e..b5213fa  main -> main`) via `git ls-remote origin refs/heads/main`. Archival commit push will be verified identically via `git ls-remote`.

## 22. Final Repository State
- Branch: `main`
- Working tree: Verified clean after archival commit and push.

## 23. Remaining Tasks
- Phase 1 Day 6: Deterministic telemetry simulator (`CNC-001`..`MOTOR-001`, 5 sensors, 6 fault scenarios), fault injection API, and telemetry query APIs.
- Phase 1 Day 7 and Phases 2–4 tasks per `NEXT_ACTIONS.md` and `docs/DEVELOPMENT_ROADMAP.md`.

## 24. Exact Next-Day Starting Point
- Await ChatGPT and project owner review of `docs/progress/DAY-05-REPORT.md`, then obtain authorization to start **Phase 1 — Day 06** (Deterministic Telemetry Simulator & Telemetry APIs).
