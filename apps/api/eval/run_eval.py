"""Split-locked 160-query retrieval & router benchmark across 20 YouTube videos.

Compares three retrieval architectures on the curated 20-video corpus using
production ``BAAI/bge-small-en-v1.5`` embeddings (``fastembed``) and the real
``chunk_transcript``, ``classify_heuristic``, ``detect_target_video``,
``reciprocal_rank_fusion``, and ``verify_citations`` implementations:

  1. Naive Dense Top-K      — unrouted cosine top-10 across the video pair
  2. Routed Dense           — query-class routing + balanced A/B + intro filter
  3. Routed Hybrid RRF      — query-class routing + target scoping + dense/BM25 RRF

Usage:
    DATABASE_URL=postgresql://test:test@localhost/test \
    GROQ_API_KEY=gsk_test \
    PYTHONPATH=apps/api \
    python apps/api/eval/run_eval.py --split all
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/creatorjoy_eval")
os.environ.setdefault("GROQ_API_KEY", "gsk_eval_placeholder")

from app.agent.classifier import classify_heuristic, detect_target_video
from app.agent.grounding import verify_citations
from app.agent.retrieval import reciprocal_rank_fusion
from app.agent.state import QueryClass
from app.embeddings import Embedder
from app.services.chunker import Chunk, chunk_transcript
from app.services.transcripts import TranscriptSegment
from eval.metrics import (
    mrr,
    ndcg_at_k,
    recall_at_k,
    router_classification_report,
    verify_no_split_leakage,
    verify_test_lock,
)

EVAL_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = EVAL_DIR / "corpus_manifest.json"
QUERIES_PATH = EVAL_DIR / "queries.jsonl"
TEST_LOCK_PATH = EVAL_DIR / "splits" / "test_ids.lock"
CHUNKS_CACHE_PATH = EVAL_DIR / ".cache" / "corpus_chunks.json"
DEFAULT_REPORT_PATH = EVAL_DIR / "reports" / "latest.json"

QUERY_CLASSES: tuple[QueryClass, ...] = (
    "hook",
    "engagement_stats",
    "comparison",
    "single_video",
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _chunk_id(chunk: Chunk) -> str:
    return f"{chunk.video_id}:{chunk.chunk_type}:{int(chunk.start_time)}"


def _load_or_build_chunks(manifest: list[dict[str, Any]]) -> list[Chunk]:
    """Load pre-chunked corpus from gitignored .cache or fetch via captions API."""
    if CHUNKS_CACHE_PATH.exists():
        raw = json.loads(CHUNKS_CACHE_PATH.read_text(encoding="utf-8"))
        manifest_ids = {row["video_id"] for row in manifest}
        if manifest_ids.issubset(raw.keys()):
            chunks: list[Chunk] = []
            for row in manifest:
                for item in raw[row["video_id"]]:
                    chunks.append(
                        Chunk(
                            video_id=item["video_id"],
                            text=item["text"],
                            start_time=float(item["start_time"]),
                            end_time=float(item["end_time"]),
                            chunk_type=item["chunk_type"],
                            token_count=int(item.get("token_count", 0)),
                        )
                    )
            return chunks

    from youtube_transcript_api import YouTubeTranscriptApi

    ytt = YouTubeTranscriptApi()
    cache_payload: dict[str, list[dict[str, Any]]] = {}
    all_chunks: list[Chunk] = []

    for row in manifest:
        vid = row["video_id"]
        if hasattr(ytt, "fetch"):
            fetched = ytt.fetch(vid, languages=["en", "en-US", "en-GB", "a.en"])
            segs = [
                TranscriptSegment(
                    text=s.text.replace("\n", " ").strip(),
                    start=float(s.start),
                    duration=float(s.duration),
                )
                for s in fetched
                if s.text.strip()
            ]
        else:  # pragma: no cover — compatibility with youtube-transcript-api 0.6.x
            raw_segs = YouTubeTranscriptApi.get_transcript(  # type: ignore[attr-defined]
                vid, languages=["en", "en-US", "en-GB", "a.en"]
            )
            segs = [
                TranscriptSegment(
                    text=s["text"].replace("\n", " ").strip(),
                    start=float(s["start"]),
                    duration=float(s.get("duration", 0.0)),
                )
                for s in raw_segs
                if s.get("text", "").strip()
            ]

        vid_chunks = chunk_transcript(segs, video_id=vid)
        all_chunks.extend(vid_chunks)
        cache_payload[vid] = [
            {
                "chunk_id": _chunk_id(c),
                "video_id": c.video_id,
                "chunk_type": c.chunk_type,
                "start_time": c.start_time,
                "end_time": c.end_time,
                "token_count": c.token_count,
                "text": c.text,
            }
            for c in vid_chunks
        ]

    CHUNKS_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CHUNKS_CACHE_PATH.write_text(json.dumps(cache_payload, indent=2), encoding="utf-8")
    return all_chunks


class _CorpusIndex:
    """In-memory dense cosine + BM25 lexical index mirroring Postgres Hybrid RRF."""

    def __init__(self, chunks: list[Chunk], embedder: Embedder) -> None:
        import numpy as np

        self.chunks = chunks
        self.embedder = embedder
        self.chunk_ids = [_chunk_id(c) for c in chunks]
        raw_vecs = embedder.embed([c.text for c in chunks])
        mat = np.array(raw_vecs, dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True) + 1e-12
        self.vectors = mat / norms

        self.tokenized = [_tokenize(c.text) for c in chunks]
        self.avgdl = sum(len(t) for t in self.tokenized) / max(len(self.tokenized), 1)
        df: Counter[str] = Counter()
        for toks in self.tokenized:
            for tok in set(toks):
                df[tok] += 1
        n = len(chunks)
        self.idf = {
            tok: math.log((n - freq + 0.5) / (freq + 0.5) + 1.0)
            for tok, freq in df.items()
        }

    def _eligible_indices(self, video_ids: set[str], chunk_types: set[str]) -> list[int]:
        return [
            i
            for i, c in enumerate(self.chunks)
            if c.video_id in video_ids and c.chunk_type in chunk_types
        ]

    def dense_rank(
        self, query: str, *, video_ids: set[str], chunk_types: set[str], limit: int
    ) -> list[int]:
        import numpy as np

        idxs = self._eligible_indices(video_ids, chunk_types)
        q_vec = np.array(self.embedder.embed_one(query), dtype=np.float32)
        q_vec /= np.linalg.norm(q_vec) + 1e-12
        scores = [(i, float(self.vectors[i] @ q_vec)) for i in idxs]
        scores.sort(key=lambda item: -item[1])
        return [i for i, _ in scores[:limit]]

    def bm25_rank(
        self, query: str, *, video_ids: set[str], chunk_types: set[str], limit: int
    ) -> list[int]:
        idxs = self._eligible_indices(video_ids, chunk_types)
        q_toks = _tokenize(query)
        k1, b = 1.5, 0.75
        scored: list[tuple[int, float]] = []
        for i in idxs:
            doc_toks = self.tokenized[i]
            tf = Counter(doc_toks)
            dl = len(doc_toks)
            score = 0.0
            for qt in q_toks:
                if qt not in tf:
                    continue
                idf = self.idf.get(qt, 0.0)
                freq = tf[qt]
                score += idf * (freq * (k1 + 1)) / (freq + k1 * (1 - b + b * dl / self.avgdl))
            if score > 0:
                scored.append((i, score))
        scored.sort(key=lambda item: -item[1])
        return [i for i, _ in scored[:limit]]

    def hybrid_rrf(
        self, query: str, *, video_ids: set[str], top_k: int, rrf_k: int = 60
    ) -> list[Chunk]:
        cand_limit = top_k * 3
        dense_idxs = self.dense_rank(query, video_ids=video_ids, chunk_types={"body"}, limit=cand_limit)
        bm25_idxs = self.bm25_rank(query, video_ids=video_ids, chunk_types={"body"}, limit=cand_limit)
        fused = reciprocal_rank_fusion(
            [str(i) for i in dense_idxs],
            [str(i) for i in bm25_idxs],
            k=rrf_k,
            top_n=top_k,
        )
        return [self.chunks[int(idx_str)] for idx_str, _ in fused]

    def dense_only(self, query: str, *, video_ids: set[str], top_k: int) -> list[Chunk]:
        idxs = self.dense_rank(query, video_ids=video_ids, chunk_types={"body"}, limit=top_k)
        return [self.chunks[i] for i in idxs]

    def hooks(self, video_ids: set[str]) -> list[Chunk]:
        return [
            c
            for c in self.chunks
            if c.video_id in video_ids and c.chunk_type in {"intro_5s", "intro_15s"}
        ]


def _interleave(chunks_a: Sequence[Chunk], chunks_b: Sequence[Chunk]) -> list[Chunk]:
    out: list[Chunk] = []
    for i in range(max(len(chunks_a), len(chunks_b))):
        if i < len(chunks_a):
            out.append(chunks_a[i])
        if i < len(chunks_b):
            out.append(chunks_b[i])
    return out


def _route_offline(question: str) -> tuple[QueryClass, bool]:
    cls = classify_heuristic(question)
    if cls is not None:
        return cls, True
    return "single_video", False


def _retrieve_for_query(
    index: _CorpusIndex,
    *,
    mode: str,
    question: str,
    pred_cls: QueryClass,
    vid_a: str,
    vid_b: str,
) -> list[Chunk]:
    pair_videos = {vid_a, vid_b}
    if mode == "naive_dense":
        return index.dense_only(question, video_ids=pair_videos, top_k=10)

    if mode == "routed_dense":
        if pred_cls == "engagement_stats":
            return []
        if pred_cls == "hook":
            return index.hooks(pair_videos)
        if pred_cls == "comparison":
            return _interleave(
                index.dense_only(question, video_ids={vid_a}, top_k=5),
                index.dense_only(question, video_ids={vid_b}, top_k=5),
            )
        return index.dense_only(question, video_ids=pair_videos, top_k=10)

    if mode == "routed_hybrid_rrf":
        if pred_cls == "engagement_stats":
            return []
        if pred_cls == "hook":
            return index.hooks(pair_videos)
        if pred_cls == "comparison":
            return _interleave(
                index.hybrid_rrf(question, video_ids={vid_a}, top_k=5),
                index.hybrid_rrf(question, video_ids={vid_b}, top_k=5),
            )
        target = detect_target_video(question)
        scoped = {vid_a} if target == "A" else ({vid_b} if target == "B" else pair_videos)
        return index.hybrid_rrf(question, video_ids=scoped, top_k=10)

    raise ValueError(f"Unknown retrieval mode: {mode}")


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def _aggregate_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    ir_records = [r for r in records if r["has_relevant"]]
    stats_records = [r for r in records if r["query_class"] == "engagement_stats"]
    scoped_records = [r for r in records if r["query_class"] == "single_video" and r["target_video"]]

    return {
        "count": len(records),
        "ir_count": len(ir_records),
        "recall_at_3": _mean([r["recall_at_3"] for r in ir_records]),
        "recall_at_5": _mean([r["recall_at_5"] for r in ir_records]),
        "recall_at_10": _mean([r["recall_at_10"] for r in ir_records]),
        "mrr": _mean([r["mrr"] for r in ir_records]),
        "ndcg_at_5": _mean([r["ndcg_at_5"] for r in ir_records]),
        "ndcg_at_10": _mean([r["ndcg_at_10"] for r in ir_records]),
        "stats_zero_vector_bypass_pct": (
            round(sum(r["stats_bypass"] for r in stats_records) / len(stats_records) * 100, 1)
            if stats_records
            else None
        ),
        "single_video_scoping_precision_pct": (
            round(sum(r["scoping_clean"] for r in scoped_records) / len(scoped_records) * 100, 1)
            if scoped_records
            else None
        ),
    }


def evaluate_system(
    index: _CorpusIndex,
    queries: list[dict[str, Any]],
    mode: str,
) -> dict[str, Any]:
    per_query: list[dict[str, Any]] = []
    y_true: list[str] = []
    y_pred: list[str] = []
    heuristic_hits = 0

    for q in queries:
        pred_cls, was_heuristic = _route_offline(q["question"])
        y_true.append(q["query_class"])
        y_pred.append(pred_cls)
        if was_heuristic:
            heuristic_hits += 1

        chunks = _retrieve_for_query(
            index,
            mode=mode,
            question=q["question"],
            pred_cls=pred_cls,
            vid_a=q["video_a_id"],
            vid_b=q["video_b_id"],
        )
        retrieved_ids = [_chunk_id(c) for c in chunks]
        rel_map = {item["chunk_id"]: int(item["relevance"]) for item in q["relevant_chunks"]}

        expected_vid = (
            q["video_a_id"]
            if q.get("target_video") == "A"
            else (q["video_b_id"] if q.get("target_video") == "B" else None)
        )
        scoping_clean = 1.0 if (expected_vid and chunks and all(c.video_id == expected_vid for c in chunks)) else 0.0

        per_query.append(
            {
                "query_id": q["query_id"],
                "split": q["split"],
                "query_class": q["query_class"],
                "target_video": q.get("target_video"),
                "has_relevant": len(rel_map) > 0,
                "recall_at_3": recall_at_k(retrieved_ids, rel_map, 3),
                "recall_at_5": recall_at_k(retrieved_ids, rel_map, 5),
                "recall_at_10": recall_at_k(retrieved_ids, rel_map, 10),
                "mrr": mrr(retrieved_ids, rel_map),
                "ndcg_at_5": ndcg_at_k(retrieved_ids, rel_map, 5),
                "ndcg_at_10": ndcg_at_k(retrieved_ids, rel_map, 10),
                "stats_bypass": 1.0 if len(chunks) == 0 else 0.0,
                "scoping_clean": scoping_clean,
            }
        )

    by_class = {
        cls: _aggregate_metrics([r for r in per_query if r["query_class"] == cls])
        for cls in QUERY_CLASSES
    }
    by_split = {
        sp: _aggregate_metrics([r for r in per_query if r["split"] == sp])
        for sp in ("train", "dev", "test")
        if any(r["split"] == sp for r in per_query)
    }

    dev_test_delta: dict[str, float] | None = None
    if "dev" in by_split and "test" in by_split:
        dev_m = by_split["dev"]
        test_m = by_split["test"]
        dev_test_delta = {
            metric: round(float(test_m[metric]) - float(dev_m[metric]), 4)
            for metric in ("recall_at_3", "recall_at_5", "recall_at_10", "mrr", "ndcg_at_5", "ndcg_at_10")
        }

    router_report = router_classification_report(y_true, y_pred, QUERY_CLASSES)
    router_report["heuristic_coverage"] = round(heuristic_hits / max(len(queries), 1), 4)

    return {
        "overall": _aggregate_metrics(per_query),
        "by_class": by_class,
        "by_split": by_split,
        "dev_to_test_delta": dev_test_delta,
        "router": router_report,
    }


def _evaluate_grounding_verifier() -> dict[str, Any]:
    sample_chunks = [
        {"video_label": "A", "start_time": 0.0, "end_time": 5.0},
        {"video_label": "A", "start_time": 100.0, "end_time": 130.0},
        {"video_label": "B", "start_time": 0.0, "end_time": 5.0},
        {"video_label": "B", "start_time": 75.0, "end_time": 105.0},
    ]
    good = verify_citations(
        "Video A hooks immediately [A:0:02] and mentions Raycast [A:1:45], while Video B opens slowly [B:0:01] and uses CapCut [B:1:20].",
        sample_chunks,
        video_a_duration=164,
        video_b_duration=164,
    )
    adversarial = verify_citations(
        "Claimed in [A:0:02], swapped video [B:1:55], and out-of-bounds [A:9:30].",
        sample_chunks,
        video_a_duration=164,
        video_b_duration=164,
    )
    return {
        "valid_response_grounding_rate": good.grounding_rate,
        "adversarial_invalid_caught": len(adversarial.invalid_tags),
        "adversarial_invalid_expected": 2,
    }


def run_benchmark(
    *,
    split: str = "all",
    tune: bool = False,
    output_path: Path = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    all_queries = [
        json.loads(line)
        for line in QUERIES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    verify_no_split_leakage(all_queries, manifest)
    lock_info = verify_test_lock(all_queries, TEST_LOCK_PATH)

    selected = all_queries if split == "all" else [q for q in all_queries if q["split"] == split]
    if tune and (split in {"test", "all"} or any(q["split"] == "test" for q in selected)):
        raise RuntimeError(
            "Leakage guard blocked --tune: held-out 'test' split cannot be accessed in tuning mode. "
            "Use '--split train' or '--split dev' when tuning."
        )

    from app.embeddings import BGEEmbedder

    chunks = _load_or_build_chunks(manifest)
    embedder = BGEEmbedder()
    index = _CorpusIndex(chunks, embedder)

    systems = {
        mode: evaluate_system(index, selected, mode)
        for mode in ("naive_dense", "routed_dense", "routed_hybrid_rrf")
    }

    report = {
        "embedding_model": "BAAI/bge-small-en-v1.5",
        "split": split,
        "tune_mode": tune,
        "corpus_videos": len(manifest),
        "total_chunks_indexed": len(chunks),
        "total_queries_evaluated": len(selected),
        "test_lock_sha256": lock_info["sha256"],
        "systems": systems,
        "grounding_verifier": _evaluate_grounding_verifier(),
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _print_markdown_summary(report: dict[str, Any]) -> None:
    s = report["systems"]
    n = s["naive_dense"]["overall"]
    d = s["routed_dense"]["overall"]
    h = s["routed_hybrid_rrf"]["overall"]
    router = s["routed_hybrid_rrf"]["router"]

    print(
        f"\nCorpus: {report['corpus_videos']} videos ({report['total_chunks_indexed']} chunks) | "
        f"Split: {report['split']} ({report['total_queries_evaluated']} queries) | "
        f"Test lock: {report['test_lock_sha256'][:12]}...\n"
    )
    print("### Overall Retrieval Comparison")
    print("| Metric | Naive Dense | Routed Dense | Routed Hybrid RRF |")
    print("|---|---:|---:|---:|")
    for key, label in [
        ("recall_at_3", "Recall@3"),
        ("recall_at_5", "Recall@5"),
        ("recall_at_10", "Recall@10"),
        ("mrr", "MRR"),
        ("ndcg_at_5", "nDCG@5"),
        ("ndcg_at_10", "nDCG@10"),
    ]:
        print(f"| {label} | {n[key]:.4f} | {d[key]:.4f} | **{h[key]:.4f}** |")
    print(
        f"| Stats Zero-Vector Bypass | {n['stats_zero_vector_bypass_pct']}% | "
        f"{d['stats_zero_vector_bypass_pct']}% | **{h['stats_zero_vector_bypass_pct']}%** |"
    )
    print(
        f"| Single-Video Scoping Precision | {n['single_video_scoping_precision_pct']}% | "
        f"{d['single_video_scoping_precision_pct']}% | **{h['single_video_scoping_precision_pct']}%** |"
    )

    print("\n### Per Query Class (Routed Hybrid RRF)")
    print("| Query Class | Queries | Recall@5 | MRR | nDCG@10 |")
    print("|---|---:|---:|---:|---:|")
    for cls in QUERY_CLASSES:
        row = s["routed_hybrid_rrf"]["by_class"][cls]
        if row["ir_count"] == 0:
            bypass = row.get("stats_zero_vector_bypass_pct")
            print(f"| `{cls}` | {row['count']} | — (bypass {bypass}%) | — | — |")
        else:
            print(
                f"| `{cls}` | {row['count']} | {row['recall_at_5']:.4f} | "
                f"{row['mrr']:.4f} | {row['ndcg_at_10']:.4f} |"
            )

    delta = s["routed_hybrid_rrf"].get("dev_to_test_delta")
    if delta is not None:
        dev_m = s["routed_hybrid_rrf"]["by_split"]["dev"]
        test_m = s["routed_hybrid_rrf"]["by_split"]["test"]
        print("\n### Dev vs Test Split Generalization (Routed Hybrid RRF)")
        print("| Metric | Dev (48) | Test (48) | Delta (Test - Dev) |")
        print("|---|---:|---:|---:|")
        for key, label in [
            ("recall_at_3", "Recall@3"),
            ("recall_at_5", "Recall@5"),
            ("recall_at_10", "Recall@10"),
            ("mrr", "MRR"),
            ("ndcg_at_5", "nDCG@5"),
            ("ndcg_at_10", "nDCG@10"),
        ]:
            print(f"| {label} | {dev_m[key]:.4f} | {test_m[key]:.4f} | {delta[key]:+.4f} |")

    print(
        f"\nRouter: accuracy={router['accuracy']:.4f}, macro_F1={router['macro_f1']:.4f}, "
        f"heuristic_coverage={router['heuristic_coverage']:.4f}"
    )
    print(f"Confusion matrix: {router['confusion_matrix']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="CreatorJoy retrieval & router evaluation.")
    parser.add_argument(
        "--split",
        choices=["train", "dev", "test", "all"],
        default="all",
        help="Dataset split to evaluate.",
    )
    parser.add_argument(
        "--tune",
        action="store_true",
        help="Tuning mode (blocks access to held-out test split).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="Path for JSON report output.",
    )
    args = parser.parse_args()

    report = run_benchmark(split=args.split, tune=args.tune, output_path=args.output)
    _print_markdown_summary(report)


if __name__ == "__main__":
    main()
