# CreatorJoy

[![CI](https://github.com/bhoomiguptaaa/CreatorJoy/actions/workflows/ci.yml/badge.svg)](https://github.com/bhoomiguptaaa/CreatorJoy/actions/workflows/ci.yml)

> **Paste two YouTube URLs. Ask why one outperformed the other.**

A full-stack YouTube comparison RAG application that ingests two videos, indexes timestamp-aware transcript chunks in Neon Postgres (`pgvector` + `tsvector`), routes questions through a LangGraph `StateGraph`, streams GFM Markdown analysis with Groq (`openai/gpt-oss-120b`), verifies inline timestamp citations against retrieved bounds, and surfaces grounding & latency telemetry in a collapsible retrieval trace.

**Live Production Deployment:**
- **Frontend (Vercel):** https://creator-joy-web.vercel.app
- **Backend API (Render):** https://creatorjoy-api.onrender.com (Health check: `GET /healthz` → `{"status":"ok"}`)

---

## What It Does

- **Ingest two YouTube URLs in one workflow** — pulls channel/video metadata (YouTube Data API v3 with `yt-dlp` fallback), resolves transcripts through a 3-stage fallback cascade, generates 384-dim `BAAI/bge-small-en-v1.5` embeddings locally via ONNX (`fastembed`), and caches results in Neon Postgres (24-hour TTL).
- **Side-by-side comparison sidebar** — displays video cards and a compact, aligned `MetricsTable` (`Metric`, `Vid A`, `Vid B`, `Delta`) with proportional bars and abbreviated deltas.
- **Query-routed hybrid retrieval** across four query classes:
  - *Hook analysis* (`hook`) — `"Compare hooks in first 5 seconds"` → deterministic `metadata_filter` on `intro_5s` / `intro_15s`.
  - *Engagement stats* (`engagement_stats`) — `"What's the engagement rate of each?"` → `structured_stats` SQL context only (0 vector calls).
  - *Comparison* (`comparison`) — `"Suggest improvements for Video B"` → `hybrid_rrf_parallel` (`pgvector` + `tsvector` RRF top-k per video).
  - *Single video* (`single_video`) — `"What did Video A say about …?"` → `hybrid_rrf_scoped` scoped to the referenced video.
- **GFM Markdown streaming & grounding observability** — consumes `metadata`, `token`, `grounding`, `done`, and `error` SSE events to render `react-markdown` + `remark-gfm` tables, clickable `[A:M:SS]` / `[B:M:SS]` citation pills (in-page YouTube iframe seek with `&t=` new-tab fallback), `verified_citations/total_citations verified` grounding badges, and a collapsible **Inspect retrieval trace** drawer (`retrieval_ms`, `ttft_ms`, `invalid_tags`, and chunk previews).
- **Thread-scoped conversation memory** — persists turns in Postgres `chat_messages` keyed by a client-generated `thread_id` (reset on new ingest, clear chat, or new analysis).

---

## Live Screenshots

| Initial Workspace | Loaded Videos & Metrics Table |
| :---: | :---: |
| ![Empty State](docs/assets/empty-state.png) | ![Workspace Metrics](docs/assets/workspace-metrics.png) |
| *Landing workspace with Video A/B inputs and prompt suggestions.* | *Ingested videos (`HTML in 100 Seconds` vs `Python in 100 Seconds`) and aligned `MetricsTable`.* |

| Hook Comparison (GFM Table) | Grounded Citations & Retrieval Trace |
| :---: | :---: |
| ![Hook Comparison](docs/assets/hook-comparison.png) | ![Retrieval Trace](docs/assets/retrieval-trace.png) |
| *`HOOK ANALYSIS` + `INTRO FILTER` badges with rendered GFM Markdown comparison table.* | *Expanded `Inspect retrieval trace` drawer (`6 chunks · 2561ms retrieval · 387ms TTFT`) with clickable chunk timestamps.* |

---

## Architecture

```
                    ┌───────────────────────────────────────────┐
                    │         Next.js 16.2.6 / React 19         │
                    │                 (Vercel)                  │
                    │  ┌───────────┐   ┌─────────────────────┐  │
                    │  │ Video A/B │   │ ChatPanel (SSE)     │  │
                    │  │ Cards +   │   │ • GFM Markdown      │  │
                    │  │ Metrics   │   │ • Clickable [A:ts]  │  │
                    │  │ Table     │   │ • Grounding badge   │  │
                    │  └───────────┘   │ • Retrieval trace   │  │
                    │                  └─────────────────────┘  │
                    └─────────────────────┬─────────────────────┘
                                          │ HTTPS / EventSource SSE
                    ┌─────────────────────▼─────────────────────┐
                    │        FastAPI (Python 3.11, Render)      │
                    │  /api/ingest  /api/chat  /api/threads/…   │
                    │                                           │
                    │  ┌─────────────────────────────────────┐  │
                    │  │ LangGraph StateGraph                │  │
                    │  │ classify → route → hybrid retrieve  │  │
                    │  │ → assemble → stream → verify        │  │
                    │  └─────────────────────────────────────┘  │
                    └──────────┬────────────────────┬───────────┘
                               │                    │
                               ▼                    ▼
                  ┌──────────────────────┐ ┌─────────────────────────┐
                  │ Neon Postgres        │ │ Groq API                │
                  │  + pgvector (HNSW)   │ │  openai/gpt-oss-120b    │
                  │  + tsvector (GIN)    │ │  openai/gpt-oss-20b     │
                  │                      │ │  whisper-large-v3       │
                  │ channels             │ └─────────────────────────┘
                  │ videos               │ ┌─────────────────────────┐
                  │ chunks (vec 384+FTS) │ │ Transcript Cascade      │
                  │ chat_messages        │ │ 1. YT Captions API      │
                  └──────────────────────┘ │ 2. Supadata /v1/trans…  │
                                           │ 3. yt-dlp + Whisper V3  │
                                           └─────────────────────────┘
```

---

## Tech Stack

| Layer | Choice | Details |
|---|---|---|
| Frontend (`apps/web`) | Next.js `16.2.6`, React `19`, TypeScript `5.6`, Tailwind CSS `3.4` | `react-markdown` (`10.1.0`) + `remark-gfm` (`4.0.1`), `lucide-react`, `next-themes`, native `EventSource` SSE |
| Backend (`apps/api`) | FastAPI `0.115.14`, `asyncpg` `0.29.0`, `sse-starlette` `2.4.1` | Python `3.11-slim` Docker container with `ffmpeg` and `libpq5` |
| Orchestration | LangGraph `0.2.76` (`StateGraph`) | Explicit `classify → retrieve_<class> → assemble` graph decoupled from token streaming |
| Embeddings | `fastembed` `0.4.2` (`BAAI/bge-small-en-v1.5`, 384-dim) | ONNX Runtime `1.19.2` pre-cached in Docker image (avoids PyTorch RAM overhead) |
| Database & Search | Neon Postgres + `pgvector` (HNSW) + `tsvector` (GIN) | Hybrid dense + lexical RRF search, relational video metrics, and persisted `chat_messages` |
| Inference | Groq (`groq` `0.13.1`) | `openai/gpt-oss-120b` (`max_completion_tokens=2048`), `openai/gpt-oss-20b` (`max_completion_tokens=256`), `whisper-large-v3` |
| External APIs | YouTube Data API v3, Supadata, `yt-dlp`, Apify | `youtube-transcript-api` `0.6.3`, Supadata `GET /v1/transcript`, `yt-dlp` `2025.12.8`, optional Apify residential proxy |
| Quality & CI | `pytest`, `ruff`, `tsc --noEmit`, GitHub Actions | Automated backend lint/unit tests and frontend typecheck on every push/PR to `main` |

---

## Core Pipeline Highlights

### 1. 3-Stage Transcript Fallback Cascade
`apps/api/app/services/transcripts.py` resolves captions with resilience against cloud IP blocking:
1. **`youtube-transcript-api` (`native_captions`):** fast, free caption fetch (with optional cookies or Apify residential proxy).
2. **Supadata universal transcript API (`GET https://api.supadata.ai/v1/transcript`):** uses `mode=auto` and `text=false` without a hardcoded language restriction so multilingual transcripts (e.g., Hindi Devanagari) succeed; serializes calls with `asyncio.Semaphore(1)`, retries HTTP `429` with backoff, and polls HTTP `202` async job IDs.
3. **`yt-dlp` (`ffmpeg`) + Groq `whisper-large-v3` (`whisper_fallback`):** downloads audio and transcribes with segment timestamps, bounded by a `24 MB` file size guard and `90s` timeout.

### 2. Query Routing & Hybrid RRF Retrieval
- **Classifier (`apps/api/app/agent/classifier.py`):** deterministic regex heuristics route clear queries immediately (handling causal comparisons vs. pure stat lookups and detecting explicit Video A/B references), falling back to `openai/gpt-oss-20b` when ambiguous.
- **Chunking (`apps/api/app/services/chunker.py`):** emits `intro_5s` (`0–5s`), `intro_15s` (`0–15s`), and sliding `body` chunks (`30s` windows with `5s` overlap / `25s` stride).
- **Hybrid RRF (`apps/api/app/agent/retrieval.py`):** fuses `pgvector` cosine distance rankings and Postgres `to_tsvector` / `websearch_to_tsquery` rankings via Reciprocal Rank Fusion (`1 / (60 + rank)`, `rrf_k=60`, `hybrid_candidate_multiplier=3`), running Video A and Video B queries concurrently via `asyncio.gather` for comparisons and scoping to one video for `single_video`.

### 3. SSE Streaming & Grounding Observability
`apps/api/app/routes/chat.py` emits typed SSE events (`metadata`, `token`, `grounding`, `done`, `error`):
- `apps/api/app/agent/grounding.py` verifies every emitted `[A:M:SS]` / `[B:M:SS]` tag post-stream against retrieved chunk intervals (within a ±2s tolerance) and video duration.
- `apps/web/components/ChatPanel.tsx` renders `query_class` and `retrieval_mode` badges, an emerald/amber `verified_citations/total_citations verified` pill, preprocessed `#cite-<A|B>-<seconds>` buttons (seeking an embedded iframe or opening `youtube.com/watch?v=...&t=...s`), and the collapsible **Inspect retrieval trace** drawer (`retrieval_ms`, `ttft_ms`, `invalid_tags`, and clickable chunk cards).

---

## Production Engineering & Trade-offs

- **Render 512 MB free-tier OOM hardening:** `/api/ingest` (`apps/api/app/routes/ingest.py`) processes Video A and Video B sequentially rather than concurrently so two pipelines don't peak RAM simultaneously; `BGEEmbedder` (`apps/api/app/embeddings.py`) caps `threads=1` and `batch_size=8` with `gc.collect()`; and `apps/api/Dockerfile` sets `MALLOC_ARENA_MAX=2`, `OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, and `TOKENIZERS_PARALLELISM=false`.
- **Groq model migration & SDK compatibility:** migrated chat streaming and fallback classification to `openai/gpt-oss-120b` and `openai/gpt-oss-20b`, passing `max_completion_tokens` and `reasoning_effort: "low"` via `extra_body` for compatibility with `groq==0.13.1` without starving output tokens on reasoning.
- **Frontend layout & Markdown reliability:** replaced the fixed-pixel `MetricsTable` grid that clipped in narrow sidebars with a responsive `tabular-nums` grid (`minmax(...)` + abbreviated `K%` deltas), expanded the desktop sidebar (`md:w-[30%] md:min-w-[360px] md:max-w-[440px]`), and upgraded `ChatPanel` to `react-markdown` + `remark-gfm` while keeping inline timestamp pills interactive.

---

## Environment Variables & Local Setup

### Backend (`apps/api/.env`)

| Variable | Required | Default / Example | Purpose |
|---|---|---|---|
| `DATABASE_URL` | Yes | `postgresql://user:pass@host/db?sslmode=require` | Neon Postgres connection string |
| `GROQ_API_KEY` | Yes | `gsk_example_key` | Groq API key for LLM & Whisper |
| `CORS_ORIGINS` | No | `http://localhost:3000` | Comma-separated allowed frontend origins |
| `SUPADATA_API_KEY` | No | `sd_example_key` | Supadata transcript API key |
| `YOUTUBE_API_KEY` | No | `AIza_example_key` | YouTube Data API v3 key (primary metadata fetch) |
| `APIFY_API_TOKEN` | No | `apify_api_example` | Optional Apify residential proxy for `youtube-transcript-api` |
| `YT_COOKIES_BROWSER` | No | `chrome` | Local `yt-dlp` browser cookie source |
| `YT_COOKIES_FILE` | No | `/path/to/cookies.txt` | Path to Netscape `cookies.txt` |
| `YT_COOKIES_B64` | No | `<base64>` | Base64-encoded `cookies.txt` for container deploys |
| `GROQ_LLM_MODEL` | No | `openai/gpt-oss-120b` | Chat streaming model |
| `GROQ_CLASSIFIER_MODEL` | No | `openai/gpt-oss-20b` | Fallback query classifier model |
| `GROQ_WHISPER_MODEL` | No | `whisper-large-v3` | Audio transcription fallback model |

### Frontend (`apps/web/.env.local`)

| Variable | Required | Default / Example | Purpose |
|---|---|---|---|
| `NEXT_PUBLIC_API_URL` | Yes | `http://127.0.0.1:8000` | FastAPI origin used by `EventSource` and API calls |
| `API_BASE_URL` | No | `http://127.0.0.1:8000` | Next.js rewrite target in `next.config.js` |

### Local Development

**Prerequisites:** Node 20+, Python 3.11–3.12, Neon Postgres (`DATABASE_URL`), and `GROQ_API_KEY`.

```bash
git clone https://github.com/bhoomiguptaaa/CreatorJoy.git
cd CreatorJoy

# 1. Install frontend dependencies
npm --prefix apps/web install

# 2. Set up Python backend
cd apps/api
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Populate DATABASE_URL and GROQ_API_KEY (and optional YOUTUBE_API_KEY / SUPADATA_API_KEY)

# 3. Apply database migrations
psql "$DATABASE_URL" -f migrations/001_initial.sql
psql "$DATABASE_URL" -f migrations/002_chat.sql
psql "$DATABASE_URL" -f migrations/003_hybrid_search.sql

# Optional: run the GIN full-text index SQL directly on Neon
# CREATE INDEX IF NOT EXISTS idx_chunks_text_tsv_gin ON chunks USING gin (to_tsvector('english', text));

# 4. Run FastAPI (port 8000)
uvicorn app.main:app --reload

# 5. Run Next.js (new terminal, from repo root)
cp apps/web/.env.example apps/web/.env.local
npm --prefix apps/web run dev
```

---

## Verification & Evaluation

### Split-Locked 160-Query Retrieval & Router Benchmark (`apps/api/eval/`)
Evaluated offline via `apps/api/eval/run_eval.py` (`apps/api/eval/reports/latest.json`) using `BAAI/bge-small-en-v1.5` across **20 real captioned YouTube videos** (10 disjoint pairs, `378` indexed chunks) grouped by video/pair into `train` (8 videos / 64 queries), `dev` (6 videos / 48 queries), and held-out `test` (6 videos / 48 queries, protected by `apps/api/eval/splits/test_ids.lock` SHA-256 verification and `--tune` leakage guards):

| Metric | Naive Dense | Routed Dense | Routed Hybrid RRF |
|---|---:|---:|---:|
| Recall@3 | 0.4069 | 0.5875 | **0.5903** |
| Recall@5 | 0.4764 | **0.7181** | 0.7132 |
| Recall@10 | 0.5639 | **0.7910** | 0.7861 |
| MRR | 0.4915 | 0.6717 | **0.6819** |
| nDCG@5 | 0.4319 | 0.6371 | **0.6443** |
| nDCG@10 | 0.4643 | 0.6667 | **0.6715** |
| Stats Zero-Vector Bypass | 0.0% | 100.0% | **100.0%** |
| Single-Video Scoping Precision | 25.0% | 22.5% | **77.5%** |
| Grounding Verifier (valid rate / adversarial caught) | — | — | **1.0 / 2 of 2 caught** |

- **Offline heuristic router baseline:** accuracy `0.8562`, macro-F1 `0.8550`, heuristic coverage `0.7125` (without the production `openai/gpt-oss-20b` LLM fallback).
- **Dev → Test generalization delta (`Routed Hybrid RRF`):** `Recall@5` `-0.0532` (`0.6736` → `0.6204`), `MRR` `-0.0852` (`0.6906` → `0.6054`), `nDCG@10` `-0.1007` (`0.6728` → `0.5721`).
- **Recall@5/10 vs. precision trade-off:** `Routed Hybrid RRF` trails `Routed Dense` slightly on `Recall@5` (`-0.0049`) and `Recall@10` (`-0.0049`) on paraphrased `single_video` queries, while boosting early-rank precision (`Recall@3`, `MRR`, `nDCG@5/10`) and jumping single-video scoping precision from `22.5%` to `77.5%`.

### Checks & CI (`.github/workflows/ci.yml`)

```bash
# Backend lint & unit tests (47 tests, no live DB/Groq required)
ruff check apps/api/app apps/api/tests apps/api/eval
PYTHONPATH=apps/api DATABASE_URL=postgresql://test:test@localhost:5432/creatorjoy_test GROQ_API_KEY=gsk_test pytest -v apps/api/tests

# Split-locked retrieval benchmark (use --tune --split dev during tuning)
PYTHONPATH=apps/api python apps/api/eval/run_eval.py --split all

# Frontend TypeScript check & production build
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
```

Verified locally: `47 passed` (`pytest`), `ruff check` passed with 0 issues, `tsc --noEmit` exited `0`, and `next build` succeeded.

---

## API Reference

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/ingest` | `POST` | `{url_a, url_b}` → ingests both videos sequentially, returns cached or fresh metadata |
| `/api/videos/{video_id}` | `GET` | Fetch cached video metadata |
| `/api/chat` | `GET` (SSE) | `?thread_id&video_a_id&video_b_id&question` → streams `metadata`, `token`, `grounding`, `done`, and `error` events |
| `/api/threads/{thread_id}` | `GET` | Restore persisted chat history from `chat_messages` |
| `/healthz` | `GET` | Liveness check (`{"status": "ok"}`) |

---

## Known Limitations

- **Render free-tier cold start & RAM ceiling:** the backend can take ~50s to wake after inactivity and runs within a 512 MB RAM ceiling.
- **External transcript API quotas:** when YouTube blocks datacenter IPs, ingestion relies on Supadata free-tier rate limits and quota.
- **Whisper fallback limits:** audio fallback is capped at 24 MB and a 90s timeout.
- **Placeholder Export Report button:** `Export Report` in the navbar currently displays a placeholder `alert()` (`apps/web/app/page.tsx`).
