"""Compute human-vs-LLM judge agreement from human_audit_sheet.csv and answer_eval.json."""

from __future__ import annotations

import argparse
import csv
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from eval.run_eval import EVAL_DIR

DEFAULT_AUDIT_CSV_PATH = EVAL_DIR / "reports" / "human_audit_sheet.csv"
DEFAULT_EVAL_JSON_PATH = EVAL_DIR / "reports" / "answer_eval.json"


def _parse_binary(raw: Any) -> int | None:
    text = str(raw if raw is not None else "").strip().lower()
    if text in {"1", "true", "yes", "y"}:
        return 1
    if text in {"0", "false", "no", "n"}:
        return 0
    return None


def _parse_relevance(raw: Any) -> int | None:
    text = str(raw if raw is not None else "").strip()
    if not text:
        return None
    try:
        val = int(round(float(text)))
    except ValueError:
        return None
    return val if 1 <= val <= 5 else None


def cohens_kappa(y_human: Sequence[int], y_judge: Sequence[int]) -> float:
    """Compute binary Cohen's kappa over {0, 1} labels."""
    if len(y_human) != len(y_judge):
        raise ValueError("y_human and y_judge must have equal length")
    n = len(y_human)
    if n == 0:
        return 0.0

    tp = sum(1 for h, j in zip(y_human, y_judge, strict=True) if h == 1 and j == 1)
    tn = sum(1 for h, j in zip(y_human, y_judge, strict=True) if h == 0 and j == 0)
    fp = sum(1 for h, j in zip(y_human, y_judge, strict=True) if h == 0 and j == 1)
    fn = sum(1 for h, j in zip(y_human, y_judge, strict=True) if h == 1 and j == 0)

    po = (tp + tn) / n
    pe = (((tp + fn) * (tp + fp)) + ((tn + fp) * (tn + fn))) / (n * n)
    if pe >= 1.0 - 1e-12:
        return 1.0 if po >= 1.0 - 1e-12 else 0.0
    return round((po - pe) / (1.0 - pe), 4)


def compute_agreement(
    audit_rows: Sequence[Mapping[str, Any]],
    judge_records_by_id: Mapping[str, Mapping[str, Any]],
    *,
    faithfulness_threshold: float = 0.8,
) -> dict[str, Any]:
    """Join completed human audit rows with LLM judge scores by id."""
    human_faith: list[int] = []
    judge_faith_bin: list[int] = []
    human_rel: list[int] = []
    judge_rel: list[int] = []
    disagreements: list[dict[str, Any]] = []

    for row in audit_rows:
        qid = str(row.get("id", "")).strip()
        jrow = judge_records_by_id.get(qid)
        if not jrow or jrow.get("judge_error"):
            continue

        hf = _parse_binary(row.get("human_faithful_binary"))
        hr = _parse_relevance(row.get("human_relevance_1_to_5"))
        if hf is None or hr is None:
            continue

        jf_score = float(jrow["faithfulness"])
        jf_bin = 1 if jf_score >= faithfulness_threshold else 0
        jr = int(jrow["relevance"])

        human_faith.append(hf)
        judge_faith_bin.append(jf_bin)
        human_rel.append(hr)
        judge_rel.append(jr)

        rel_diff = abs(hr - jr)
        faith_mismatch = hf != jf_bin
        if faith_mismatch or rel_diff > 0:
            disagreements.append(
                {
                    "id": qid,
                    "query_class": row.get("query_class") or jrow.get("query_class"),
                    "question": row.get("question") or jrow.get("question"),
                    "human_faithful": hf,
                    "judge_faithful_score": jf_score,
                    "judge_faithful_binary": jf_bin,
                    "human_relevance": hr,
                    "judge_relevance": jr,
                    "relevance_abs_diff": rel_diff,
                    "human_notes": str(row.get("human_notes") or "").strip(),
                }
            )

    n = len(human_faith)
    if n == 0:
        return {
            "paired_count": 0,
            "faithfulness_exact_agreement": 0.0,
            "faithfulness_cohens_kappa": 0.0,
            "relevance_exact_match_pct": 0.0,
            "relevance_within_1_pct": 0.0,
            "relevance_mae": 0.0,
            "top_disagreements": [],
        }

    exact_faith = sum(1 for h, j in zip(human_faith, judge_faith_bin, strict=True) if h == j) / n
    kappa = cohens_kappa(human_faith, judge_faith_bin)
    rel_exact = sum(1 for h, j in zip(human_rel, judge_rel, strict=True) if h == j) / n * 100.0
    rel_within_1 = sum(1 for h, j in zip(human_rel, judge_rel, strict=True) if abs(h - j) <= 1) / n * 100.0
    rel_mae = sum(abs(h - j) for h, j in zip(human_rel, judge_rel, strict=True)) / n

    disagreements.sort(
        key=lambda d: (
            0 if d["human_faithful"] != d["judge_faithful_binary"] else 1,
            -int(d["relevance_abs_diff"]),
            str(d["id"]),
        )
    )

    return {
        "paired_count": n,
        "faithfulness_exact_agreement": round(exact_faith, 4),
        "faithfulness_cohens_kappa": kappa,
        "relevance_exact_match_pct": round(rel_exact, 1),
        "relevance_within_1_pct": round(rel_within_1, 1),
        "relevance_mae": round(rel_mae, 4),
        "top_disagreements": disagreements[:5],
    }


def run_agreement(
    *,
    audit_csv: Path = DEFAULT_AUDIT_CSV_PATH,
    eval_json: Path = DEFAULT_EVAL_JSON_PATH,
) -> dict[str, Any] | None:
    if not audit_csv.exists() or not eval_json.exists():
        print(
            f"Skipping agreement check: missing {audit_csv if not audit_csv.exists() else eval_json}"
        )
        return None

    with audit_csv.open("r", newline="", encoding="utf-8") as fh:
        audit_rows = list(csv.DictReader(fh))
    eval_data = json.loads(eval_json.read_text(encoding="utf-8"))
    by_id = {str(r["id"]): r for r in eval_data.get("records", [])}

    result = compute_agreement(audit_rows, by_id)
    print(json.dumps(result, indent=2))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute human vs LLM judge agreement.")
    parser.add_argument("--audit-csv", type=Path, default=DEFAULT_AUDIT_CSV_PATH)
    parser.add_argument("--eval-json", type=Path, default=DEFAULT_EVAL_JSON_PATH)
    args = parser.parse_args()
    run_agreement(audit_csv=args.audit_csv, eval_json=args.eval_json)


if __name__ == "__main__":
    main()
