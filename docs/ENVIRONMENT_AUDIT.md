# Development Machine Environment Audit — Sovereign AI Workbench

- **Date:** 2026-12-15
- **Phase / Day:** Phase 1 — Day 1 (Repository Setup, Architecture Finalization & Environment Planning)
- **Repository Root:** `E:\Sovereign-AI-Workbench\sovereign-ai-workbench`
- **Audit Scope:** Local programming tools, container runtime, database availability, local AI runtime & models (read-only check; no models downloaded), and host hardware feasibility.

---

## 1. Summary Matrix

| Category | Component | Detected Version / Spec | Verification Command | Actual Result | Status | Recommended Action | Blocks Subsequent Dev? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Programming** | Python | `3.11.9` | `python --version` | Returned `Python 3.11.9` (meets Python 3.11+ requirement) | `PASS` | None; create isolated `.venv` in `backend/` on Day 2 | No |
| **Programming** | `py` launcher | Not found | `py --version` | `No installed Python found!` (`python.exe` is directly on `PATH`) | `NOT INSTALLED` | Optional; invoke `python` directly (already on `PATH`) | No |
| **Programming** | `pip` | `26.3` | `pip --version` | Returned `pip 26.3` under Python 3.11 | `PASS` | Use inside `backend/.venv` starting Day 2 | No |
| **Programming** | Node.js | `v24.19.0` | `node --version` | Returned `v24.19.0` | `PASS` | Ready for Phase 3 frontend scaffolding | No |
| **Programming** | `npm` | `11.17.0` | `npm --version` | Returned `11.17.0` | `PASS` | Ready for Phase 3 frontend dependencies | No |
| **Programming** | Git | `2.56.1.windows.1` | `git --version` | Returned `git version 2.56.1.windows.1` | `PASS` | Repository-specific `safe.directory` already configured | No |
| **Containers** | Docker CLI | `29.7.2` (`build a7dcaa6`) | `docker --version` | Returned `Docker version 29.7.2, build a7dcaa6` | `PASS` | None | No |
| **Containers** | Docker Compose | `v5.5.1` | `docker compose version` | Returned `Docker Compose version v5.5.1` (note: sandboxed shell blocks user `.docker\config.json` plugin lookup) | `PASS` | Run Docker Compose commands with daemon active and proper permissions | No |
| **Containers** | Docker Daemon | Not running | `docker info --format '{{.ServerVersion}}'` | `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine` | `FAIL` | Start Docker Desktop before launching PostgreSQL 16 + `pgvector` container; free space on `C:\` if WSL2 disk grows | **Yes (blocks Day 2/3 DB startup until started)** |
| **Database** | Native PostgreSQL (`psql`) | Not installed | `psql --version` / `Get-ChildItem 'C:\Program Files\PostgreSQL'` | `psql` not recognized; `C:\Program Files\PostgreSQL` absent; port `5432` closed | `NOT INSTALLED` | Intentional: run PostgreSQL 16 + `pgvector` via `docker-compose.yml` | No (Docker Compose planned) |
| **Database** | Native `pgvector` | Not installed natively | Checked alongside native PostgreSQL | No native PostgreSQL installation present | `NOT INSTALLED` | Provision via `pgvector/pgvector:pg16` Docker image + `CREATE EXTENSION IF NOT EXISTS vector;` | No (Docker Compose planned) |
| **Local AI** | Ollama CLI | `0.40.22` | `ollama --version` | Returned `ollama version is 0.40.22` | `PASS` | None | No |
| **Local AI** | Ollama Local Service & API | Listening on `127.0.0.1:11434` (PID `17912`) | `Get-NetTCPConnection -LocalPort 11434` / `Invoke-WebRequest http://127.0.0.1:11434/api/tags` | HTTP `200 OK` returned JSON model list (`ollama` process active) | `PASS` | Note: sandboxed shells block localhost sockets; integration tests hitting Ollama must allow loopback access | No |
| **Local AI** | `qwen2.5:3b` model | Installed (`357c53fb659c`, `1.9 GB`) | `ollama list` | Listed `qwen2.5:3b` (modified 9 days ago) | `PASS` | Ready for Phase 2 Day 8 integration & tool-calling verification | No |
| **Local AI** | `nomic-embed-text` model | Installed (`0a109f422b47`, `274 MB`) | `ollama list` | Listed `nomic-embed-text:latest` (modified 9 days ago) | `PASS` | Verify output embedding dimension in Phase 2/3 per `ADR-009` | No |
| **Hardware** | Operating System | `Microsoft Windows 11 Home Single Language` (`10.0.26300`, 64-bit) | `Get-CimInstance Win32_OperatingSystem` | Verified 64-bit Windows 11 host | `PASS` | None | No |
| **Hardware** | CPU | `11th Gen Intel(R) Core(TM) i5-11400H @ 2.70GHz` (6 cores / 12 logical processors) | `Get-CimInstance Win32_Processor` | 6 physical cores, 12 logical threads | `PASS` | Sufficient for local FastAPI, Postgres, and Ollama | No |
| **Hardware** | System RAM | `15.73 GB` total (`6.58 GB` free at check time) | `Get-CimInstance Win32_OperatingSystem` | `15.73 GB` total, `6.58 GB` available | `PASS` | Close heavy background apps when running Docker + Ollama + Vite concurrently | No |
| **Hardware** | Disk Space (`C:\` and `E:\`) | `C:\` `4.94 GB` free (`248.26 GB` used); `E:\` `121.49 GB` free (`78.7 GB` used) | `Get-PSDrive -PSProvider FileSystem` | `E:\` has ample space (`121.49 GB` free); `C:\` is tight (`4.94 GB` free) | `PASS` (with warning on `C:\`) | Keep project, venvs, and document storage on `E:\`; free space on `C:\` or configure Docker Desktop disk location before pulling Postgres images | **Potential blocker if `C:\` fills up during Docker image pull** |
| **Hardware** | GPU | `NVIDIA GeForce RTX 3050 Laptop GPU` (`4096 MiB` total VRAM, `3964 MiB` free) | `nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv,noheader` | `NVIDIA GeForce RTX 3050 Laptop GPU, 4096 MiB, 3964 MiB` | `PASS` | `qwen2.5:3b` (`1.9 GB`) + `nomic-embed-text` (`274 MB`) fit comfortably within 4 GB VRAM | No |

---

## 2. Detailed Verification Notes

### A. Programming Tools
- **Python 3.11.9 & pip 26.3:** Meets the `Python 3.11+` project requirement (`pip` located at `C:\Users\Administrator\AppData\Local\Programs\Python\Python311\Lib\site-packages\pip`).
- **Node.js v24.19.0 & npm 11.17.0:** Installed and ready for Phase 3 React/Vite frontend scaffolding.
- **Git 2.56.1.windows.1:** Verified functional with repository-specific `safe.directory=E:/Sovereign-AI-Workbench/sovereign-ai-workbench`.

### B. Container & Database Infrastructure
- **Docker CLI (`29.7.2`) & Docker Compose (`v5.5.1`):** Both installed on the host.
- **Docker Daemon (`FAIL`):** The Docker Desktop Linux engine pipe (`//./pipe/dockerDesktopLinuxEngine`) was not active during the audit. Starting Docker Desktop is required before running `docker compose up -d` in Day 2/3.
- **PostgreSQL & `pgvector`:** Not installed natively on Windows (`psql` absent, port `5432` closed). Because the architecture standardizes on containerized PostgreSQL 16 + `pgvector` (`docker-compose.yml`), native PostgreSQL is not required, avoiding port `5432` conflicts.

### C. Local AI Infrastructure (Ollama)
- **Service Status:** Ollama `0.40.22` is actively running on `127.0.0.1:11434` (`OwningProcess` PID `17912`), returning HTTP `200 OK` on `/api/tags`.
- **Installed Models (Verified via `ollama list`, without downloading):**
  - `qwen2.5:3b` (`1.9 GB`)
  - `nomic-embed-text:latest` (`274 MB`)
  - `qwen2.5:1.5b` (`986 MB`, pre-existing)
- **Sandbox Behavior Note:** Inside the restricted agent terminal sandbox, loopback TCP connections (`127.0.0.1:11434`), CIM/WMI hardware queries, Service Control Manager queries, and `C:\Users\Administrator\.docker\config.json` access are blocked by sandbox policy. Verification commands for those host services were executed outside the sandbox in read-only mode.

### D. Hardware Feasibility Assessment
- **Compute & VRAM:** The 6-core/12-thread i5-11400H CPU, `15.73 GB` RAM, and `NVIDIA GeForce RTX 3050 Laptop GPU` (`4096 MiB` VRAM, `3964 MiB` free) can run `qwen2.5:3b` (`1.9 GB`) and `nomic-embed-text` (`274 MB`) locally with GPU acceleration alongside PostgreSQL 16 + FastAPI.
- **Storage Caution (`C:\` Drive):** While `E:\` has `121.49 GB` free for the repository, virtual environments, and uploaded RAG documents, `C:\` currently has only `4.94 GB` free. Pulling the PostgreSQL `pgvector` container image and creating WSL2 Docker virtual disk storage on `C:\` should be monitored (and Docker Desktop's disk image path or `C:\` free space adjusted before Day 2/3).
