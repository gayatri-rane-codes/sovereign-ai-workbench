-- Sovereign AI Workbench — First-boot PostgreSQL initialization script
-- Runs automatically only when initializing a fresh data volume.
-- Day 3 Alembic migrations also execute this statement idempotently.
CREATE EXTENSION IF NOT EXISTS vector;
