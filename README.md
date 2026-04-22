<div align="center">

<img src="https://img.shields.io/badge/Project_Continuum-AI_Project_Manager-6366f1?style=for-the-badge&logo=openai&logoColor=white" alt="Project Continuum" />

# Project Continuum

### AI-Powered Cognitive Project Manager — Never lose context on a dormant codebase again.

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776ab?logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![React 18](https://img.shields.io/badge/React-18-61dafb?logo=react&logoColor=black)](https://reactjs.org)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15%2B-316192?logo=postgresql&logoColor=white)](https://postgresql.org)
[![Ollama](https://img.shields.io/badge/Local_LLM-Ollama-black?logo=llama)](https://ollama.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

</div>

---

## What is this?

**Project Continuum** watches your local git repositories and runs an AI pipeline whenever you return after a break. Cloned a repo and have no idea where to start? Pick up a 3-month-old side project? This tool gives you an instant structured re-orientation:

| What you get | How |
|---|---|
| 📄 File-by-file summaries | LLM analyzes every source file |
| 🗺️ Interactive dependency graph | Visual architecture map with layer swimlanes |
| 📝 Session resume brief | "Here's where you left off" |
| 💬 Chat with your codebase | Context-grounded Q&A against your own code |
| 🔁 Incremental snapshots | Only re-processes changed files |

### 🧠 Supports local AND cloud LLMs — you choose

The built-in **LLM Router** tries providers in the order you configure and falls back gracefully:

```
Groq → Gemini → Cerebras → OpenRouter → NVIDIA → Ollama (local fallback)
```

Run **100% offline** with Ollama, **100% on free cloud tiers**, or mix both.  
No telemetry. No data leaves your machine unless you configure a cloud key.

---

## Prerequisites

| Tool | Version | Notes |
|---|---|---|
| Python | 3.11+ | Backend runtime |
| Node.js | 18+ | Frontend build |
| PostgreSQL | 15+ | Project/snapshot storage |
| Ollama | Latest | Only needed for local LLM mode |

---

## Quick Setup (5 minutes)

### 1 · Clone

```bash
git clone https://github.com/YOUR_USERNAME/project-continuum.git
cd project-continuum
```

### 2 · Configure environment

```bash
cp .env.example backend/.env
```

Open `backend/.env` and fill in **at minimum** these two values:

```env
DATABASE_URL=postgresql+asyncpg://postgres:YOUR_PASSWORD@localhost:5432/project_continuum

# ── Pick one LLM strategy ──────────────────────────────────────────────────

# Option A: 100% local (no API keys needed, requires Ollama)
LLM_PROVIDER_PRIORITY=["ollama"]
OLLAMA_MODEL=qwen2.5-coder:3b            # ollama pull qwen2.5-coder:3b

# Option B: cloud-first with local fallback (fastest, free tiers available)
LLM_PROVIDER_PRIORITY=["groq","gemini","ollama"]
GROQ_API_KEY=gsk_...                     # console.groq.com — FREE 500K tok/day
GEMINI_API_KEY=AIza...                   # aistudio.google.com — FREE 1.5M tok/day
```

> See `.env.example` for the full list of supported providers (Cerebras, OpenRouter, NVIDIA NIM, OpenAI, Together AI, HuggingFace).

### 3 · Backend

```bash
cd backend
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux

pip install -r requirements.txt
alembic upgrade head           # Create database tables
uvicorn app.main:app --reload  # Start API → http://localhost:8000
```

### 4 · Frontend

```bash
cd frontend
npm install
npm run dev                    # Start UI → http://localhost:5173
```

### 5 · (Optional) One-command start

After the first setup, use the helper script which checks prerequisites and launches both services:

```bash
python scripts/start.py
```

---

## Getting Free API Keys

| Provider | Free tier | Sign-up URL | Recommended model |
|---|---|---|---|
| **Groq** | 500K tokens/day | [console.groq.com](https://console.groq.com) | `llama-3.3-70b-versatile` |
| **Gemini** | 1.5M tokens/day | [aistudio.google.com](https://aistudio.google.com/app/apikey) | `gemini-2.0-flash` |
| **Cerebras** | Free tier | [cloud.cerebras.ai](https://cloud.cerebras.ai) | `llama-3.3-70b` |
| **OpenRouter** | Many free models | [openrouter.ai](https://openrouter.ai/keys) | `meta-llama/llama-3.3-70b-instruct:free` |
| **NVIDIA NIM** | 1,000 calls/month | [build.nvidia.com](https://build.nvidia.com) | `meta/llama-3.1-405b-instruct` |

---

## How the Pipeline Works

```
You open a project after N days of inactivity
        │
        ▼
  Watchdog detects the gap
        │
        ▼
  Snapshot Pipeline
   ├── 1. File Parser          Scans repo, extracts imports & AST skeletons
   ├── 2. Import Graph         Builds dependency graph (who imports whom)
   ├── 3. Importance Scoring   Ranks files by centrality + directory heuristics
   ├── 4. LLM Summarization    Generates per-file summaries (with token budgets)
   │         └── LLM Router: tries cloud APIs in priority order → Ollama fallback
   ├── 5. Commit Analyzer      Digests recent git history
   ├── 6. Context Combiner     Merges all outputs into a single snapshot
   └── 7. Resume Brief         "Here's where you left off"
        │
        ▼
  PostgreSQL snapshot saved
        │
        ▼
  React UI: browse summaries, graph, chat
```

**Resilient by design** — file summaries are written to DB incrementally. If the pipeline crashes, it resumes from the last successful file on the next run.

---

## Project Structure

```
project-continuum/
├── backend/
│   ├── app/
│   │   ├── api/          REST endpoints (projects, snapshots, chat…)
│   │   ├── agents/       Pipeline steps (parser, graph, summarizer…)
│   │   ├── services/     LLM router, persistence, file watcher
│   │   ├── models/       SQLAlchemy ORM
│   │   └── schemas/      Pydantic request/response schemas
│   ├── alembic/          Database migrations
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── components/   DependencyGraph, ChatTab, SnapshotHistory…
│       ├── pages/        Dashboard, ProjectDetail, ProjectSettings…
│       └── services/     Typed API client
├── scripts/
│   ├── start.py          One-command launcher with prerequisite checks
│   └── run_migrations.py Standalone Alembic runner
└── .env.example          All configuration options documented
```

---

## Tech Stack

**Backend** — FastAPI · SQLAlchemy 2 (async) · Alembic · Pydantic v2 · Loguru · httpx  
**Frontend** — React 18 · TypeScript · Vite · React Flow · Dagre · Framer Motion  
**LLM** — Ollama (local) · Groq · Google Gemini · Cerebras · OpenRouter · NVIDIA NIM · OpenAI

---

## Contributing

1. Fork → branch → PR
2. Backend tests: `cd backend && python -m pytest`
3. TypeScript check: `cd frontend && npx tsc --noEmit`

---

## License

MIT — see [LICENSE](LICENSE)

---

<div align="center">

**Keywords:** AI project manager · codebase summarizer · local LLM · Ollama · code context · developer tool · dependency graph · FastAPI · React · self-hosted AI

</div>
