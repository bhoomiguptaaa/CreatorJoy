"""LLM-as-a-judge evaluation for generated CreatorJoy answers.

Scores each answer in ``apps/api/eval/reports/answers_sample.jsonl`` for:
  - Faithfulness (0.0-1.0) via atomic claim extraction against retrieved chunks + stats
  - Relevance (1-5 int) with a 1-sentence rationale

Saves full aggregated results to ``apps/api/eval/reports/answer_eval.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

for _env_path in (Path("apps/api/.env"), Path(".env")):
    if _env_path.exists():
        load_dotenv(_env_path, override=False)

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/creatorjoy_eval")
_REAL_GROQ_KEY = os.environ.get("GROQ_API_KEY", "").strip()
if not _REAL_GROQ_KEY:
    os.environ["GROQ_API_KEY"] = "gsk_eval_placeholder"

from groq import AsyncGroq  # noqa: E402

from app.config import settings  # noqa: E402
from eval.run_eval import EVAL_DIR, MANIFEST_PATH, QUERIES_PATH, QUERY_CLASSES  # noqa: E402

DEFAULT_ANSWERS_PATH = EVAL_DIR / "reports" / "answers_sample.jsonl"
DEFAULT_OUTPUT_PATH = EVAL_DIR / "reports" / "answer_eval.json"
_PLACEHOLDER_PREFIXES = ("gsk_test", "gsk_eval", "gsk_ci", "gsk_xxx")
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_JUDGE_SYSTEM_PROMPT = """You are a strict, impartial evaluator auditing an AI video comparison assistant.
Respond ONLY with a valid JSON object matching this exact schema:
{
  "claims": [
    {"claim": "<short atomic factual claim from the answer>", "supported": true}
  ],
  "relevance": 4,
  "relevance_rationale": "<one concise sentence explaining relevance, completeness, and A/B scope>"
}

Rules:
1. Extract EVERY concrete factual or numeric claim from the Assistant Answer into "claims".
2. Mark "supported": true ONLY if the claim is directly entailed by the provided Video Stats or Retrieved Transcript Excerpts. If it extrapolates, invents numbers, swaps Video A and Video B, or lacks evidence in the provided context, mark "supported": false.
3. Score "relevance" as an integer from 1 to 5:
   - 5: Directly, completely answers the question with proper Video A/B scope.
   - 4: Mostly complete and accurate scope, minor omissions.
   - 3: Partially answers or slightly off-scope.
   - 2: Weak, mostly generic, or wrong A/B focus.
   - 1: Off-topic, fails to answer, or refuses despite available evidence.
4. Keep "relevance_rationale" to a single sentence. Output JSON only."""


def _has_live_groq_key(key: str | None = None) -> bool:
    val = (key if key is not None else _REAL_GROQ_KEY).strip()
    if not val:
        return False
    return not any(val.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


def parse_judge_json(raw_text: str) -> dict[str, Any]:
    """Parse and validate strict JSON output from the LLM judge."""
    cleaned = _FENCE_RE.sub("", raw_text.strip()).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("No JSON object found in judge response") from None
        try:
            data = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed JSON in judge response: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("Judge output must be a JSON object")

    raw_claims = data.get("claims")
    if not isinstance(raw_claims, list):
        raise ValueError("Judge output missing 'claims' list")

    normalized_claims: list[dict[str, Any]] = []
    for item in raw_claims:
        if not isinstance(item, dict):
            raise ValueError("Each claim entry must be an object")
        claim_text = str(item.get("claim", "")).strip()
        if not claim_text:
            continue
        supported = bool(item.get("supported"))
        normalized_claims.append({"claim": claim_text, "supported": supported})

    raw_rel = data.get("relevance")
    if isinstance(raw_rel, bool) or not isinstance(raw_rel, (int, float)):
        raise ValueError("Judge output missing numeric 'relevance'")
    rel_int = int(round(raw_rel))
    if not 1 <= rel_int <= 5:
        raise ValueError(f"Relevance score out of bounds [1, 5]: {raw_rel}")

    rationale = str(data.get("relevance_rationale") or "").strip()
    if not rationale:
        raise ValueError("Judge output missing 'relevance_rationale'")

    return {
        "claims": normalized_claims,
        "relevance": rel_int,
        "relevance_rationale": rationale,
    }


def compute_faithfulness(claims: Sequence[Mapping[str, Any]]) -> tuple[float, list[str]]:
    """Return (supported_claims / total_claims, unsupported_claim_texts)."""
    if not claims:
        return 1.0, []
    supported = sum(1 for c in claims if bool(c.get("supported")))
    unsupported = [
        str(c.get("claim", "")).strip()
        for c in claims
        if not bool(c.get("supported")) and str(c.get("claim", "")).strip()
    ]
    return round(supported / len(claims), 4), unsupported


def _mean(vals: Sequence[float]) -> float:
    return round(sum(vals) / len(vals), 4) if vals else 0.0


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    den_x = math.sqrt(sum((x - mx) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - my) ** 2 for y in ys))
    if den_x <= 1e-12 or den_y <= 1e-12:
        return None
    return round(num / (den_x * den_y), 4)


def _summarize_slice(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {
            "count": 0,
            "mean_faithfulness": 0.0,
            "mean_relevance": 0.0,
            "pct_zero_unsupported": 0.0,
            "mean_citation_grounding_rate": None,
        }
    faiths = [float(r["faithfulness"]) for r in rows]
    rels = [float(r["relevance"]) for r in rows]
    zero_unsup = sum(1 for r in rows if len(r.get("unsupported_claims", [])) == 0)
    cited_rates = [
        float(r["citation_grounding_rate"])
        for r in rows
        if r.get("citation_grounding_rate") is not None
    ]
    return {
        "count": len(rows),
        "mean_faithfulness": _mean(faiths),
        "mean_relevance": _mean(rels),
        "pct_zero_unsupported": round(zero_unsup / len(rows) * 100.0, 1),
        "mean_citation_grounding_rate": _mean(cited_rates) if cited_rates else None,
    }


def aggregate_judge_results(scored_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate faithfulness, relevance, split deltas, and grounding correlation."""
    valid_rows = [r for r in scored_rows if not r.get("judge_error")]
    by_class = {
        cls: _summarize_slice([r for r in valid_rows if r.get("query_class") == cls])
        for cls in QUERY_CLASSES
    }
    by_split = {
        sp: _summarize_slice([r for r in valid_rows if r.get("split") == sp])
        for sp in ("dev", "test")
        if any(r.get("split") == sp for r in valid_rows)
    }

    dev_to_test_delta: dict[str, float] | None = None
    if "dev" in by_split and "test" in by_split:
        dev_to_test_delta = {
            k: round(float(by_split["test"][k]) - float(by_split["dev"][k]), 4)
            for k in ("mean_faithfulness", "mean_relevance", "pct_zero_unsupported")
        }

    cited_rows = [r for r in valid_rows if r.get("citation_grounding_rate") is not None]
    corr = _pearson(
        [float(r["faithfulness"]) for r in cited_rows],
        [float(r["citation_grounding_rate"]) for r in cited_rows],
    )
    fully_grounded = [
        float(r["faithfulness"])
        for r in cited_rows
        if float(r["citation_grounding_rate"]) >= 0.9999
    ]
    partially_grounded = [
        float(r["faithfulness"])
        for r in cited_rows
        if float(r["citation_grounding_rate"]) < 0.9999
    ]

    lowest = sorted(
        valid_rows,
        key=lambda r: (float(r["faithfulness"]), float(r["relevance"]), str(r["id"])),
    )[:5]

    return {
        "scored_count": len(valid_rows),
        "error_count": len(scored_rows) - len(valid_rows),
        "overall": _summarize_slice(valid_rows),
        "by_class": by_class,
        "by_split": by_split,
        "dev_to_test_delta": dev_to_test_delta,
        "grounding_comparison": {
            "cited_answer_count": len(cited_rows),
            "pearson_faithfulness_vs_grounding": corr,
            "mean_faithfulness_when_fully_grounded": (
                _mean(fully_grounded) if fully_grounded else None
            ),
            "mean_faithfulness_when_unverified_citations": (
                _mean(partially_grounded) if partially_grounded else None
            ),
        },
        "lowest_scoring_answers": [
            {
                "id": r["id"],
                "split": r.get("split"),
                "query_class": r.get("query_class"),
                "question": r.get("question"),
                "faithfulness": r["faithfulness"],
                "relevance": r["relevance"],
                "unsupported_claims": r.get("unsupported_claims", []),
                "relevance_rationale": r.get("relevance_rationale", ""),
            }
            for r in lowest
        ],
        "records": list(scored_rows),
    }


def _build_stats_fallback_lookup() -> dict[str, dict[str, Any]]:
    if not MANIFEST_PATH.exists() or not QUERIES_PATH.exists():
        return {}
    manifest = {
        row["video_id"]: row
        for row in json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    }
    lookup: dict[str, dict[str, Any]] = {}
    for line in QUERIES_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        q = json.loads(line)
        stats_pair: dict[str, Any] = {}
        for label, key in (("A", "video_a_id"), ("B", "video_b_id")):
            row = manifest.get(q[key], {})
            views = int(row.get("view_count") or 0)
            likes = int(row.get("like_count") or 0)
            comments = int(row.get("comment_count") or 0)
            er = ((likes + comments) / views * 100.0) if views > 0 else 0.0
            stats_pair[label] = {
                "video_id": q[key],
                "title": row.get("title"),
                "channel_name": row.get("channel_name"),
                "view_count": views,
                "like_count": likes,
                "comment_count": comments,
                "engagement_rate": round(er, 6),
                "duration_seconds": row.get("duration_seconds"),
            }
        lookup[q["query_id"]] = stats_pair
    return lookup


def _format_judge_user_prompt(
    row: Mapping[str, Any], video_stats: Mapping[str, Any]
) -> str:
    chunks = row.get("retrieved_chunks") or []
    chunks_text = (
        "\n".join(
            f"[{c['video_label']}:{int(c['start_time']) // 60}:{int(c['start_time']) % 60:02d}-"
            f"{int(c['end_time']) // 60}:{int(c['end_time']) % 60:02d} ({c['chunk_type']})] {c['text']}"
            for c in chunks
        )
        if chunks
        else "(none — engagement stats only)"
    )
    return (
        f"Query Class: {row.get('query_class')}\n"
        f"Question: {row.get('question')}\n\n"
        f"Video Stats:\n{json.dumps(video_stats, indent=2, ensure_ascii=False)}\n\n"
        f"Retrieved Transcript Excerpts:\n{chunks_text}\n\n"
        f"Assistant Answer:\n{row.get('answer', '')}"
    )


async def score_answer_row(
    client: AsyncGroq,
    row: Mapping[str, Any],
    video_stats: Mapping[str, Any],
    *,
    model: str,
    max_attempts: int = 3,
) -> dict[str, Any]:
    """Judge one generated answer row with 429 + malformed-JSON retry handling."""
    user_prompt = _format_judge_user_prompt(row, video_stats)
    last_error: str | None = None

    for attempt in range(max_attempts):
        try:
            resp = await client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.0,
                extra_body={"max_completion_tokens": 1024, "reasoning_effort": "low"},
            )
            raw_content = resp.choices[0].message.content or ""
            parsed = parse_judge_json(raw_content)
            faithfulness, unsupported = compute_faithfulness(parsed["claims"])
            grounding = row.get("grounding") or {}
            total_cits = int(grounding.get("total_citations") or 0)
            verified_cits = int(grounding.get("verified_citations") or 0)
            grounding_rate = (
                round(verified_cits / total_cits, 4) if total_cits > 0 else None
            )
            return {
                "id": row["id"],
                "split": row.get("split"),
                "query_class": row.get("query_class"),
                "question": row.get("question"),
                "claims": parsed["claims"],
                "total_claims": len(parsed["claims"]),
                "supported_claims": len(parsed["claims"]) - len(unsupported),
                "unsupported_claims": unsupported,
                "faithfulness": faithfulness,
                "relevance": parsed["relevance"],
                "relevance_rationale": parsed["relevance_rationale"],
                "citation_grounding_rate": grounding_rate,
                "judge_error": None,
            }
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            msg = str(exc).lower()
            status = getattr(exc, "status_code", None)
            is_rate_limit = status == 429 or "429" in msg or "rate limit" in msg
            if attempt < max_attempts - 1:
                if is_rate_limit:
                    await asyncio.sleep(2.0 * (2**attempt))
                continue

    return {
        "id": row["id"],
        "split": row.get("split"),
        "query_class": row.get("query_class"),
        "question": row.get("question"),
        "claims": [],
        "total_claims": 0,
        "supported_claims": 0,
        "unsupported_claims": [],
        "faithfulness": 0.0,
        "relevance": 1,
        "relevance_rationale": "",
        "citation_grounding_rate": None,
        "judge_error": last_error or "unknown judge error",
    }


async def run_judge(
    *,
    answers_path: Path = DEFAULT_ANSWERS_PATH,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    model: str = settings.groq_llm_model,
) -> dict[str, Any] | None:
    if not _has_live_groq_key(os.environ.get("GROQ_API_KEY")):
        print("Skipping LLM judge: GROQ_API_KEY is missing or placeholder.")
        return None
    if not answers_path.exists():
        print(f"Skipping LLM judge: {answers_path} does not exist.")
        return None

    rows = [
        json.loads(line)
        for line in answers_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not rows:
        print(f"Skipping LLM judge: {answers_path} is empty.")
        return None

    fallback_stats = _build_stats_fallback_lookup()
    client = AsyncGroq(api_key=os.environ["GROQ_API_KEY"])
    scored: list[dict[str, Any]] = []
    total = len(rows)

    for idx, row in enumerate(rows, start=1):
        print(f"[{idx}/{total}] Judging {row['id']} ({row.get('query_class')})")
        vstats = row.get("video_stats") or fallback_stats.get(row["id"], {})
        scored.append(await score_answer_row(client, row, vstats, model=model))

    report = {
        "judge_model": model,
        **aggregate_judge_results(scored),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print_markdown_summary(report)
    return report


def print_markdown_summary(report: Mapping[str, Any]) -> None:
    """Print a concise Markdown summary table for answer-level judge results."""
    overall = report["overall"]
    print(
        f"\nJudge Model: `{report.get('judge_model')}` | "
        f"Scored: {report['scored_count']} (errors: {report['error_count']})\n"
    )
    print("### Overall & Per-Class Answer Evaluation")
    print("| Slice | Count | Mean Faithfulness | Mean Relevance (1-5) | Zero Unsupported (%) | Citation Grounding |")
    print("|---|---:|---:|---:|---:|---:|")
    ov_cit = (
        f"{overall['mean_citation_grounding_rate']:.4f}"
        if overall.get("mean_citation_grounding_rate") is not None
        else "—"
    )
    print(
        f"| **Overall** | {overall['count']} | **{overall['mean_faithfulness']:.4f}** | "
        f"**{overall['mean_relevance']:.2f}** | **{overall['pct_zero_unsupported']:.1f}%** | {ov_cit} |"
    )
    for cls in QUERY_CLASSES:
        row = report["by_class"][cls]
        cit = (
            f"{row['mean_citation_grounding_rate']:.4f}"
            if row.get("mean_citation_grounding_rate") is not None
            else "—"
        )
        print(
            f"| `{cls}` | {row['count']} | {row['mean_faithfulness']:.4f} | "
            f"{row['mean_relevance']:.2f} | {row['pct_zero_unsupported']:.1f}% | {cit} |"
        )

    delta = report.get("dev_to_test_delta")
    if delta is not None:
        dev_m = report["by_split"]["dev"]
        test_m = report["by_split"]["test"]
        print("\n### Dev vs Test Delta")
        print("| Metric | Dev | Test | Delta (Test - Dev) |")
        print("|---|---:|---:|---:|")
        print(
            f"| Mean Faithfulness | {dev_m['mean_faithfulness']:.4f} | "
            f"{test_m['mean_faithfulness']:.4f} | {delta['mean_faithfulness']:+.4f} |"
        )
        print(
            f"| Mean Relevance (1-5) | {dev_m['mean_relevance']:.2f} | "
            f"{test_m['mean_relevance']:.2f} | {delta['mean_relevance']:+.2f} |"
        )
        print(
            f"| Zero Unsupported (%) | {dev_m['pct_zero_unsupported']:.1f}% | "
            f"{test_m['pct_zero_unsupported']:.1f}% | {delta['pct_zero_unsupported']:+.1f}% |"
        )

    gc = report.get("grounding_comparison", {})
    print(
        f"\nGrounding Comparison (n={gc.get('cited_answer_count', 0)} cited answers): "
        f"Pearson r={gc.get('pearson_faithfulness_vs_grounding')}, "
        f"faithfulness(100% grounded)={gc.get('mean_faithfulness_when_fully_grounded')}, "
        f"faithfulness(unverified)={gc.get('mean_faithfulness_when_unverified_citations')}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run LLM-as-a-judge over answers_sample.jsonl.")
    parser.add_argument("--answers", type=Path, default=DEFAULT_ANSWERS_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--model", type=str, default=settings.groq_llm_model)
    args = parser.parse_args()
    asyncio.run(run_judge(answers_path=args.answers, output_path=args.output, model=args.model))


if __name__ == "__main__":
    main()
