# Development Rules & Governance — Sovereign AI Workbench

## 1. Presentation & Attribution Rule (Strict)

- Present this project **exclusively** as an independent personal engineering project.
- Never mention any hackathon, competition, problem statement number, sponsoring organization, or external competition in code, comments, UI copy, README, documentation, commit messages, or reports.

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

*(Document `access_level` hierarchy: `PUBLIC` / `INTERNAL` / `CONFIDENTIAL` / `RESTRICTED` — enforced server-side per role and machine/department assignment; exact access-level mapping will be codified in Phase 1 Day 5 & Phase 3 Day 15.)*

### 3.2 Mandatory Backend Security Controls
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
