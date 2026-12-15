# Development Rules & Governance — Sovereign AI Workbench

## 1. Presentation & Attribution Rule (Strict)

- Present this project **exclusively** as an independent personal engineering project.
- Never reference external events, contests, challenge identifiers, or external organizations in code, comments, UI copy, README, documentation, commit messages, or reports.

## 2. Engineering & Verification Discipline

1. **No Superficial Implementations:** Do not build stubbed or fake workflows disguised as complete features.
2. **Verified Completion Only:** Never mark a feature, task, or day complete without executing actual tests/checks and observing real passing results.
3. **Honest Capability Reporting:**
   - Do not claim multimodal/OCR capabilities are active until the relevant local model and processing pipeline are implemented and tested.
   - Never display or claim "air-gapped" status unless offline/no-egress execution has actually been verified.
4. **Explicit Simulation Attribution:** All simulated telemetry, alerts, and events must clearly indicate they are simulated (`is_simulated: true` in data, explicit badge in UI).
5. **No Physical Control:** Never implement PLC commands, actuator writes, or machine control endpoints. The system is strictly read-only advisory.

## 3. Security & Authorization Rules

### 3.1 Role-Based Permission Matrix

| Capability | VIEWER | ENGINEER | ADMIN |
| :--- | :--- | :--- | :--- |
| View assigned assets & live/historical telemetry | Yes (scoped) | Yes (scoped) | Yes (all) |
| View alerts, events, error logs, maintenance history | Yes (scoped) | Yes (scoped) | Yes (all) |
| Run read-only Agentic Diagnostics | Yes (scoped) | Yes (scoped) | Yes (all) |
| Inject / reset simulated faults | No | Yes (scoped) | Yes (all) |
| Search Knowledge Base (within access level & scope) | Yes (scoped) | Yes (scoped) | Yes (all) |
| Upload / re-index / delete Knowledge Base documents | No | Yes (scoped) | Yes (all) |
| View immutable Audit Trail | No | No | Yes |
| Manage users, roles, and machine assignments | No | No | Yes |
| View System Health & Sovereignty Status | Yes | Yes | Yes |

*(Document `access_level` hierarchy: `PUBLIC` / `INTERNAL` / `CONFIDENTIAL` / `RESTRICTED` — enforced server-side per ADR-008. Proposed authorization matrix below; implementation deferred to Phase 1 Day 5 & Phase 3 Day 15/18.)*

### 3.2 Proposed Multi-Dimensional Document Authorization Matrix (ADR-008)

Document visibility is evaluated in trusted backend SQL/pgvector as a strict conjunction of **role**, **document classification**, **department**, and **machine scope**. **Two users with the same role do not automatically have identical document access** because each user's `department` and assigned `machine_id` scopes differ.

| Document Classification | `VIEWER` | `ENGINEER` | `ADMIN` | Department Scope Rule | Machine Scope Rule |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `PUBLIC` | Yes (scoped) | Yes (scoped) | Yes (all) | Not restricted by department | If `document.machine_id` is set, non-admins must hold that `machine_id` in `UserMachineScope` |
| `INTERNAL` | Yes (scoped) | Yes (scoped) | Yes (all) | If `document.department` is set, non-admins must match `user.department` | If `document.machine_id` is set, non-admins must hold that `machine_id` in `UserMachineScope` |
| `CONFIDENTIAL` | No (Denied) | Yes (scoped) | Yes (all) | Non-admins (`ENGINEER`) must match `user.department == document.department` (requires non-null matching department) | If `document.machine_id` is set, `ENGINEER` must hold that `machine_id` in `UserMachineScope`; `ADMIN` unrestricted |
| `RESTRICTED` | No (Denied) | No (Denied) | Yes (all) | `ADMIN` only | `ADMIN` only |

*Note: All document searches, retrievals, and denials are logged via the immutable `AuditLog`.*

### 3.3 Mandatory Backend Security Controls
- Passwords hashed with strong adaptive algorithm (`bcrypt` or `argon2`).
- JWT tokens signed with secret loaded from environment, validated with strict expiration (`exp`) and algorithm checks.
- Every protected endpoint enforces authentication + RBAC + machine-level isolation in trusted Python code.
- The LLM **never** determines permissions, **never** accesses PostgreSQL directly, and **never** selects arbitrary files or shell commands.
- `MAX_ITERATIONS = 5` is a hard server-side constant for agent execution.
- All uploaded documents and retrieved chunks are treated as untrusted data and sanitized against prompt injection.
- Secrets (`.env`, private keys, credentials) must never be committed to Git.

## 4. Frontend Design Rules

- **Palette:** `#0B0F19` (primary background), `#111827` (secondary panels), `#1E293B` (borders); Semantic indicators: Emerald (Healthy), Amber (Warning), Crimson (Critical), Cyan (Informational).
- **Typography:** Clean sans-serif UI text; `JetBrains Mono` or `Fira Code` for telemetry values, timestamps, machine IDs, and logs.
- **Forbidden Elements:**
  - Zero emojis anywhere in the UI.
  - Lucide React icons exclusively (no mixed icon packs).
  - No generic AI marketing copy, decorative gradients, or unnecessary animations.
  - No fake buttons, dead links, or placeholder panels presented as live features.
- **Testing & Repo Hygiene:** Backend tests use `pytest`; proposed frontend testing tools are **Vitest** and **React Testing Library** (ADR-011). Update `.gitignore` with Node.js/Vite exclusions before Phase 3 frontend scaffolding (ADR-012).
- **Persistent Banners:** `ON-PREMISE INFERENCE` and `READ-ONLY ADVISORY — NO ACTUATOR CONTROL` must remain visible in the console shell.

## 5. Limit Management, Checkpointing & Resume Protocol

1. **Persistent State Files:** Keep `PROJECT_STATE.md`, `WORK_LOG.md`, and `NEXT_ACTIONS.md` continuously up to date.
2. **Checkpoint Triggers:** Update state files before starting substantial tasks, after completing a component, after running tests, after bug fixes, before long commands, before committing, and whenever session limits approach.
3. **No Duplicate Execution:** When resuming, always read `MASTER_PROJECT_CONTEXT.md`, `PROJECT_STATE.md`, `NEXT_ACTIONS.md`, `WORK_LOG.md`, and the latest progress report; inspect Git status and source files; and continue from the first genuinely incomplete task.
4. **Work in Small Tested Increments:** Inspect -> implement one focused component -> test -> fix -> checkpoint -> proceed.

## 6. GitHub Version Control Rules

- Repository: `https://github.com/gayatri-rane-codes/sovereign-ai-workbench`
- Default branch: `main`
- Use Conventional Commits (`feat(scope): ...`, `fix(scope): ...`, `docs(scope): ...`, `test(scope): ...`, `chore(scope): ...`).
- Before every commit/push: review `git status` and `git diff`, scan for secrets or confidential data, run relevant tests, stage intended files explicitly, commit, push to `origin main`, and verify remote state.
- **Never** force-push, rewrite shared history, commit secrets, or claim a push succeeded without verification.
- **Git Ownership Safety (ADR-007):** On Windows, if ownership mismatch occurs, configure only the verified exact repository path in `safe.directory` after verifying directory ownership; never configure `safe.directory=*` or disable Git ownership checks globally.
