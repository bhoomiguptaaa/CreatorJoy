"""Class-specific hybrid retrieval strategies (pgvector + Postgres FTS RRF).

Each function returns the chunks and structured video metadata injected into
the prompt for a given query class:

  engagement_stats  →  structured videos rows only (0 vector calls)
  hook              →  deterministic metadata filter on intro_5s / intro_15s
  comparison        →  concurrent hybrid RRF top-k per video (balanced A + B)
  single_video      →  hybrid RRF top-k scoped to target video when named
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from typing import Literal

import asyncpg

from app.agent.classifier import detect_target_video
from app.agent.grounding import extract_time_window_seconds
from app.agent.state import ChunkRow, VideoMeta
from app.config import settings
from app.embeddings import Embedder

VideoLabel = Literal["A", "B"]

_DESCRIPTION_CHAR_CAP = 800


# ─── Pure-Python RRF helper (shared with tests and offline eval harness) ──


def reciprocal_rank_fusion(
    dense_ids: Sequence[str],
    lexical_ids: Sequence[str],
    *,
    k: int = 60,
    top_n: int | None = None,
) -> list[tuple[str, float]]:
    """Fuse two ranked ID lists via Reciprocal Rank Fusion: sum(1 / (k + rank))."""
    scores: dict[str, float] = defaultdict(float)
    for rank, doc_id in enumerate(dense_ids, start=1):
        scores[doc_id] += 1.0 / (k + rank)
    for rank, doc_id in enumerate(lexical_ids, start=1):
        scores[doc_id] += 1.0 / (k + rank)

    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:top_n] if top_n is not None else ranked


# ─── Video metadata ───────────────────────────────────────────────────────


async def fetch_video_meta(
    pool: asyncpg.Pool, video_id: str, label: VideoLabel
) -> VideoMeta:
    row = await pool.fetchrow(
        """
        SELECT video_id, title, channel_name, follower_count,
               view_count, like_count, comment_count, engagement_rate,
               duration_seconds, upload_date, description, tags
        FROM videos WHERE video_id = $1
        """,
        video_id,
    )
    if not row:
        raise ValueError(f"video not found: {video_id}")

    desc = row["description"] or ""
    if len(desc) > _DESCRIPTION_CHAR_CAP:
        desc = desc[:_DESCRIPTION_CHAR_CAP].rstrip() + "…"

    return VideoMeta(
        video_id=row["video_id"],
        video_label=label,
        title=row["title"],
        channel_name=row["channel_name"],
        follower_count=row["follower_count"],
        view_count=row["view_count"],
        like_count=row["like_count"],
        comment_count=row["comment_count"],
        engagement_rate=float(row["engagement_rate"]),
        duration_seconds=row["duration_seconds"],
        upload_date=row["upload_date"].isoformat() if row["upload_date"] else None,
        description=desc or None,
        tags=list(row["tags"]) if row["tags"] else None,
    )


def _row_to_chunk(row: asyncpg.Record, label: VideoLabel) -> ChunkRow:
    return ChunkRow(
        chunk_id=str(row["chunk_id"]),
        video_id=row["video_id"],
        video_label=label,
        text=row["text"],
        start_time=float(row["start_time"]),
        end_time=float(row["end_time"]),
        chunk_type=row["chunk_type"],
    )


# ─── Postgres Hybrid Search (pgvector cosine + tsvector FTS + RRF) ────────

_HYBRID_RRF_SQL = """
WITH dense AS (
    SELECT
        chunk_id,
        ROW_NUMBER() OVER (ORDER BY embedding <=> $2::vector) AS dense_rank
    FROM chunks
    WHERE video_id = ANY($1::text[])
      AND chunk_type = 'body'
    ORDER BY embedding <=> $2::vector
    LIMIT $4
),
lexical AS (
    SELECT
        chunk_id,
        ROW_NUMBER() OVER (
            ORDER BY ts_rank_cd(
                to_tsvector('english', text),
                websearch_to_tsquery('english', $3)
            ) DESC
        ) AS lexical_rank
    FROM chunks
    WHERE video_id = ANY($1::text[])
      AND chunk_type = 'body'
      AND to_tsvector('english', text) @@ websearch_to_tsquery('english', $3)
    ORDER BY lexical_rank
    LIMIT $4
),
fused AS (
    SELECT
        COALESCE(d.chunk_id, l.chunk_id) AS chunk_id,
        COALESCE(1.0 / ($5 + d.dense_rank), 0.0)
          + COALESCE(1.0 / ($5 + l.lexical_rank), 0.0) AS rrf_score
    FROM dense d
    FULL OUTER JOIN lexical l ON d.chunk_id = l.chunk_id
)
SELECT c.chunk_id, c.video_id, c.text, c.start_time, c.end_time, c.chunk_type, f.rrf_score
FROM fused f
JOIN chunks c ON c.chunk_id = f.chunk_id
ORDER BY f.rrf_score DESC, c.start_time ASC
LIMIT $6
"""


async def _hybrid_search_chunks(
    pool: asyncpg.Pool,
    *,
    video_ids: list[str],
    embedding: list[float],
    question: str,
    top_k: int,
) -> list[asyncpg.Record]:
    candidate_limit = max(top_k * settings.hybrid_candidate_multiplier, top_k)
    return await pool.fetch(
        _HYBRID_RRF_SQL,
        video_ids,
        embedding,
        question,
        candidate_limit,
        settings.rrf_k,
        top_k,
    )


# ─── Strategy 1: engagement_stats ─────────────────────────────────────────


async def retrieve_engagement_stats(
    pool: asyncpg.Pool,
    *,
    video_a_id: str,
    video_b_id: str,
) -> tuple[list[ChunkRow], VideoMeta, VideoMeta]:
    a, b = await asyncio.gather(
        fetch_video_meta(pool, video_a_id, "A"),
        fetch_video_meta(pool, video_b_id, "B"),
    )
    return [], a, b


# ─── Strategy 2: hook ─────────────────────────────────────────────────────


async def retrieve_hooks(
    pool: asyncpg.Pool,
    *,
    video_a_id: str,
    video_b_id: str,
    question: str | None = None,
) -> tuple[list[ChunkRow], VideoMeta, VideoMeta]:
    rows, a, b = await asyncio.gather(
        pool.fetch(
            """
            SELECT chunk_id, video_id, text, start_time, end_time, chunk_type
            FROM chunks
            WHERE video_id = ANY($1::text[])
              AND chunk_type IN ('intro_5s', 'intro_15s')
            ORDER BY video_id, chunk_type, start_time
            """,
            [video_a_id, video_b_id],
        ),
        fetch_video_meta(pool, video_a_id, "A"),
        fetch_video_meta(pool, video_b_id, "B"),
    )
    chunks: list[ChunkRow] = []
    for row in rows:
        label: VideoLabel = "A" if row["video_id"] == video_a_id else "B"
        chunks.append(_row_to_chunk(row, label))

    window = extract_time_window_seconds(question) if question else None
    if window is not None and chunks:
        min_sec, max_sec = window
        filtered: list[ChunkRow] = []
        for lbl in ("A", "B"):
            vid_chunks = [c for c in chunks if c["video_label"] == lbl]
            if not vid_chunks:
                continue
            strict = [
                c
                for c in vid_chunks
                if c["start_time"] >= (min_sec - 0.5) and c["end_time"] <= (max_sec + 0.5)
            ]
            overlapping = [
                c
                for c in vid_chunks
                if c["start_time"] < max_sec and c["end_time"] > min_sec
            ]
            filtered.extend(strict or overlapping or vid_chunks)
        chunks = filtered

    return chunks, a, b


# ─── Strategy 3: comparison ──────────────────────────────────────────────


async def retrieve_comparison(
    pool: asyncpg.Pool,
    embedder: Embedder,
    *,
    question: str,
    video_a_id: str,
    video_b_id: str,
) -> tuple[list[ChunkRow], VideoMeta, VideoMeta]:
    embedding = embedder.embed_one(question)
    k = settings.retrieval_top_k_per_video

    rows_a, rows_b, a, b = await asyncio.gather(
        _hybrid_search_chunks(
            pool, video_ids=[video_a_id], embedding=embedding, question=question, top_k=k
        ),
        _hybrid_search_chunks(
            pool, video_ids=[video_b_id], embedding=embedding, question=question, top_k=k
        ),
        fetch_video_meta(pool, video_a_id, "A"),
        fetch_video_meta(pool, video_b_id, "B"),
    )

    chunks: list[ChunkRow] = []
    chunks.extend(_row_to_chunk(r, "A") for r in rows_a)
    chunks.extend(_row_to_chunk(r, "B") for r in rows_b)

    return chunks, a, b


# ─── Strategy 4: single_video (default) ──────────────────────────────────


async def retrieve_single(
    pool: asyncpg.Pool,
    embedder: Embedder,
    *,
    question: str,
    video_a_id: str,
    video_b_id: str,
) -> tuple[list[ChunkRow], VideoMeta, VideoMeta]:
    embedding = embedder.embed_one(question)
    k = settings.retrieval_top_k_single

    target = detect_target_video(question)
    if target == "A":
        scoped_ids = [video_a_id]
    elif target == "B":
        scoped_ids = [video_b_id]
    else:
        scoped_ids = [video_a_id, video_b_id]

    rows, a, b = await asyncio.gather(
        _hybrid_search_chunks(
            pool, video_ids=scoped_ids, embedding=embedding, question=question, top_k=k
        ),
        fetch_video_meta(pool, video_a_id, "A"),
        fetch_video_meta(pool, video_b_id, "B"),
    )

    chunks: list[ChunkRow] = []
    for r in rows:
        label: VideoLabel = "A" if r["video_id"] == video_a_id else "B"
        chunks.append(_row_to_chunk(r, label))

    return chunks, a, b
