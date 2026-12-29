# CreatorJoy RAG

[![CI](https://github.com/bhoomiguptaaa/CreatorJoy/actions/workflows/ci.yml/badge.svg)](https://github.com/bhoomiguptaaa/CreatorJoy/actions/workflows/ci.yml)

> **Paste two YouTube URLs. Ask why one outperformed the other.**

A full-stack RAG system that ingests YouTube videos, indexes timestamp-aware transcript chunks in Postgres (`pgvector` + `tsvector`), routes queries through a LangGraph `StateGraph`, verifies inline timestamp citations against retrieved bounds, and streams grounded analysis with clickable video-seek badges.

---

## What It Does

- **Ingest two YouTube URLs in one step** — pulls channel/video metadata, transcripts, and engagement rates, generates 384-dim `BAAI/bge-small-en-v1.5` embeddings locally via ONNX (`fastembed`), and caches results in Neon Postgres.
- **Query-routed hybrid retrieval** across four query shapes:
  - *Hook analysis* — `"Compare the hooks in the first 5 seconds."` → deterministic metadata filter on `intro_5s` / `intro_15s`.
  - *Engagement stats* — `"What's the engagement rate of each?"` → structured SQL stats only (zero vector calls).
  - *Comparison* — `"Why did Video A outperform Video B?"` → concurrent Hybrid RRF (`pgvector` + `tsvector`) top-k from each video.
  - *Single-video* — `"What sponsor did Video A mention?"` → Hybrid RRF scoped directly to the referenced video.
- **Citation-verified streaming & retrieval trace** — streams inline `[A:0:32]` clickable seek badges via SSE, then runs post-generation timestamp grounding verification and renders a collapsible retrieval trace with `retrieval_ms` and `TTFT`.
- **Pair-scoped conversation memory** — persists turns in Postgres `chat_messages` keyed by a deterministic `thread_id` per video pair.

---

## Architecture

```
                    ┌──────────────────────────────────────────┐
                    │         Next.js 16 / React 19 (Vercel)   │
                    │  ┌──────────┐   ┌────────────────────┐   │
                    │  │ Video A  │   │ Chat Panel (SSE)   │   │
                    │  │  Card    │   │ • Clickable [A:ts] │   │
                    │  ├──────────┤   │ • Grounding badge  │   │
                    │  │ Video B  │   │ • Retrieval trace  │   │
                    │  │  Card    │   └────────────────────┘   │
                    │  └──────────┘                            │
                    └────────────────────┬─────────────────────┘
                                         │ HTTPS / SSE
                    ┌────────────────────▼─────────────────────┐
                    │             FastAPI (Render)             │
                    │  /api/ingest  /api/chat  /api/threads/…  │
                    │                                          │
                    │  ┌────────────────────────────────────┐  │
                    │  │ LangGraph StateGraph               │  │
                    │  │ classify → route → hybrid retrieve │  │
                    │  │ → assemble → stream → verify       │  │
                    │  └────────────────────────────────────┘  │
                    └──────────┬────────────────────┬──────────┘
                               │                    │
                               ▼                    ▼
                  ┌──────────────────────┐ ┌─────────────────────┐
                  │ Neon Postgres        │ │ Groq API            │
                  │  + pgvector (HNSW)   │ │  GPT-OSS 120B      │
                  │  + tsvector (GIN)    │ │  Whisper Large V3   │
                  │                      │ └─────────────────────┘
                  │ videos               │
                  │ chunks (vec 384+FTS) │ ┌─────────────────────┐
                  │ channels             │ │ Transcript Cascade  │
                  │ chat_messages        │ │ 1. YT Captions API  │
                  └──────────────────────┘ │ 2. Supadata API     │
                                           │ 3. yt-dlp + Whisper │
                                           └─────────────────────┘
```

---

## Evaluation Benchmark (40-Query Suite)

Evaluated offline using the production `BAAI/bge-small-en-v1.5` embedding model (`fastembed`), real timestamp chunker, heuristic router, target-video detector, Reciprocal Rank Fusion (`k=60`), and grounding verifier (`apps/api/eval/run_eval.py`, 10 queries per class):

| Metric | Naive Dense Top-K | Routed Dense | CreatorJoy Hybrid RRF |
|---|---:|---:|---:|
| Hook Dual-Intro Recall (0–15s) | 0.0% | 100.0% | **100.0%** |
| Engagement Stats Zero-Vector Bypass | 0.0% | 100.0% | **100.0%** |
| Comparison A/B Context Balance | 100.0% | 100.0% | **100.0%** |
| Single-Video Target Scoping Precision | 0.0% | 0.0% | **100.0%** |
| Single-Video Entity Top-1 Recall | 50.0% | 50.0% | **80.0%** |
| Single-Video Entity Top-K Recall | 100.0% | 100.0% | **100.0%** |
| Query Router Accuracy (40 queries) | — | 100.0% | **100.0%** |
| Adversarial Citation Verification (swapped / OOB) | — | — | **2 / 2 caught (100%)** |

Reproduce locally:

```bash
PYTHONPATH=apps/api python apps/api/eval/run_eval.py
```

---

## Tech Stack

| Layer | Choice | Rationale |
|---|---|---|
| Frontend | Next.js 16 (App Router) + React 19 + Tailwind CSS | Direct EventSource SSE consumption, clickable timestamp seek badges, dark/light theme |
| Backend | FastAPI + `asyncpg` + `sse-starlette` | Async-native ingestion, concurrent DB queries (`asyncio.gather`), token-level SSE |
| Orchestration | LangGraph `StateGraph` | Explicit routing graph (`classify → retrieve_<class> → assemble`) decoupled from token streaming |
| Embeddings | `BAAI/bge-small-en-v1.5` via `fastembed` (384d, ONNX) | Local ONNX runtime (~80 MB RAM vs ~450 MB for PyTorch), zero embedding API cost |
| Database & Search | Neon Postgres + `pgvector` (HNSW) + `tsvector` (GIN) | Single database for hybrid RRF search, relational video stats, and persisted chat history |
| Inference | Groq GPT-OSS 120B (`openai/gpt-oss-120b`) | Low-latency streaming TTFT; deterministic `temperature=0` fallback classifier |
| Metadata | YouTube Data API v3 → `yt-dlp` fallback | Official API primary (10K free units/day), `yt-dlp` client chain fallback |
| Transcripts | `youtube-transcript-api` → Supadata API → `yt-dlp` + Groq Whisper V3 | Free native captions first, cloud-safe transcript API second, audio transcription last |
| Quality & CI | `pytest` (36 unit tests), `ruff`, `tsc --noEmit`, GitHub Actions | Automated lint, backend unit tests, and frontend typechecking on every push/PR |

---

## Key Engineering Decisions

### 1. Timestamp-Aware Chunking with Deterministic Intro Chunks
`apps/api/app/services/chunker.py` preserves temporal structure by emitting three chunk types per video:
- `intro_5s` (`0–5s`) — literal opening hook
- `intro_15s` (`0–15s`) — extended hook setup
- `body` — `30s` sliding windows with `5s` overlap (`25s` stride)

Hook queries bypass semantic search entirely and filter `WHERE chunk_type IN ('intro_5s', 'intro_15s')`.

### 2. Hybrid Search (Dense + Lexical RRF) & Query-Class Routing
`apps/api/app/agent/classifier.py` uses deterministic heuristics first (distinguishing causal comparisons like *"Why did Video A get more views?"* from pure metric lookups like *"Compare follower counts"*) with a Groq fallback for ambiguous queries.

`apps/api/app/agent/retrieval.py` fuses `pgvector` cosine rankings and Postgres `to_tsvector` / `websearch_to_tsquery` lexical rankings via Reciprocal Rank Fusion (`1 / (60 + rank)`), executes comparison branches concurrently with `asyncio.gather`, and scopes single-video queries to `video_a_id` or `video_b_id` when named.

### 3. Engagement Metrics as Structured Context
Views, likes, comments, follower counts, engagement rate, description, and tags are injected verbatim as JSON blocks from the `videos` table — never embedded as transcript chunks.

### 4. Post-Generation Citation Grounding & Trace Telemetry
`apps/api/app/agent/grounding.py` parses every emitted `[A:M:SS]` / `[B:M:SS]` tag after streaming completes and checks each timestamp against the retrieved chunk intervals (within a ±2s tolerance) and video duration. `/api/chat` emits `metadata` and `grounding` SSE events containing `retrieval_mode`, `retrieval_ms`, `ttft_ms`, `grounding_rate`, and any flagged unverified tags, rendered inside a collapsible **Retrieval trace** drawer in `ChatMessage.tsx`.

---

## Running Locally

**Prerequisites:** Node 20+, Python 3.11–3.12, Neon Postgres URL (`DATABASE_URL`), and Groq API key (`GROQ_API_KEY`).

```bash
git clone https://github.com/bhoomiguptaaa/CreatorJoy.git
cd CreatorJoy

# 1. Frontend dependencies
npm install

# 2. Backend setup
cd apps/api
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set DATABASE_URL and GROQ_API_KEY (optional: YOUTUBE_API_KEY, SUPADATA_API_KEY)

# 3. Apply Postgres migrations
psql "$DATABASE_URL" -f migrations/001_initial.sql
psql "$DATABASE_URL" -f migrations/002_chat.sql
psql "$DATABASE_URL" -f migrations/003_hybrid_search.sql

# 4. Start FastAPI on port 8000
uvicorn app.main:app --reload

# 5. Start Next.js (new terminal)
cd apps/web
cp .env.example .env.local
# Set NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
npm run dev
```

Open [http://localhost:3000](http://localhost:3000).

### Running Tests, Lint & Typecheck

```bash
# Backend lint + unit tests (no live DB or Groq key required)
ruff check apps/api/app/agent apps/api/app/routes/chat.py apps/api/app/config.py apps/api/tests apps/api/eval
PYTHONPATH=apps/api pytest -v apps/api/tests

# Frontend TypeScript check
npm --workspace apps/web run typecheck
```

---

## API Reference

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/ingest` | `POST` | `{url_a, url_b}` → ingests both videos, returns cached/fresh metadata |
| `/api/videos/{video_id}` | `GET` | Fetch cached video metadata |
| `/api/chat` | `GET` (SSE) | `?thread_id&video_a_id&video_b_id&question` → streams `metadata`, `token`, `grounding`, and `done` events |
| `/api/threads/{thread_id}` | `GET` | Restore persisted chat history from `chat_messages` |
| `/healthz` | `GET` | Liveness check |

---

## Cost Estimate (1,000 Creators / Day)

*Assumptions: 2 videos (~30 min avg) per creator, 5 chat turns per session, 30% cache hit rate on repeat videos.*

| Component | Per Creator | At 1K / Day |
|---|---|---|
| Transcripts (native captions + Supadata / ~10% Whisper fallback) | ~$0.002 | ~$2 |
| Embeddings (`BAAI/bge-small-en-v1.5` local ONNX) | $0 | $0 |
| LLM inference (Groq GPT-OSS 120B, 5 turns) | ~$0.011 | ~$11 |
| Postgres (`pgvector` + FTS on Neon) | $0 | $0 |
| **Total** | **~$0.013** | **~$13 / day** |
