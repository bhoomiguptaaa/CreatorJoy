"""Evaluation metrics, split-leakage verification, and test lockfile helpers."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any


class SplitLeakageError(ValueError):
    """Raised when a video or pair crosses train/dev/test boundaries."""


class SplitLockError(RuntimeError):
    """Raised when test_ids.lock is missing or fails SHA-256 verification."""


def recall_at_k(
    retrieved_ids: Sequence[str],
    relevance_by_id: Mapping[str, int],
    k: int,
) -> float:
    """Fraction of relevant items (relevance > 0) appearing in top-k."""
    if k <= 0:
        return 0.0
    relevant = {doc_id for doc_id, rel in relevance_by_id.items() if rel > 0}
    if not relevant:
        return 0.0
    top_k = dict.fromkeys(retrieved_ids[:k])
    hits = sum(1 for doc_id in top_k if doc_id in relevant)
    return hits / len(relevant)


def mrr(
    retrieved_ids: Sequence[str],
    relevance_by_id: Mapping[str, int],
) -> float:
    """Reciprocal rank of the first relevant item (relevance > 0)."""
    for rank, doc_id in enumerate(retrieved_ids, start=1):
        if relevance_by_id.get(doc_id, 0) > 0:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(
    retrieved_ids: Sequence[str],
    relevance_by_id: Mapping[str, int],
    k: int,
) -> float:
    """Graded Normalized Discounted Cumulative Gain at rank k."""
    if k <= 0:
        return 0.0

    dcg = 0.0
    seen: set[str] = set()
    for rank, doc_id in enumerate(retrieved_ids[:k], start=1):
        if doc_id in seen:
            continue
        seen.add(doc_id)
        rel = max(0, int(relevance_by_id.get(doc_id, 0)))
        if rel > 0:
            dcg += (2**rel - 1) / math.log2(rank + 1)

    ideal_rels = sorted((max(0, int(r)) for r in relevance_by_id.values() if r > 0), reverse=True)[:k]
    idcg = sum(
        (2**rel - 1) / math.log2(rank + 1)
        for rank, rel in enumerate(ideal_rels, start=1)
    )
    if idcg <= 0.0:
        return 0.0
    return dcg / idcg


def router_classification_report(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    labels: Sequence[str],
) -> dict[str, Any]:
    """Compute accuracy, macro-F1, per-class metrics, and confusion matrix."""
    if len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred must have equal length")

    confusion: dict[str, dict[str, int]] = {
        t: dict.fromkeys(labels, 0) for t in labels
    }
    for true_lbl, pred_lbl in zip(y_true, y_pred, strict=True):
        if true_lbl not in confusion:
            confusion[true_lbl] = dict.fromkeys(labels, 0)
        confusion[true_lbl][pred_lbl] = confusion[true_lbl].get(pred_lbl, 0) + 1

    per_class: dict[str, dict[str, float]] = {}
    f1_scores: list[float] = []
    total = len(y_true)
    correct = sum(1 for t, p in zip(y_true, y_pred, strict=True) if t == p)

    for lbl in labels:
        tp = confusion[lbl][lbl]
        fp = sum(confusion[other][lbl] for other in confusion if other != lbl)
        fn = sum(confusion[lbl][other] for other in confusion[lbl] if other != lbl)
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        support = tp + fn
        per_class[lbl] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support,
        }
        if support > 0:
            f1_scores.append(f1)

    macro_f1 = sum(f1_scores) / len(f1_scores) if f1_scores else 0.0
    accuracy = correct / total if total > 0 else 0.0
    return {
        "accuracy": round(accuracy, 4),
        "macro_f1": round(macro_f1, 4),
        "per_class": per_class,
        "confusion_matrix": confusion,
        "total": total,
    }


def verify_no_split_leakage(
    queries: Iterable[Mapping[str, Any]],
    manifest: Iterable[Mapping[str, Any]] | None = None,
) -> None:
    """Ensure zero video_id or pair_id overlap across train/dev/test splits."""
    video_splits: dict[str, set[str]] = defaultdict(set)
    pair_splits: dict[str, set[str]] = defaultdict(set)

    if manifest is not None:
        for row in manifest:
            split = str(row["split"])
            video_splits[str(row["video_id"])].add(split)
            pair_splits[str(row["pair_id"])].add(split)

    for q in queries:
        split = str(q["split"])
        pair_splits[str(q["pair_id"])].add(split)
        video_splits[str(q["video_a_id"])].add(split)
        video_splits[str(q["video_b_id"])].add(split)

    leaked_videos = {vid: sorted(splits) for vid, splits in video_splits.items() if len(splits) > 1}
    if leaked_videos:
        raise SplitLeakageError(f"Video leakage across splits: {leaked_videos}")

    leaked_pairs = {pid: sorted(splits) for pid, splits in pair_splits.items() if len(splits) > 1}
    if leaked_pairs:
        raise SplitLeakageError(f"Pair leakage across splits: {leaked_pairs}")


def _canonical_test_fingerprint(queries: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    test_queries = [q for q in queries if q.get("split") == "test"]
    query_ids = sorted(str(q["query_id"]) for q in test_queries)
    pair_ids = sorted({str(q["pair_id"]) for q in test_queries})
    video_ids = sorted(
        {
            str(vid)
            for q in test_queries
            for vid in (q["video_a_id"], q["video_b_id"])
        }
    )
    canonical = {
        "pair_ids": pair_ids,
        "query_ids": query_ids,
        "video_ids": video_ids,
    }
    digest = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "split": "test",
        **canonical,
        "count": len(query_ids),
        "sha256": digest,
    }


def write_test_lock(queries: Iterable[Mapping[str, Any]], lock_path: Path) -> dict[str, Any]:
    """Generate and persist the held-out test split lockfile with SHA-256."""
    payload = _canonical_test_fingerprint(queries)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def verify_test_lock(queries: Iterable[Mapping[str, Any]], lock_path: Path) -> dict[str, Any]:
    """Verify held-out test split queries match the locked SHA-256 checksum."""
    if not lock_path.exists():
        raise SplitLockError(f"Missing test split lockfile: {lock_path}")
    try:
        locked = json.loads(lock_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SplitLockError(f"Corrupt test split lockfile {lock_path}: {exc}") from exc

    current = _canonical_test_fingerprint(queries)
    if locked.get("sha256") != current["sha256"]:
        raise SplitLockError(
            "Held-out test split checksum mismatch! "
            f"lock={locked.get('sha256')} current={current['sha256']}"
        )
    return current
