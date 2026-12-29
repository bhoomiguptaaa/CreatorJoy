"""Export a blind 16-row human audit CSV (4 per query_class, seed=42)."""

from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path
from typing import Any

from eval.run_eval import EVAL_DIR, QUERY_CLASSES

DEFAULT_ANSWERS_PATH = EVAL_DIR / "reports" / "answers_sample.jsonl"
DEFAULT_AUDIT_CSV_PATH = EVAL_DIR / "reports" / "human_audit_sheet.csv"

AUDIT_COLUMNS = [
    "id",
    "query_class",
    "question",
    "context_preview",
    "answer",
    "human_faithful_binary",
    "human_relevance_1_to_5",
    "human_notes",
]


def _format_context_preview(row: dict[str, Any], *, max_chars: int = 500) -> str:
    chunks = row.get("retrieved_chunks") or []
    if not chunks:
        return "(no transcript chunks retrieved — engagement stats only)"
    parts = [
        f"[{c['video_label']}:{int(c['start_time']) // 60}:{int(c['start_time']) % 60:02d}] "
        f"{c['text'].strip()}"
        for c in chunks
    ]
    joined = " | ".join(parts)
    return joined[:max_chars] + ("…" if len(joined) > max_chars else "")


def sample_audit_rows(
    rows: list[dict[str, Any]],
    *,
    per_class: int = 4,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Sample 4 rows per query_class deterministically for blind human review."""
    rng = random.Random(seed)
    sampled: list[dict[str, Any]] = []
    for cls in QUERY_CLASSES:
        candidates = sorted(
            [r for r in rows if r.get("query_class") == cls],
            key=lambda r: str(r["id"]),
        )
        if len(candidates) < per_class:
            raise ValueError(
                f"Need {per_class} answers for {cls}, found {len(candidates)}"
            )
        sampled.extend(rng.sample(candidates, per_class))
    return sampled


def export_audit_sheet(
    *,
    answers_path: Path = DEFAULT_ANSWERS_PATH,
    output_csv: Path = DEFAULT_AUDIT_CSV_PATH,
    per_class: int = 4,
    seed: int = 42,
) -> int:
    """Write blind audit CSV omitting all LLM judge scores and rationales."""
    if not answers_path.exists():
        print(f"Skipping audit sheet export: {answers_path} does not exist.")
        return 0

    rows = [
        json.loads(line)
        for line in answers_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not rows:
        print(f"Skipping audit sheet export: {answers_path} is empty.")
        return 0

    sampled = sample_audit_rows(rows, per_class=per_class, seed=seed)
    output_csv.parent.mkdir(parents=True, exist_ok=True)

    with output_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=AUDIT_COLUMNS)
        writer.writeheader()
        for r in sampled:
            writer.writerow(
                {
                    "id": r["id"],
                    "query_class": r["query_class"],
                    "question": r["question"],
                    "context_preview": _format_context_preview(r),
                    "answer": r.get("answer", ""),
                    "human_faithful_binary": "",
                    "human_relevance_1_to_5": "",
                    "human_notes": "",
                }
            )

    print(f"Exported {len(sampled)} blind audit rows -> {output_csv}")
    return len(sampled)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export blind human audit CSV.")
    parser.add_argument("--answers", type=Path, default=DEFAULT_ANSWERS_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_AUDIT_CSV_PATH)
    parser.add_argument("--per-class", type=int, default=4)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    export_audit_sheet(
        answers_path=args.answers,
        output_csv=args.output,
        per_class=args.per_class,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()
