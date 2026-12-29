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
