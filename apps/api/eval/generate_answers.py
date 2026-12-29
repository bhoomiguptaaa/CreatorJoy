"""Generate live CreatorJoy answers on a stratified 40-query dev/test sample.

Reuses CreatorJoy's unmodified router (``classifier``), hybrid RRF retriever,
prompt templates (``build_system_prompt`` / ``build_messages``), Groq streaming
wrapper (``stream_completion``), and citation grounding verifier
(``verify_citations``).

Usage:
    GROQ_API_KEY=gsk_... \
    PYTHONPATH=apps/api \
    python apps/api/eval/generate_answers.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

for _env_path in (Path("apps/api/.env"), Path(".env")):
    if _env_path.exists():
        load_dotenv(_env_path, override=False)

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/creatorjoy_eval")
# Snapshot whether a real key was supplied before setting import-time fallback.
_REAL_GROQ_KEY = os.environ.get("GROQ_API_KEY", "").strip()
if not _REAL_GROQ_KEY:
    os.environ["GROQ_API_KEY"] = "gsk_eval_placeholder"

from app.agent import classifier  # noqa: E402
from app.agent.grounding import verify_citations  # noqa: E402
from app.agent.prompt import build_messages, build_system_prompt  # noqa: E402
from app.agent.retrieval import reciprocal_rank_fusion  # noqa: E402
from app.agent.state import ChunkRow, QueryClass, VideoMeta  # noqa: E402
from app.agent.streaming import stream_completion  # noqa: E402
from app.config import settings  # noqa: E402
from eval.run_eval import (  # noqa: E402
    EVAL_DIR,
    MANIFEST_PATH,
    QUERIES_PATH,
    QUERY_CLASSES,
    _chunk_id,
    _CorpusIndex,
    _interleave,
    _load_or_build_chunks,
)

DEFAULT_OUTPUT_PATH = EVAL_DIR / "reports" / "answers_sample.jsonl"
_PLACEHOLDER_PREFIXES = ("gsk_test", "gsk_eval", "gsk_ci", "gsk_xxx")


def _has_live_groq_key(key: str | None = None) -> bool:
    val = (key if key is not None else _REAL_GROQ_KEY).strip()
    if not val:
        return False
    return not any(val.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


def sample_stratified_queries(
    queries: list[dict[str, Any]],
    *,
    per_cell: int = 5,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Sample 40 queries: 10 per query_class, balanced 20 dev / 20 test."""
    rng = random.Random(seed)
    sampled: list[dict[str, Any]] = []

    for split in ("dev", "test"):
        for qcls in QUERY_CLASSES:
            candidates = sorted(
                [q for q in queries if q["split"] == split and q["query_class"] == qcls],
                key=lambda q: q["query_id"],
            )
            if len(candidates) < per_cell:
                raise ValueError(
                    f"Insufficient queries in ({split}, {qcls}): "
                    f"need {per_cell}, found {len(candidates)}"
                )
            sampled.extend(rng.sample(candidates, per_cell))

    return sampled


def _manifest_to_video_meta(row: dict[str, Any], label: str) -> VideoMeta:
    views = int(row.get("view_count") or 0)
    likes = int(row.get("like_count") or 0)
    comments = int(row.get("comment_count") or 0)
    engagement_rate = ((likes + comments) / views * 100.0) if views > 0 else 0.0
    return VideoMeta(
        video_id=row["video_id"],
        video_label=label,  # type: ignore[typeddict-item]
        title=row["title"],
        channel_name=row["channel_name"],
        follower_count=None,
        view_count=views,
        like_count=likes,
        comment_count=comments,
        engagement_rate=round(engagement_rate, 6),
        duration_seconds=row.get("duration_seconds"),
        upload_date=None,
        description=None,
        tags=None,
    )


def _retrieve_production_chunks(
    index: _CorpusIndex,
    *,
    query_class: QueryClass,
    question: str,
    vid_a: str,
    vid_b: str,
) -> list[ChunkRow]:
    """Mirror production retrieval.py limits (top_k_per_video=3, top_k_single=5)."""
    if query_class == "engagement_stats":
        return []

    if query_class == "hook":
        raw = index.hooks({vid_a, vid_b})
    elif query_class == "comparison":
        k = settings.retrieval_top_k_per_video
        raw = _interleave(
            index.hybrid_rrf(question, video_ids={vid_a}, top_k=k, rrf_k=settings.rrf_k),
            index.hybrid_rrf(question, video_ids={vid_b}, top_k=k, rrf_k=settings.rrf_k),
        )
    else:
        k = settings.retrieval_top_k_single
        target = classifier.detect_target_video(question)
        scoped = {vid_a} if target == "A" else ({vid_b} if target == "B" else {vid_a, vid_b})
        cand_limit = max(k * settings.hybrid_candidate_multiplier, k)
        dense_idxs = index.dense_rank(question, video_ids=scoped, chunk_types={"body"}, limit=cand_limit)
        bm25_idxs = index.bm25_rank(question, video_ids=scoped, chunk_types={"body"}, limit=cand_limit)
        fused = reciprocal_rank_fusion(
            [str(i) for i in dense_idxs],
            [str(i) for i in bm25_idxs],
            k=settings.rrf_k,
            top_n=k,
        )
        raw = [index.chunks[int(idx_str)] for idx_str, _ in fused]

    rows: list[ChunkRow] = []
    for c in raw:
        label = "A" if c.video_id == vid_a else "B"
        rows.append(
            ChunkRow(
                chunk_id=_chunk_id(c),
                video_id=c.video_id,
                video_label=label,  # type: ignore[typeddict-item]
                text=c.text,
                start_time=float(c.start_time),
                end_time=float(c.end_time),
                chunk_type=c.chunk_type,
            )
        )
    return rows


async def _with_429_retry(coro_factory, *, max_attempts: int = 4) -> Any:
    for attempt in range(max_attempts):
        try:
            return await coro_factory()
        except Exception as exc:
            msg = str(exc).lower()
            status = getattr(exc, "status_code", None)
            is_rate_limit = status == 429 or "429" in msg or "rate limit" in msg
            if not is_rate_limit or attempt == max_attempts - 1:
                raise
            wait_s = 2.0 * (2**attempt)
            print(f"    [429 rate limit] retrying in {wait_s:.0f}s (attempt {attempt + 1}/{max_attempts})")
            await asyncio.sleep(wait_s)
    raise RuntimeError("unreachable")


async def _generate_single_answer(messages: list[dict[str, str]]) -> str:
    tokens: list[str] = []
    async for tok in stream_completion(messages):
        tokens.append(tok)
    return "".join(tokens)


async def generate_answers(
    *,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    seed: int = 42,
) -> dict[str, Any]:
    if not _has_live_groq_key(os.environ.get("GROQ_API_KEY")):
        print("Skipping live generation: GROQ_API_KEY is missing or placeholder.")
        return {
            "generated": 0,
            "skipped": 40,
            "failed": 0,
            "avg_answer_chars": 0.0,
            "avg_citations": 0.0,
            "output_path": str(output_path),
        }

    manifest_rows = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest_by_id = {row["video_id"]: row for row in manifest_rows}
    all_queries = [
        json.loads(line)
        for line in QUERIES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    sample = sample_stratified_queries(all_queries, per_cell=5, seed=seed)

    from app.embeddings import BGEEmbedder

    chunks = _load_or_build_chunks(manifest_rows)
    index = _CorpusIndex(chunks, BGEEmbedder())

    output_path.parent.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    failed_ids: list[str] = []
    total = len(sample)

    for idx, q in enumerate(sample, start=1):
        qid = q["query_id"]
        print(f"[{idx}/{total}] {qid} ({q['split']}/{q['query_class']}): {q['question']}")
        try:
            pred_class: QueryClass = await _with_429_retry(
                lambda q_text=q["question"]: classifier.classify(q_text)
            )
            vid_a = q["video_a_id"]
            vid_b = q["video_b_id"]
            meta_a_row = manifest_by_id[vid_a]
            meta_b_row = manifest_by_id[vid_b]

            meta_a = _manifest_to_video_meta(meta_a_row, "A")
            meta_b = _manifest_to_video_meta(meta_b_row, "B")
            chunk_rows = _retrieve_production_chunks(
                index,
                query_class=pred_class,
                question=q["question"],
                vid_a=vid_a,
                vid_b=vid_b,
            )
            system_prompt = build_system_prompt(
                video_a_meta=meta_a,
                video_b_meta=meta_b,
                chunks=chunk_rows,
            )
            messages = build_messages(
                system_prompt=system_prompt,
                history=[],
                question=q["question"],
            )
            answer = await _with_429_retry(
                lambda msgs=messages: _generate_single_answer(msgs)
            )
            grounding_report = verify_citations(
                answer,
                chunk_rows,
                video_a_duration=meta_a_row.get("duration_seconds"),
                video_b_duration=meta_b_row.get("duration_seconds"),
            )

            records.append(
                {
                    "id": qid,
                    "split": q["split"],
                    "query_class": q["query_class"],
                    "predicted_query_class": pred_class,
                    "question": q["question"],
                    "video_stats": {"A": dict(meta_a), "B": dict(meta_b)},
                    "retrieved_chunks": [
                        {
                            "video_label": c["video_label"],
                            "start_time": c["start_time"],
                            "end_time": c["end_time"],
                            "chunk_type": c["chunk_type"],
                            "text": c["text"],
                        }
                        for c in chunk_rows
                    ],
                    "answer": answer,
                    "grounding": {
                        "verified_citations": grounding_report.verified_citations,
                        "total_citations": grounding_report.total_citations,
                        "invalid_tags": grounding_report.invalid_tags,
                    },
                }
            )
        except Exception as exc:
            failed_ids.append(qid)
            print(f"    [error] {qid} failed: {type(exc).__name__}: {exc}")

    output_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + ("\n" if records else ""),
        encoding="utf-8",
    )

    generated = len(records)
    avg_chars = (
        round(sum(len(r["answer"]) for r in records) / generated, 1) if generated else 0.0
    )
    avg_cits = (
        round(sum(r["grounding"]["total_citations"] for r in records) / generated, 2)
        if generated
        else 0.0
    )
    summary = {
        "generated": generated,
        "skipped": total - generated - len(failed_ids),
        "failed": len(failed_ids),
        "failed_ids": failed_ids,
        "avg_answer_chars": avg_chars,
        "avg_citations": avg_cits,
        "output_path": str(output_path),
    }
    print(
        f"\nSummary: generated={generated}/{total}, failed={len(failed_ids)}, "
        f"avg_answer_chars={avg_chars}, avg_citations={avg_cits}"
    )
    if failed_ids:
        print(f"Failed IDs: {failed_ids}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate CreatorJoy answers on a stratified 40-query sample."
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed for sampling.")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Output JSONL path.",
    )
    args = parser.parse_args()
    asyncio.run(generate_answers(output_path=args.output, seed=args.seed))


if __name__ == "__main__":
    main()
