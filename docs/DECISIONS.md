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
- **Context:** Permission-aware RAG requires combining vector similarity with strict relational filtering (`access_level`, `machine_id`, `department`, `version`) inside a single ACID transaction boundary.
- **Decision:** Standardize on PostgreSQL 16 with `pgvector` for telemetry, auth/RBAC, audit logs, document metadata, and chunk embeddings.
- **Consequences:** Eliminates multi-database synchronization drift, simplifies local deployment, and guarantees authorization predicates are enforced atomically in SQL prior to vector ranking/return.
