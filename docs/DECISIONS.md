# Architecture & Engineering Decisions Log

This document tracks key technical and governance decisions throughout the Sovereign AI Workbench lifecycle.

---

## ADR-001: Documentation-First Initialization Before Implementation
- **Date:** 2026-12-15
- **Status:** Accepted
- **Context:** A 30-day multi-phase security-sensitive engineering project requires strict continuity across potential session interruptions, clear architectural boundaries, and auditable daily progress.
- **Decision:** Complete repository inspection, architecture specification, 30-day roadmap, governance rules, persistent state tracking, and reporting templates before writing application code in Phase 1 Day 1.
- **Consequences:** Ensures every subsequent phase adheres to a single source of truth and enables deterministic resume behavior across sessions.

## ADR-002: Strictly Local AI Execution via Modular Provider Abstraction
- **Date:** 2026-12-15
- **Status:** Accepted
- **Context:** Industrial telemetry and proprietary manuals cannot be sent to external cloud APIs. At the same time, open-weight local models evolve rapidly (e.g., future multimodal/vision/OCR models).
- **Decision:** Encapsulate all LLM and embedding interactions behind abstract provider interfaces (`TextGenerationProvider`, `EmbeddingProvider`, and future `MultimodalVisionProvider` / `OCRProvider`) routed by a task-aware `ModelRouter`. Implement `OllamaProvider` first with `qwen2.5:3b` and `nomic-embed-text`.
- **Consequences:** Prevents vendor/model lock-in, supports swapping or adding multimodal models later without rewriting orchestration or API layers, and keeps all inference strictly local.

## ADR-003: Server-Enforced Allowlisted Tool Registry & Machine Locking
- **Date:** 2026-12-15
- **Status:** Accepted
- **Context:** Letting an LLM generate SQL, run shell commands, or choose arbitrary machine targets introduces severe security and prompt-injection risks.
- **Decision:** Expose only 9 read-only tools via a backend `ToolExecutor`. Enforce RBAC, user `machine_id` scope, target machine locking, Pydantic v2 validation, untrusted content sanitization, execution timeouts, and `MAX_ITERATIONS = 5` in Python outside LLM control.
- **Consequences:** Prompt injections embedded in documents or logs cannot escalate privileges, cross machine boundaries, or execute write/control operations.

## ADR-004: PostgreSQL 16 + pgvector as Unified Relational and Vector Store
- **Date:** 2026-12-15
- **Status:** Accepted
- **Context:** Permission-aware RAG requires combining vector similarity with strict relational filtering (`access_level`, `machine_id`, `department`) inside a single ACID transaction boundary.
- **Decision:** Standardize on PostgreSQL 16 with `pgvector` for telemetry, auth/RBAC, audit logs, document metadata, and chunk embeddings.
- **Consequences:** Eliminates multi-database synchronization drift, simplifies local deployment, and guarantees authorization predicates are enforced atomically in SQL prior to vector ranking/return.

## ADR-005: Seven-Section Structured Diagnostic Report Schema
- **Date:** 2026-12-15
- **Status:** Accepted
- **Context:** The onboarding specification summarized diagnostic reports in 6 sections, whereas `MASTER_PROJECT_CONTEXT.md`, `docs/ARCHITECTURE.md`, and `docs/DEVELOPMENT_ROADMAP.md` define 7 sections that separate narrative telemetry observations from exact raw sensor readings.
- **Decision:** Standardize diagnostic reports on seven distinct, mandatory sections: (1) Observed Telemetry, (2) Exact Sensor Readings, (3) Document Evidence and Citations, (4) Root Cause Hypotheses, (5) Recommended Physical Checks, (6) Confidence (`HIGH` | `MEDIUM` | `LOW`), and (7) Data Limitations.
- **Consequences:** Enforces strict separation between measured sensor values, retrieved document citations, and diagnostic hypotheses, preventing hallucinated readings or blended claims.

## ADR-006: Comprehensive Daily Progress Reporting Standard
- **Date:** 2026-12-15
- **Status:** Accepted
- **Context:** The original `docs/REPORTING_TEMPLATE.md` contained 20 sections, while the governance specification defines 21 required items (including explicit *Tasks attempted*, *Outstanding blockers*, *Remaining tasks*, and separate *Bugs discovered* / *Bugs fixed*).
- **Decision:** Reconcile `docs/REPORTING_TEMPLATE.md` by preserving every section from the original 20-section template AND incorporating every item from the 21-item reporting specification without removing any requirement.
- **Consequences:** Every `docs/progress/DAY-XX-REPORT.md` follows a complete 24-section template ensuring full traceability across tasks, tests, bugs, blockers, security checks, and Git state.

## ADR-007: Repository State Synchronization and Repository-Specific Git Safety
- **Date:** 2026-12-15
- **Status:** Accepted
- **Context:** `PROJECT_STATE.md` listed an earlier clone path and commit `11e465837cf00c0c20ea4ab294692719fe2237ad` prior to the `4319317d2a1440e9e54b6570bd29878d1b83cded` initialization sync, and Windows NTFS ownership (`BUILTIN\Administrators` vs. `GAYATRI\Administrator`) triggered Git `dubious ownership` errors.
- **Decision:** Keep `PROJECT_STATE.md` synchronized with the verified local repository root (`E:\Sovereign-AI-Workbench\sovereign-ai-workbench`) and current `HEAD` without altering historical reports (`INITIALIZATION-REPORT.md`, past `WORK_LOG.md` entries). Only permit repository-specific `safe.directory` configuration for the verified repository path (`E:/Sovereign-AI-Workbench/sovereign-ai-workbench`); never disable Git ownership security globally (e.g., `safe.directory=*`).
- **Consequences:** Preserves historical accuracy while keeping live recovery state truthful and Windows Git operations secure.

## ADR-008: Multi-Dimensional Document Authorization Policy (Proposed Mapping)
- **Date:** 2026-12-15
- **Status:** Proposed (Documentation Reconciled; Implementation Deferred to Phase 1 Day 5 & Phase 3 Day 15/18)
- **Context:** `docs/DEVELOPMENT_RULES.md` deferred the mapping between user roles (`VIEWER`, `ENGINEER`, `ADMIN`) and document classifications (`PUBLIC`, `INTERNAL`, `CONFIDENTIAL`, `RESTRICTED`), and RAG retrieval requires `department` and `machine_id` isolation alongside role checks.
- **Decision:** Enforce document authorization in backend SQL/pgvector as a conjunction of **role**, **document classification**, **department**, and **machine scope**:
  - Classification ceiling by role: `VIEWER` (`PUBLIC`, `INTERNAL`), `ENGINEER` (`PUBLIC`, `INTERNAL`, `CONFIDENTIAL`), `ADMIN` (`PUBLIC`, `INTERNAL`, `CONFIDENTIAL`, `RESTRICTED`).
  - Department isolation: For `INTERNAL` and `CONFIDENTIAL` documents with a non-null `department`, non-admin users must match `user.department == document.department`.
  - Machine-level isolation: For any document with a non-null `machine_id`, non-admin users must have that `machine_id` in their assigned `UserMachineScope`.
  - Accordingly, the `User` ORM model must include a `department` attribute starting in Phase 1 Day 3.
- **Consequences:** Two users with the same role do not automatically share identical document access because their assigned `department` and `machine_id` scopes govern visibility. All predicates execute server-side in PostgreSQL before returning search results or feeding the agent.

## ADR-009: Experimental Verification of Embedding Output Before Fixing `pgvector` Dimension
- **Date:** 2026-12-15
- **Status:** Accepted (Live Dimension Observed 2026-12-23: `nomic-embed-text:latest` = `768` floats)
- **Context:** `DocumentChunk` requires a fixed `vector(N)` column definition in PostgreSQL `pgvector`, and changing vector dimensions after indexing requires table migration and re-embedding.
- **Decision:** Do not hardcode an unverified embedding dimension in early migrations or schemas; experimentally verify the exact vector length produced by the local `nomic-embed-text` model via Ollama before finalizing the `pgvector` column dimension in Phase 3 Day 15 (or earlier if defined in Phase 1/2).
- **Consequences:** Prevents dimension-mismatch failures at RAG ingestion/query time and ensures schema accuracy against the live local model runtime. *(Experimental verification on Day 08 against Ollama `0.40.25` confirmed `nomic-embed-text:latest` `/api/embed` returns `768`-dimensional vectors.)*

## ADR-010: Experimental Verification of Ollama Tool-Calling and Structured Output Strategy
- **Date:** 2026-12-15
- **Status:** Accepted (Benchmarked 2026-12-23 on Local `qwen2.5:3b`)
- **Context:** Small open-weight local models such as `qwen2.5:3b` vary in native tool-calling reliability versus constrained JSON prompting over Ollama's HTTP API.
- **Decision:** Experimentally benchmark and verify `qwen2.5:3b`'s native tool-calling and structured JSON output reliability against local Ollama during Phase 2 Day 8–11 before locking the ReAct orchestrator's parser/transport strategy. Regardless of format, all tool calls remain validated by Pydantic v2 and enforced by the trusted Python `ToolExecutor`.
- **Consequences:** Avoids brittle assumptions about 3B model function-calling behavior while preserving strict server-side tool allowlisting and schema enforcement. *(Day 08 live evaluation via `app.ai.evaluation` against Ollama `qwen2.5:3b` recorded **4/4** accurate native tool calls `[6144.67 ms cold, 385.18–497.07 ms warm]` and **4/4** schema-valid & accurate constrained JSON responses `[424.44–543.15 ms]`; both protocols are viable with Pydantic v2 validation inside Python.)*

## ADR-011: Proposed Frontend Testing Stack (Vitest and React Testing Library)
- **Date:** 2026-12-15
- **Status:** Proposed
- **Context:** `pytest` was specified for backend testing, while frontend testing tools were previously unspecified ("Appropriate frontend testing tools").
- **Decision:** Adopt **Vitest** and **React Testing Library** as the proposed frontend unit and component testing stack alongside the React + Vite frontend.
- **Consequences:** Integrates natively with Vite configuration, avoids heavy browser-automation overhead for component/RBAC-rendering tests, and supports Phase 3/4 UI verification without introducing extraneous frameworks.

## ADR-012: Pre-Phase 3 `.gitignore` Exclusions for Frontend Artifacts
- **Date:** 2026-12-15
- **Status:** Accepted
- **Context:** The initial `.gitignore` inherited at repository creation covers Python environments and artifacts only.
- **Decision:** Document the requirement to update `.gitignore` with Node.js/Vite/frontend exclusions (`node_modules/`, `frontend/dist/`, `.vite/`, frontend coverage/test caches) before scaffolding the React frontend in Phase 3 Day 20.
- **Consequences:** Prevents accidental commits of dependency trees or build artifacts when frontend development begins.
