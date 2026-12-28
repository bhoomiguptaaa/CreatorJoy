"""Reproducible 40-query retrieval benchmark for CreatorJoy RAG.

Compares three retrieval architectures on the same dual-video transcript corpus
using production ``BAAI/bge-small-en-v1.5`` embeddings (via fastembed) and the
real ``chunk_transcript``, ``classify_heuristic``, ``detect_target_video``,
``reciprocal_rank_fusion``, and ``verify_citations`` implementations:

  1. Naive Dense Top-K      — unrouted cosine top-5 across all body chunks
  2. Routed Dense           — query-class routing + balanced A/B + intro filter
  3. Routed Hybrid RRF      — query-class routing + target scoping + dense/BM25 RRF

Usage:
    DATABASE_URL=postgresql://test:test@localhost/test \
    GROQ_API_KEY=gsk_test \
    PYTHONPATH=apps/api \
    python apps/api/eval/run_eval.py
"""

from __future__ import annotations

import json
import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/creatorjoy_eval")
os.environ.setdefault("GROQ_API_KEY", "gsk_eval_placeholder")

import numpy as np

from app.agent.classifier import classify_heuristic, detect_target_video
from app.agent.grounding import verify_citations
from app.agent.retrieval import reciprocal_rank_fusion
from app.agent.state import QueryClass
from app.embeddings import BGEEmbedder, Embedder
from app.services.chunker import Chunk, chunk_transcript
from app.services.transcripts import TranscriptSegment

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


# ─── Synthetic Dual-Video Creator Corpus ──────────────────────────────────

VIDEO_A_ID = "creator_vid_a"
VIDEO_B_ID = "creator_vid_b"

VIDEO_A_SEGMENTS = [
    TranscriptSegment("Stop losing half your viewers in the first three seconds by opening with a dead greeting.", 0.0, 4.5),
    TranscriptSegment("In this teardown I show the exact cold open formula that doubled average view duration on my channel.", 5.0, 9.0),
    TranscriptSegment("First let us look at camera optics. I switched from a kit lens to the Sony FX3 paired with a 35mm prime.", 15.0, 14.0),
    TranscriptSegment("Having shallow depth of field separates your subject from background clutter and keeps retention steady.", 30.0, 14.0),
    TranscriptSegment("Next is scripting workflow. Every outline starts inside Notion Calendar with strict beat timestamps.", 45.0, 14.0),
    TranscriptSegment("When a beat drags past twenty seconds without a visual reset, viewers drop off on the retention graph.", 60.0, 14.0),
    TranscriptSegment("For audio cleanup I run dialogue through Descript Studio Sound before color grading in DaVinci Resolve.", 75.0, 14.0),
    TranscriptSegment("Crisp vocal presence matters more than 4K resolution when people watch tutorials on mobile headphones.", 90.0, 14.0),
    TranscriptSegment("Today's video is sponsored by Raycast Pro, which I use for clipboard history and instant snippet expansion.", 105.0, 14.0),
    TranscriptSegment("We tested three thumbnail variants using YouTube Test and Compare and saw click-through rate jump to 9.4 percent.", 120.0, 14.0),
    TranscriptSegment("My pacing rule is simple: cut every pause longer than 300 milliseconds and add a B-roll proof point every chapter.", 135.0, 14.0),
    TranscriptSegment("For call to action strategy, I bridge straight into a related playlist instead of saying thanks for watching.", 150.0, 14.0),
]

VIDEO_B_SEGMENTS = [
    TranscriptSegment("Hey everyone welcome back to the channel, hope you are all having a really great week so far.", 0.0, 4.8),
    TranscriptSegment("Before we jump into today's desk setup tour, make sure to smash the subscribe button and hit notifications.", 5.0, 9.5),
    TranscriptSegment("So I recently upgraded my studio lighting with two Elgato Key Light Air panels mounted behind my monitor.", 15.0, 14.0),
    TranscriptSegment("Good lighting makes the room look cozy, though I still shoot mostly on my older Canon M50 camera body.", 30.0, 14.0),
    TranscriptSegment("For organizing video ideas I keep rough bullet notes inside Obsidian vaults synced with iCloud.", 45.0, 14.0),
    TranscriptSegment("Honestly I do not script word for word, I prefer talking off the cuff and riffing for a couple minutes.", 60.0, 14.0),
    TranscriptSegment("Editing is super quick because I assemble everything inside CapCut Desktop with auto captions enabled.", 75.0, 14.0),
    TranscriptSegment("I usually leave natural pauses in because fast jump cuts feel too hectic for chill lifestyle vlogs.", 90.0, 14.0),
    TranscriptSegment("Quick shoutout to NordVPN for sponsoring this episode and keeping public cafe Wi-Fi connections encrypted.", 105.0, 14.0),
    TranscriptSegment("I designed one minimalist thumbnail in Canva without A/B testing, which landed around a 4.1 percent CTR.", 120.0, 14.0),
    TranscriptSegment("If you want to replicate my desk cable tray, I linked the standing desk frame and monitor arm down below.", 135.0, 14.0),
    TranscriptSegment("Anyway thanks so much for hanging out today, leave a comment below and I will see you in the next upload.", 150.0, 14.0),
]


@dataclass(frozen=True)
class EvalCase:
    question: str
    expected_class: QueryClass
    target_video: str | None = None
    expected_keywords: tuple[str, ...] = ()


EVAL_SUITE: list[EvalCase] = [
    # ── 10 Hook queries ───────────────────────────────────────────────────
    EvalCase("Compare the hooks in the first 5 seconds", "hook"),
    EvalCase("How do the intros of Video A and Video B differ?", "hook"),
    EvalCase("Which video has a stronger opening?", "hook"),
    EvalCase("What happens in the first 15 seconds of both videos?", "hook"),
    EvalCase("Analyze the hook strategy at the start of Video A", "hook"),
    EvalCase("Why is Video B's intro weaker than Video A's intro?", "hook"),
    EvalCase("Compare the opening lines of both creators", "hook"),
    EvalCase("What is the first 5 seconds hook in Video B?", "hook"),
    EvalCase("Evaluate the introduction pacing of both videos", "hook"),
    EvalCase("How does the start of Video A retain viewers?", "hook"),
    # ── 10 Engagement stats queries ───────────────────────────────────────
    EvalCase("What is the engagement rate of each video?", "engagement_stats"),
    EvalCase("Compare the views and likes of Video A and Video B", "engagement_stats"),
    EvalCase("How many comments did Video A receive?", "engagement_stats"),
    EvalCase("Who is the creator of Video B?", "engagement_stats"),
    EvalCase("Which video has more subscribers?", "engagement_stats"),
    EvalCase("What is the upload date of Video A?", "engagement_stats"),
    EvalCase("Compare follower counts between both channels", "engagement_stats"),
    EvalCase("How many views does Video B have?", "engagement_stats"),
    EvalCase("Compare the engagement rate and likes of both videos", "engagement_stats"),
    EvalCase("How many likes did both videos get?", "engagement_stats"),
    # ── 10 Comparison queries ─────────────────────────────────────────────
    EvalCase("Why did Video A outperform Video B?", "comparison", expected_keywords=("retention", "pauses")),
    EvalCase("Why did Video A get more views than Video B?", "comparison", expected_keywords=("thumbnail", "retention")),
    EvalCase("Compare the editing software used in Video A and Video B", "comparison", expected_keywords=("davinci", "capcut")),
    EvalCase("What is the difference between their scripting workflows?", "comparison", expected_keywords=("notion", "obsidian")),
    EvalCase("Compare the cameras used in Video A vs Video B", "comparison", expected_keywords=("sony fx3", "canon m50")),
    EvalCase("Compare the sponsor segments in both videos", "comparison", expected_keywords=("raycast", "nordvpn")),
    EvalCase("How do their thumbnail testing strategies compare?", "comparison", expected_keywords=("test and compare", "canva")),
    EvalCase("Suggest improvements for Video B based on Video A", "comparison", expected_keywords=("pacing", "playlist")),
    EvalCase("Which video has better pacing and editing cuts?", "comparison", expected_keywords=("300 milliseconds", "natural pauses")),
    EvalCase("Compare how both creators end their videos with a call to action", "comparison", expected_keywords=("playlist", "thanks so much")),
    # ── 10 Single-video queries (with exact entities / target scoping) ────
    EvalCase("What camera did Video A switch to?", "single_video", "A", ("sony fx3",)),
    EvalCase("Which planning app does Video A use for beat timestamps?", "single_video", "A", ("notion calendar",)),
    EvalCase("What audio cleanup tool did the first video mention?", "single_video", "A", ("descript",)),
    EvalCase("Who sponsored Video A?", "single_video", "A", ("raycast pro",)),
    EvalCase("What CTR did Video A achieve with thumbnail testing?", "single_video", "A", ("9.4 percent",)),
    EvalCase("What studio lights did Video B install?", "single_video", "B", ("elgato key light",)),
    EvalCase("Where does Video B store rough bullet notes?", "single_video", "B", ("obsidian",)),
    EvalCase("Which editor does the second video use for auto captions?", "single_video", "B", ("capcut",)),
    EvalCase("Who sponsored Video B?", "single_video", "B", ("nordvpn",)),
    EvalCase("What tool did Video B use to make its thumbnail?", "single_video", "B", ("canva",)),
]


# ─── In-memory BM25 + Cosine Retriever (mirrors Postgres hybrid SQL) ──────


class _CorpusIndex:
    def __init__(self, chunks: list[Chunk], embedder: Embedder) -> None:
        self.chunks = chunks
        self.embedder = embedder
        self.chunk_ids = [f"{c.video_id}:{c.chunk_type}:{int(c.start_time)}" for c in chunks]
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

    def hooks(self) -> list[Chunk]:
        return [c for c in self.chunks if c.chunk_type in {"intro_5s", "intro_15s"}]


def _route_offline(question: str) -> tuple[QueryClass, bool]:
    cls = classify_heuristic(question)
    if cls is not None:
        return cls, True
    # Offline benchmark maps unrouted queries to default single_video class
    return "single_video", False


def _has_keyword(chunks: list[Chunk], keywords: tuple[str, ...]) -> bool:
    if not keywords:
        return True
    combined = " ".join(c.text.lower() for c in chunks)
    return any(kw in combined for kw in keywords)


def _evaluate_system(index: _CorpusIndex, mode: str) -> dict[str, Any]:
    hook_hits = 0
    stats_zero_vec = 0
    comp_balanced = 0
    comp_keyword_hits = 0
    single_target_clean = 0
    single_top1_hits = 0
    single_topk_hits = 0
    router_correct = 0
    heuristic_hits = 0

    all_videos = {VIDEO_A_ID, VIDEO_B_ID}

    for case in EVAL_SUITE:
        pred_cls, was_heuristic = _route_offline(case.question)
        if pred_cls == case.expected_class:
            router_correct += 1
        if was_heuristic:
            heuristic_hits += 1

        if mode == "naive_dense":
            chunks = index.dense_only(case.question, video_ids=all_videos, top_k=5)
        elif mode == "routed_dense":
            if pred_cls == "engagement_stats":
                chunks = []
            elif pred_cls == "hook":
                chunks = index.hooks()
            elif pred_cls == "comparison":
                chunks = index.dense_only(case.question, video_ids={VIDEO_A_ID}, top_k=3) + index.dense_only(
                    case.question, video_ids={VIDEO_B_ID}, top_k=3
                )
            else:
                chunks = index.dense_only(case.question, video_ids=all_videos, top_k=5)
        elif mode == "routed_hybrid_rrf":
            if pred_cls == "engagement_stats":
                chunks = []
            elif pred_cls == "hook":
                chunks = index.hooks()
            elif pred_cls == "comparison":
                chunks = index.hybrid_rrf(case.question, video_ids={VIDEO_A_ID}, top_k=3) + index.hybrid_rrf(
                    case.question, video_ids={VIDEO_B_ID}, top_k=3
                )
            else:
                target = detect_target_video(case.question)
                scoped = {VIDEO_A_ID} if target == "A" else ({VIDEO_B_ID} if target == "B" else all_videos)
                chunks = index.hybrid_rrf(case.question, video_ids=scoped, top_k=5)
        else:
            raise ValueError(f"Unknown mode: {mode}")

        if case.expected_class == "hook":
            has_a_intro = any(c.video_id == VIDEO_A_ID and c.start_time == 0.0 and c.end_time <= 15.0 for c in chunks)
            has_b_intro = any(c.video_id == VIDEO_B_ID and c.start_time == 0.0 and c.end_time <= 15.0 for c in chunks)
            if has_a_intro and has_b_intro:
                hook_hits += 1
        elif case.expected_class == "engagement_stats":
            if len(chunks) == 0:
                stats_zero_vec += 1
        elif case.expected_class == "comparison":
            vids = {c.video_id for c in chunks}
            if vids == all_videos:
                comp_balanced += 1
            if _has_keyword(chunks, case.expected_keywords):
                comp_keyword_hits += 1
        elif case.expected_class == "single_video":
            expected_vid = VIDEO_A_ID if case.target_video == "A" else VIDEO_B_ID
            if chunks and all(c.video_id == expected_vid for c in chunks):
                single_target_clean += 1
            if chunks and _has_keyword([chunks[0]], case.expected_keywords):
                single_top1_hits += 1
            if _has_keyword(chunks, case.expected_keywords):
                single_topk_hits += 1

    return {
        "router_accuracy_pct": round(router_correct / len(EVAL_SUITE) * 100, 1),
        "heuristic_coverage_pct": round(heuristic_hits / len(EVAL_SUITE) * 100, 1),
        "hook_dual_intro_recall_pct": round(hook_hits / 10 * 100, 1),
        "stats_zero_vector_bypass_pct": round(stats_zero_vec / 10 * 100, 1),
        "comparison_ab_balance_pct": round(comp_balanced / 10 * 100, 1),
        "comparison_evidence_hit_pct": round(comp_keyword_hits / 10 * 100, 1),
        "single_video_scoping_precision_pct": round(single_target_clean / 10 * 100, 1),
        "single_video_top1_recall_pct": round(single_top1_hits / 10 * 100, 1),
        "single_video_topk_recall_pct": round(single_topk_hits / 10 * 100, 1),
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


def main() -> None:
    chunks = chunk_transcript(VIDEO_A_SEGMENTS, video_id=VIDEO_A_ID) + chunk_transcript(
        VIDEO_B_SEGMENTS, video_id=VIDEO_B_ID
    )
    embedder = BGEEmbedder()
    index = _CorpusIndex(chunks, embedder)

    results = {
        "embedding_model": "BAAI/bge-small-en-v1.5",
        "total_queries": len(EVAL_SUITE),
        "total_chunks_indexed": len(chunks),
        "systems": {
            "naive_dense": _evaluate_system(index, "naive_dense"),
            "routed_dense": _evaluate_system(index, "routed_dense"),
            "routed_hybrid_rrf": _evaluate_system(index, "routed_hybrid_rrf"),
        },
        "grounding_verifier": _evaluate_grounding_verifier(),
    }

    out_path = Path(__file__).with_name("results.json")
    out_path.write_text(json.dumps(results, indent=2) + "\n")

    n = results["systems"]["naive_dense"]
    d = results["systems"]["routed_dense"]
    h = results["systems"]["routed_hybrid_rrf"]

    print(f"Indexed {len(chunks)} chunks | Evaluated {len(EVAL_SUITE)} queries using BAAI/bge-small-en-v1.5\n")
    print("| Metric | Naive Dense Top-K | Routed Dense | CreatorJoy Hybrid RRF |")
    print("|---|---:|---:|---:|")
    print(f"| Hook Dual-Intro Recall (0–15s) | {n['hook_dual_intro_recall_pct']}% | {d['hook_dual_intro_recall_pct']}% | {h['hook_dual_intro_recall_pct']}% |")
    print(f"| Engagement Stats Zero-Vector Bypass | {n['stats_zero_vector_bypass_pct']}% | {d['stats_zero_vector_bypass_pct']}% | {h['stats_zero_vector_bypass_pct']}% |")
    print(f"| Comparison A/B Context Balance | {n['comparison_ab_balance_pct']}% | {d['comparison_ab_balance_pct']}% | {h['comparison_ab_balance_pct']}% |")
    print(f"| Single-Video Target Scoping Precision | {n['single_video_scoping_precision_pct']}% | {d['single_video_scoping_precision_pct']}% | {h['single_video_scoping_precision_pct']}% |")
    print(f"| Single-Video Entity Top-1 Recall | {n['single_video_top1_recall_pct']}% | {d['single_video_top1_recall_pct']}% | {h['single_video_top1_recall_pct']}% |")
    print(f"| Single-Video Entity Top-K Recall | {n['single_video_topk_recall_pct']}% | {d['single_video_topk_recall_pct']}% | {h['single_video_topk_recall_pct']}% |")
    print(f"| Router Accuracy (40 queries) | — | {d['router_accuracy_pct']}% | {h['router_accuracy_pct']}% |")
    print(f"\nGrounding verifier check: {results['grounding_verifier']}")
    print(f"Saved -> {out_path}")


if __name__ == "__main__":
    main()
