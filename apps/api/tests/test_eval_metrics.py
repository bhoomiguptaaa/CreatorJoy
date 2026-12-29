"""Unit tests for IR evaluation metrics, split-leakage checks, and test lock guards."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from eval.metrics import (
    SplitLeakageError,
    SplitLockError,
    mrr,
    ndcg_at_k,
    recall_at_k,
    router_classification_report,
    verify_no_split_leakage,
    verify_test_lock,
    write_test_lock,
)
from eval.run_eval import MANIFEST_PATH, QUERIES_PATH, TEST_LOCK_PATH, run_benchmark


def test_recall_at_k_handles_dedup_and_bounds() -> None:
    rels = {"c1": 3, "c2": 1}
    assert recall_at_k(["c1", "c1", "c3", "c2"], rels, 3) == 0.5
    assert recall_at_k(["c1", "c1", "c3", "c2"], rels, 5) == 1.0
    assert recall_at_k(["c3", "c4"], rels, 10) == 0.0
    assert recall_at_k(["c1"], rels, 0) == 0.0
    assert recall_at_k(["c1"], {}, 5) == 0.0


def test_mrr_returns_first_relevant_reciprocal_rank() -> None:
    rels = {"c3": 2, "c5": 1}
    assert mrr(["c3", "c5"], rels) == 1.0
    assert mrr(["c1", "c2", "c3", "c5"], rels) == pytest.approx(1.0 / 3.0)
    assert mrr(["c1", "c2"], rels) == 0.0


def test_ndcg_at_k_graded_relevance() -> None:
    rels = {"c1": 3, "c2": 2, "c3": 1}
    # Ideal order gets 1.0
    assert ndcg_at_k(["c1", "c2", "c3"], rels, 5) == pytest.approx(1.0)

    # Reversed order is penalized against ideal DCG
    dcg = (2**1 - 1) / math.log2(2) + (2**2 - 1) / math.log2(3) + (2**3 - 1) / math.log2(4)
    idcg = (2**3 - 1) / math.log2(2) + (2**2 - 1) / math.log2(3) + (2**1 - 1) / math.log2(4)
    assert ndcg_at_k(["c3", "c2", "c1"], rels, 5) == pytest.approx(dcg / idcg)
    assert ndcg_at_k(["other"], rels, 5) == 0.0


def test_router_classification_report_computes_macro_f1_and_confusion() -> None:
    labels = ["hook", "engagement_stats", "comparison", "single_video"]
    y_true = ["hook", "hook", "engagement_stats", "comparison", "single_video"]
    y_pred = ["hook", "single_video", "engagement_stats", "comparison", "single_video"]
    report = router_classification_report(y_true, y_pred, labels)

    assert report["accuracy"] == pytest.approx(0.8)
    assert report["confusion_matrix"]["hook"]["single_video"] == 1
    assert report["per_class"]["engagement_stats"]["f1"] == 1.0
    assert 0.0 < report["macro_f1"] < 1.0


def test_split_leakage_guard_rejects_cross_split_video_and_pair() -> None:
    clean = [
        {"query_id": "q1", "split": "train", "pair_id": "P1", "video_a_id": "a1", "video_b_id": "b1"},
        {"query_id": "q2", "split": "test", "pair_id": "P2", "video_a_id": "a2", "video_b_id": "b2"},
    ]
    verify_no_split_leakage(clean)

    leaked_video = [
        {"query_id": "q1", "split": "train", "pair_id": "P1", "video_a_id": "a1", "video_b_id": "b1"},
        {"query_id": "q2", "split": "test", "pair_id": "P2", "video_a_id": "a1", "video_b_id": "b2"},
    ]
    with pytest.raises(SplitLeakageError, match="Video leakage"):
        verify_no_split_leakage(leaked_video)

    leaked_pair = [
        {"query_id": "q1", "split": "dev", "pair_id": "P1", "video_a_id": "a1", "video_b_id": "b1"},
        {"query_id": "q2", "split": "test", "pair_id": "P1", "video_a_id": "a2", "video_b_id": "b2"},
    ]
    with pytest.raises(SplitLeakageError, match="Pair leakage"):
        verify_no_split_leakage(leaked_pair)


def test_test_lock_verification_detects_tampering(tmp_path: Path) -> None:
    queries = [
        {"query_id": "t1", "split": "train", "pair_id": "P1", "video_a_id": "a1", "video_b_id": "b1"},
        {"query_id": "e1", "split": "test", "pair_id": "P2", "video_a_id": "a2", "video_b_id": "b2"},
    ]
    lock_path = tmp_path / "test_ids.lock"
    write_test_lock(queries, lock_path)
    verify_test_lock(queries, lock_path)

    tampered_queries = [
        {"query_id": "t1", "split": "train", "pair_id": "P1", "video_a_id": "a1", "video_b_id": "b1"},
        {"query_id": "e1_mod", "split": "test", "pair_id": "P2", "video_a_id": "a2", "video_b_id": "b2"},
    ]
    with pytest.raises(SplitLockError, match="checksum mismatch"):
        verify_test_lock(tampered_queries, lock_path)


def test_checked_in_corpus_and_lock_are_valid_and_tune_blocks_test() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    queries = [
        json.loads(line)
        for line in QUERIES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(manifest) >= 20
    assert 160 <= len(queries) <= 200
    verify_no_split_leakage(queries, manifest)
    verify_test_lock(queries, TEST_LOCK_PATH)

    with pytest.raises(RuntimeError, match="Leakage guard blocked --tune"):
        run_benchmark(split="test", tune=True)

    with pytest.raises(RuntimeError, match="Leakage guard blocked --tune"):
        run_benchmark(split="all", tune=True)


async def test_generate_answers_stratified_sample_and_graceful_skip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from collections import Counter

    from eval.generate_answers import generate_answers, sample_stratified_queries

    queries = [
        json.loads(line)
        for line in QUERIES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    sample = sample_stratified_queries(queries, per_cell=5, seed=42)
    assert len(sample) == 40
    assert Counter(q["split"] for q in sample) == {"dev": 20, "test": 20}
    assert Counter(q["query_class"] for q in sample) == {
        "hook": 10,
        "engagement_stats": 10,
        "comparison": 10,
        "single_video": 10,
    }
    # Deterministic with seed=42
    assert [q["query_id"] for q in sample] == [
        q["query_id"] for q in sample_stratified_queries(queries, per_cell=5, seed=42)
    ]

    monkeypatch.setenv("GROQ_API_KEY", "")
    summary = await generate_answers(output_path=tmp_path / "answers_sample.jsonl")
    assert summary["generated"] == 0
    assert summary["skipped"] == 40


async def test_generate_answers_pipeline_with_mocked_groq_and_429_retry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from unittest.mock import AsyncMock, patch

    from app.services.chunker import Chunk
    from eval import generate_answers as ga

    monkeypatch.setenv("GROQ_API_KEY", "gsk_live_mock_for_test")
    out_file = tmp_path / "answers_sample.jsonl"

    # Restrict to 2 queries for a fast unit test of the full pipeline + 429 retry
    all_queries = [
        json.loads(line)
        for line in QUERIES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    tiny_sample = [
        next(q for q in all_queries if q["split"] == "dev" and q["query_class"] == "hook"),
        next(q for q in all_queries if q["split"] == "test" and q["query_class"] == "engagement_stats"),
    ]

    class _FakeEmbedder:
        def embed(self, texts: list[str]) -> list[list[float]]:
            return [[0.1] * 8 for _ in texts]

        def embed_one(self, text: str) -> list[float]:
            return [0.1] * 8

    calls = {"count": 0}

    async def fake_stream(messages: list[dict[str, str]]):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("429 Too Many Requests")
        yield "Video A opens strong [A:0:00]."

    fake_chunks = [
        Chunk(
            video_id=q["video_a_id"],
            text="Opening hook text A",
            start_time=0.0,
            end_time=5.0,
            chunk_type="intro_5s",
            token_count=4,
        )
        for q in tiny_sample
    ]

    with (
        patch.object(ga, "sample_stratified_queries", return_value=tiny_sample),
        patch.object(ga, "_load_or_build_chunks", return_value=fake_chunks),
        patch("app.embeddings.BGEEmbedder", return_value=_FakeEmbedder()),
        patch.object(
            ga.classifier,
            "classify",
            new=AsyncMock(side_effect=["hook", "engagement_stats"]),
        ),
        patch.object(ga, "stream_completion", side_effect=fake_stream),
        patch.object(ga.asyncio, "sleep", new=AsyncMock()),
    ):
        summary = await ga.generate_answers(output_path=out_file, seed=42)

    assert summary["generated"] == 2
    assert summary["failed"] == 0
    assert summary["avg_citations"] == 1.0
    lines = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 2
    assert lines[0]["grounding"] == {
        "verified_citations": 1,
        "total_citations": 1,
        "invalid_tags": [],
    }
    assert lines[1]["retrieved_chunks"] == []
    assert lines[1]["grounding"]["invalid_tags"] == ["[A:0:00]"]
