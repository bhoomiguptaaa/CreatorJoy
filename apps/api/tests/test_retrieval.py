"""Unit tests for Reciprocal Rank Fusion and routed retrieval strategies."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.agent.retrieval import (
    reciprocal_rank_fusion,
    retrieve_comparison,
    retrieve_engagement_stats,
    retrieve_hooks,
    retrieve_single,
)


class _FakeEmbedder:
    def embed_one(self, text: str) -> list[float]:
        return [0.1] * 384


class _FakePool:
    def __init__(self, chunk_rows: list[dict[str, Any]] | None = None) -> None:
        self.chunk_rows = chunk_rows or []
        self.fetch_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.fetchrow_calls: list[tuple[str, tuple[Any, ...]]] = []

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.fetch_calls.append((sql, args))
        video_ids = set(args[0]) if args and isinstance(args[0], list) else set()
        if not video_ids:
            return self.chunk_rows
        return [r for r in self.chunk_rows if r["video_id"] in video_ids]

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any]:
        self.fetchrow_calls.append((sql, args))
        video_id = args[0]
        return {
            "video_id": video_id,
            "title": f"Title for {video_id}",
            "channel_name": "CreatorLab",
            "follower_count": 120_000,
            "view_count": 50_000,
            "like_count": 3_000,
            "comment_count": 200,
            "engagement_rate": 6.4,
            "duration_seconds": 600,
            "upload_date": date(2026, 5, 1),
            "description": "Video description",
            "tags": ["youtube", "hooks"],
        }


def test_reciprocal_rank_fusion_boosts_shared_documents() -> None:
    dense = ["c1", "c2", "c3"]
    lexical = ["c3", "c4", "c1"]

    fused = reciprocal_rank_fusion(dense, lexical, k=60)
    ids = [doc_id for doc_id, _ in fused]

    assert set(ids[:2]) == {"c1", "c3"}
    assert ids[2:] == ["c2", "c4"] or ids[2:] == ["c4", "c2"]


def test_reciprocal_rank_fusion_respects_top_n() -> None:
    fused = reciprocal_rank_fusion(["a", "b", "c"], ["d", "e"], k=60, top_n=2)
    assert len(fused) == 2


async def test_retrieve_engagement_stats_skips_chunk_queries() -> None:
    pool = _FakePool()
    chunks, meta_a, meta_b = await retrieve_engagement_stats(
        pool,  # type: ignore[arg-type]
        video_a_id="aaaaaaaaaaa",
        video_b_id="bbbbbbbbbbb",
    )
    assert chunks == []
    assert len(pool.fetch_calls) == 0
    assert meta_a["video_label"] == "A"
    assert meta_b["video_label"] == "B"


async def test_retrieve_hooks_filters_intro_chunk_types() -> None:
    rows = [
        {
            "chunk_id": "1",
            "video_id": "aaaaaaaaaaa",
            "text": "Hook A",
            "start_time": 0.0,
            "end_time": 5.0,
            "chunk_type": "intro_5s",
        },
        {
            "chunk_id": "2",
            "video_id": "bbbbbbbbbbb",
            "text": "Hook B",
            "start_time": 0.0,
            "end_time": 5.0,
            "chunk_type": "intro_5s",
        },
    ]
    pool = _FakePool(rows)
    chunks, _, _ = await retrieve_hooks(
        pool,  # type: ignore[arg-type]
        video_a_id="aaaaaaaaaaa",
        video_b_id="bbbbbbbbbbb",
    )
    assert len(chunks) == 2
    assert {c["video_label"] for c in chunks} == {"A", "B"}
    assert "intro_5s" in pool.fetch_calls[0][0]


async def test_retrieve_hooks_respects_requested_time_window() -> None:
    rows = [
        {
            "chunk_id": "a5",
            "video_id": "aaaaaaaaaaa",
            "text": "First 5s hook A",
            "start_time": 0.0,
            "end_time": 5.0,
            "chunk_type": "intro_5s",
        },
        {
            "chunk_id": "a15",
            "video_id": "aaaaaaaaaaa",
            "text": "Extended 15s intro A",
            "start_time": 0.0,
            "end_time": 15.0,
            "chunk_type": "intro_15s",
        },
        {
            "chunk_id": "b15",
            "video_id": "bbbbbbbbbbb",
            "text": "Only 15s intro B",
            "start_time": 0.0,
            "end_time": 15.0,
            "chunk_type": "intro_15s",
        },
    ]
    pool = _FakePool(rows)
    chunks, _, _ = await retrieve_hooks(
        pool,  # type: ignore[arg-type]
        video_a_id="aaaaaaaaaaa",
        video_b_id="bbbbbbbbbbb",
        question="Compare hooks in the first 5 seconds",
    )
    # Video A keeps strictly intro_5s (excluding intro_15s), Video B falls back to overlapping intro_15s
    assert [c["chunk_id"] for c in chunks] == ["a5", "b15"]


async def test_retrieve_comparison_runs_balanced_hybrid_queries() -> None:
    rows = [
        {
            "chunk_id": "a1",
            "video_id": "aaaaaaaaaaa",
            "text": "Chunk A",
            "start_time": 30.0,
            "end_time": 60.0,
            "chunk_type": "body",
        },
        {
            "chunk_id": "b1",
            "video_id": "bbbbbbbbbbb",
            "text": "Chunk B",
            "start_time": 30.0,
            "end_time": 60.0,
            "chunk_type": "body",
        },
    ]
    pool = _FakePool(rows)
    chunks, _, _ = await retrieve_comparison(
        pool,  # type: ignore[arg-type]
        _FakeEmbedder(),  # type: ignore[arg-type]
        question="Why did Video A outperform Video B?",
        video_a_id="aaaaaaaaaaa",
        video_b_id="bbbbbbbbbbb",
    )
    assert [c["video_label"] for c in chunks] == ["A", "B"]
    assert len(pool.fetch_calls) == 2
    assert pool.fetch_calls[0][1][0] == ["aaaaaaaaaaa"]
    assert pool.fetch_calls[1][1][0] == ["bbbbbbbbbbb"]


async def test_retrieve_single_scopes_to_named_video() -> None:
    rows = [
        {
            "chunk_id": "a1",
            "video_id": "aaaaaaaaaaa",
            "text": "Sponsor Notion mentioned",
            "start_time": 60.0,
            "end_time": 90.0,
            "chunk_type": "body",
        },
        {
            "chunk_id": "b1",
            "video_id": "bbbbbbbbbbb",
            "text": "Unrelated video B text",
            "start_time": 60.0,
            "end_time": 90.0,
            "chunk_type": "body",
        },
    ]
    pool = _FakePool(rows)
    chunks, _, _ = await retrieve_single(
        pool,  # type: ignore[arg-type]
        _FakeEmbedder(),  # type: ignore[arg-type]
        question="What did Video A say about Notion?",
        video_a_id="aaaaaaaaaaa",
        video_b_id="bbbbbbbbbbb",
    )
    assert len(chunks) == 1
    assert chunks[0]["video_label"] == "A"
    assert pool.fetch_calls[0][1][0] == ["aaaaaaaaaaa"]
