# DAY-04 REPORT — Authentication, JWT Security, Password Hashing & Role-Based Access Control (RBAC)

- **Date:** 2026-12-18
- **Phase:** Phase 1 — Foundation
- **Day:** Day 04 of 30
- **Overall Day Status:** COMPLETED AND VERIFIED

---

## 1. Phase and Day
Phase 1 — Foundation, Day 04 of 30 (`P1-D4`: Argon2id password hashing, PyJWT access token issuance and verification, `/api/v1/auth/{register,login,me}`, backend RBAC (`VIEWER`, `ENGINEER`, `ADMIN`), admin user/machine-scope management, and machine-isolation enforcement).

## 2. Objectives
- Verify repository state, Docker PostgreSQL health, Alembic revision (`0001_initial_schema`), seeded assets (`CNC-001`..`MOTOR-001`), and existing Day 2–3 code.
- Implement Argon2id password hashing and verification without logging or exposing plaintext passwords or hashes.
- Implement JWT creation and strict validation (`sub`, `exp`, signature, approved HMAC algorithms) using `JWT_SECRET_KEY`.
- Implement `/api/v1/auth/register`, `/api/v1/auth/login`, and `/api/v1/auth/me` with least-privilege `VIEWER` default and privilege-escalation prevention.
- Implement server-side RBAC dependencies, admin user & machine-scope management (`/api/v1/admin/users`), and machine-isolation endpoints (`/api/v1/assets`).
- Write and execute unit, ASGI, and genuine isolated PostgreSQL integration tests alongside Ruff checks and secret scans.

## 3. Tasks Attempted
- Inspected repository root, `main` / `origin/main` (`0e109206149ab149594f44bf1a36963fae1c5036`), `sovereign_workbench_postgres`, `alembic current`, existing `User`/`UserMachineScope`/`Asset` models, and `pwdlib`/`PyJWT` APIs.
- Added non-generator `get_db_dep` in `backend/app/db/session.py` and pure ASGI `_SessionCleanupMiddleware` in `backend/app/main.py`.
- Implemented `backend/app/core/security.py` and `backend/app/core/rbac.py`.
- Implemented `backend/app/schemas/auth.py`, `backend/app/schemas/asset.py`, `backend/app/services/auth_service.py`, and route modules `auth.py`, `admin_users.py`, and `assets.py`.
- Added unit tests (`test_security.py`), isolated ASGI API tests (`test_auth_api.py`), and genuine isolated PostgreSQL integration tests (`test_auth_postgres_integration.py`).
- Ran Ruff lint/format, `pytest`, `alembic check`, development DB integrity check, and secret scan.

## 4. Tasks Completed
- [x] Verified repository state, PostgreSQL container (`healthy`), `0001_initial_schema (head)`, and 5 seeded assets.
- [x] Implemented Argon2id password hashing & constant-work unknown-account timing guard in `backend/app/core/security.py`.
- [x] Implemented PyJWT HS256/HS384/HS512 token issuance (`sub`, `role`, `iat`, `exp`, `jti`) & strict validation (`require=["sub", "exp"]`).
- [x] Implemented `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, and `GET /api/v1/auth/me`.
- [x] Implemented centralized RBAC (`VIEWER`, `ENGINEER`, `ADMIN`), `require_roles`, `require_admin`, `enforce_machine_access`, `/api/v1/admin/users`, `/api/v1/admin/users/{user_id}/machines`, and `/api/v1/assets`.
- [x] Verified 45 unit/ASGI tests in sandbox (`-m "not postgres"`) and all 46 tests (including isolated live PostgreSQL `sovereign_workbench_auth_test`) on host.
- [x] Verified `ruff check` (`All checks passed!`), `ruff format --check` (`41 files already formatted`), `alembic check`, and `0` secrets.
- [x] Committed (`d2f5eae841e906e67339a7ff255f7ea1b4d7e07e`) and pushed to `origin/main`.

## 5. Tasks Incomplete
- None within Day 4 scope.

## 6. Detailed Implementation Summary
- **Password & JWT Security (`backend/app/core/security.py`):** Uses `pwdlib` `PasswordHash((Argon2Hasher(),))` producing `$argon2id$` hashes, rejects empty/whitespace passwords, uses `_DUMMY_PASSWORD_HASH` for unknown login emails, and wraps `PyJWT` (`HS256`/`HS384`/`HS512`) with strict signature/expiration/`sub` validation.
- **RBAC & Machine Isolation (`backend/app/core/rbac.py`):** `get_current_user` validates Bearer JWTs and always reloads the active `User` and `UserMachineScope` rows from PostgreSQL; `require_roles` / `require_admin` enforce server-side role checks (`403 Forbidden`); `enforce_machine_access` allows `ADMIN` across existing assets and denies non-admins (`403 Forbidden`) for unassigned or nonexistent machine IDs.
- **Auth Service & Endpoints (`auth_service.py`, `auth.py`, `admin_users.py`, `assets.py`):**
  - `POST /api/v1/auth/register`: enforces unique lowercased email (`409`), requires non-empty `department`, hashes password with Argon2id, hardcodes `role=VIEWER`, uses `ConfigDict(extra="forbid")` to reject `role`/`is_active` escalation payloads (`422`), and returns `UserResponse` (excluding `hashed_password`).
  - `POST /api/v1/auth/login`: verifies email/password/active status and returns identical `401` detail (`"Invalid email or password."`) across wrong password, unknown email, and disabled account.
  - `GET /api/v1/auth/me`: returns `UserResponse` with `assigned_machines`.
  - `POST/GET /api/v1/admin/users` & `PUT /api/v1/admin/users/{user_id}/machines`: `ADMIN`-only user creation and idempotent machine-scope assignment validated against `assets`.
  - `GET /api/v1/assets` & `GET /api/v1/assets/{asset_id}`: enforces machine-level isolation across roles.
- **Session Lifecycle (`session.py`, `main.py`):** Added non-generator `get_db_dep` paired with pure ASGI `_SessionCleanupMiddleware` so request-scoped SQLAlchemy sessions close cleanly in `finally` without `BaseHTTPMiddleware` or `anyio.CancelScope` overhead.

## 7. Files Created
- `backend/app/core/security.py`
- `backend/app/core/rbac.py`
- `backend/app/schemas/auth.py`
- `backend/app/schemas/asset.py`
- `backend/app/services/__init__.py`
- `backend/app/services/auth_service.py`
- `backend/app/api/routes/auth.py`
- `backend/app/api/routes/admin_users.py`
- `backend/app/api/routes/assets.py`
- `backend/tests/test_security.py`
- `backend/tests/test_auth_api.py`
- `backend/tests/test_auth_postgres_integration.py`
- `docs/progress/DAY-04-REPORT.md` (this file, committed in archival sync)

## 8. Files Modified
- `backend/app/db/session.py`
- `backend/app/main.py`
- `backend/pyproject.toml`
- `PROJECT_STATE.md`
- `WORK_LOG.md`
- `NEXT_ACTIONS.md`

## 9. Files Deleted
- None

## 10. Architecture Decisions
- Reused existing `User` schema from `0001_initial_schema` (already containing `name`, `email`, `department`, `role`, `hashed_password`, `is_active`)—no additional Alembic migration needed.
- Used strict email regex + normalization in Pydantic v2 schemas rather than adding an unapproved `email-validator` dependency.
- Rejected unknown/privileged fields on `UserRegisterRequest` via `ConfigDict(extra="forbid")` (`422`) and hardcoded `UserRole.VIEWER` in `register_user`.

## 11. Dependencies Added or Removed
- **Added:** None (uses already-pinned `PyJWT==2.15.1`, `pwdlib==0.4.2`, `argon2-cffi==25.1.0`).
- **Removed:** None.

## 12. Commands Executed
- `git rev-parse --show-toplevel`, `branch --show-current`, `status -s`, `rev-parse HEAD`, `ls-remote origin refs/heads/main` — verified `main` at `0e109206149ab149594f44bf1a36963fae1c5036`.
- `docker ps --filter name=sovereign_workbench_postgres`, `alembic current`, `psql -c "\dt" -c "SELECT asset_id, is_simulated FROM assets ORDER BY asset_id;"` — confirmed healthy PostgreSQL, `0001_initial_schema (head)`, 5 seeded assets.
- `.\.venv\Scripts\ruff.exe check app tests alembic` & `ruff format --check app tests alembic`.
- `.\.venv\Scripts\pytest.exe -m "not postgres" -v` (sandbox).
- `.\.venv\Scripts\pytest.exe -v` (host, including isolated PostgreSQL `sovereign_workbench_auth_test`).
- `.\.venv\Scripts\alembic.exe check` & `psql` verification on `sovereign_workbench`.
- `Select-String` secret scan & `git check-ignore -v .env backend/.venv`.
- `git commit -m "feat(auth): implement Argon2id hashing, JWT auth, RBAC, and machine-scope endpoints"` (`d2f5eae841e906e67339a7ff255f7ea1b4d7e07e`), `git push origin main`, `git ls-remote origin refs/heads/main`.

## 13. Tests Performed
- Password security & PyJWT unit tests (`backend/tests/test_security.py`, 7 tests).
- Isolated ASGI auth/RBAC/machine-scope tests (`backend/tests/test_auth_api.py`, 5 comprehensive multi-step tests).
- Genuine isolated PostgreSQL integration test (`backend/tests/test_auth_postgres_integration.py`, 1 end-to-end test against disposable `sovereign_workbench_auth_test` with Alembic `upgrade head` + seeded assets + `$argon2id$` DB verification).
- Existing Day 2 & Day 3 regression tests (`test_config.py`, `test_health.py`, `test_logging.py`, `test_models.py`, `test_migrations_and_seed.py`, 33 tests).
- `ruff check` & `ruff format --check` across `app`, `tests`, and `alembic`.
- `alembic check` and `sovereign_workbench` table/asset preservation check.

## 14. Test Results (Actual Pass/Fail)
| Check / Test Suite | Execution Scope | Status | Observed Result |
| :--- | :--- | :--- | :--- |
| `ruff check app tests alembic` | All backend app, tests & Alembic | **PASS** | `All checks passed!` (`0` errors) |
| `ruff format --check app tests alembic` | 41 Python files | **PASS** | `41 files already formatted` |
| `pytest -m "not postgres" -v` (sandbox) | 45 unit & isolated ASGI tests | **PASS** | `45 passed, 1 deselected in 3.36s` |
| `pytest -v` (host full suite) | All 46 tests (including live PostgreSQL integration test) | **PASS** | `46 passed, 0 failed, 0 skipped in 4.18s` |
| `alembic check` | Live `sovereign_workbench` schema parity | **PASS** | `No new upgrade operations detected.` |
| `sovereign_workbench` DB check | Seeded assets & dev data preservation | **PASS** | Exact 5 simulated assets intact (`CNC-001`..`MOTOR-001`), `users_count = 0` |
| Secret scan & `.gitignore` check | `backend/app`, `alembic`, `pyproject.toml` | **PASS** | `0` secrets; `.env` & `backend/.venv` ignored |

## 15. Security Verification
- Confirmed Argon2id (`$argon2id$`) hashing persisted in PostgreSQL (`test_auth_postgres_integration.py`) and never plaintext.
- Confirmed `hashed_password` and `password` never appear in `UserResponse` payloads.
- Confirmed `POST /api/v1/auth/register` rejects `role="ADMIN"` payloads (`422`) and always assigns `VIEWER`.
- Confirmed `POST /api/v1/auth/login` returns identical `401` errors for invalid password, unknown email, and inactive account, with timing guard on unknown email.
- Confirmed expired, tampered-signature, malformed, and missing-`sub` JWTs fail with `401`.
- Confirmed `VIEWER` and `ENGINEER` receive `403` on `/api/v1/admin/users` and unassigned/unknown machine endpoints (`/api/v1/assets/{asset_id}`).
- Confirmed zero hardcoded secrets or `.env` leaks.

## 16. Bugs Discovered & 17. Bugs Fixed
- **Discovered (Sandbox Event Loop):** `yield` dependency (`AsyncGenerator`) and `@application.middleware("http")` (`BaseHTTPMiddleware`) triggered `anyio.CancelScope` / `create_task_group()` requiring an active event loop in `_drive_coro` sandbox tests. **Fixed** via non-generator `get_db_dep` + pure ASGI `_SessionCleanupMiddleware`.
- **Discovered (`test_auth_api.py` `_FakeSession`):** Substring match `"SELECT users.id" in sql` matched full `select(User)` queries. **Fixed** using exact `WHERE users.email =` / `WHERE users.id =` and exact single-column check.
- **Discovered (`ruff` `S105`/`S106`/`S608`):** Removed redundant `token_type="bearer"` call argument, annotated OAuth2 `token_type` literal with `# noqa: S105`, and converted test DB creation/termination to `psycopg.sql.Identifier` + parameterized query.

## 18. Known Limitations
- Audit log persistence (`AuditLog` rows on login attempts, access denials, and admin user changes) is scheduled for Phase 1 Day 5 (`AuditLog` foundation).
- Refresh tokens and password reset flows are intentionally omitted per Day 4 instructions.

## 19. Outstanding Blockers
- None.

## 20. Git Commit Hash
- Day 4 implementation & tracking commit: `d2f5eae841e906e67339a7ff255f7ea1b4d7e07e` (`feat(auth): implement Argon2id hashing, JWT auth, RBAC, and machine-scope endpoints`)

## 21. Git Push Verification
- `git push origin main`: `0e10920..d2f5eae  main -> main`
- `git ls-remote origin refs/heads/main`: verified `d2f5eae841e906e67339a7ff255f7ea1b4d7e07e	refs/heads/main`
- Followed by archival commit for `docs/progress/DAY-04-REPORT.md` and `PROJECT_STATE.md`.

## 22. Final Repository State
- Branch: `main`
- Working tree: clean after archival commit of `docs/progress/DAY-04-REPORT.md`

## 23. Remaining Tasks
- `P1-D5` through `P1-D7` (Days 5–7), followed by Phases 2–4 and Days 29–30.

## 24. Exact Next-Day Starting Point
Await ChatGPT and project owner review of `docs/progress/DAY-04-REPORT.md` and explicit authorization to begin **Phase 1 — Day 5**: implement centralized RBAC permission helpers, machine-level isolation hardening across endpoints, immutable `AuditLog` writer service recording auth events / access denials / admin actions, read-only `ADMIN` audit query endpoint, and Day 5 security tests.
