"""Unit tests for LLM-as-a-judge parsing, aggregation, blind audit export, and agreement."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from eval.export_audit_sheet import AUDIT_COLUMNS, export_audit_sheet
from eval.judge import (
    aggregate_judge_results,
    compute_faithfulness,
    parse_judge_json,
    run_judge,
    score_answer_row,
)
from eval.judge_agreement import cohens_kappa, compute_agreement


def test_parse_judge_json_handles_fenced_and_malformed_responses() -> None:
    fenced = """```json
    {
      "claims": [
        {"claim": "Video A uses React", "supported": true},
        {"claim": "Video A has 10M views", "supported": false}
      ],
      "relevance": 4,
      "relevance_rationale": "Accurate summary with one unsupported numeric claim."
    }
    ```"""
    parsed = parse_judge_json(fenced)
    assert len(parsed["claims"]) == 2
    assert parsed["relevance"] == 4
    assert "Accurate summary" in parsed["relevance_rationale"]

    with pytest.raises(ValueError, match="No JSON object"):
        parse_judge_json("I cannot output JSON right now.")

    with pytest.raises(ValueError, match="Malformed JSON"):
        parse_judge_json("{bad json}")

    with pytest.raises(ValueError, match="out of bounds"):
        parse_judge_json(
            json.dumps(
                {
                    "claims": [],
                    "relevance": 6,
                    "relevance_rationale": "Too high.",
                }
            )
        )


def test_compute_faithfulness_and_aggregation() -> None:
    score, unsup = compute_faithfulness(
        [
            {"claim": "C1", "supported": True},
            {"claim": "C2", "supported": False},
            {"claim": "C3", "supported": True},
        ]
    )
    assert score == pytest.approx(0.6667)
    assert unsup == ["C2"]
    assert compute_faithfulness([]) == (1.0, [])

    rows = [
        {
            "id": "D1_01",
            "split": "dev",
            "query_class": "hook",
            "question": "Compare hooks",
            "faithfulness": 1.0,
            "relevance": 5,
            "unsupported_claims": [],
            "citation_grounding_rate": 1.0,
            "relevance_rationale": "Great",
        },
        {
            "id": "E1_09",
            "split": "test",
            "query_class": "comparison",
            "question": "Compare topics",
            "faithfulness": 0.5,
            "relevance": 3,
            "unsupported_claims": ["Invented metric"],
            "citation_grounding_rate": 0.5,
            "relevance_rationale": "One claim unsupported.",
        },
        {
            "id": "E2_05",
            "split": "test",
            "query_class": "engagement_stats",
            "question": "Engagement rate?",
            "faithfulness": 1.0,
            "relevance": 5,
            "unsupported_claims": [],
            "citation_grounding_rate": None,
            "relevance_rationale": "Exact stats.",
        },
    ]
    report = aggregate_judge_results(rows)
    assert report["scored_count"] == 3
    assert report["overall"]["mean_faithfulness"] == pytest.approx(0.8333)
    assert report["overall"]["pct_zero_unsupported"] == pytest.approx(66.7)
    assert report["dev_to_test_delta"]["mean_faithfulness"] == pytest.approx(-0.25)
    assert report["grounding_comparison"]["pearson_faithfulness_vs_grounding"] == pytest.approx(1.0)
    assert report["lowest_scoring_answers"][0]["id"] == "E1_09"

    from eval.judge import print_markdown_summary

    print_markdown_summary({"judge_model": "openai/gpt-oss-120b", **report})


async def test_score_answer_row_handles_malformed_and_uses_strict_params(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    good_payload = json.dumps(
        {
            "claims": [{"claim": "Hooks open fast", "supported": True}],
            "relevance": 5,
            "relevance_rationale": "Directly answers the hook question.",
        }
    )
    bad_resp = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="not json"))]
    )
    good_resp = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=good_payload))]
    )

    client = MagicMock()
    client.chat.completions.create = AsyncMock(side_effect=[bad_resp, good_resp])

    row = {
        "id": "D1_01",
        "split": "dev",
        "query_class": "hook",
        "question": "Compare hooks",
        "retrieved_chunks": [
            {
                "video_label": "A",
                "start_time": 0.0,
                "end_time": 5.0,
                "chunk_type": "intro_5s",
                "text": "React builds UIs.",
            }
        ],
        "answer": "Video A opens quickly [A:0:00].",
        "grounding": {"verified_citations": 1, "total_citations": 1, "invalid_tags": []},
    }
    scored = await score_answer_row(
        client,
        row,
        {"A": {"view_count": 100}, "B": {"view_count": 200}},
        model="openai/gpt-oss-120b",
    )
    assert scored["judge_error"] is None
    assert scored["faithfulness"] == 1.0
    assert scored["relevance"] == 5
    call_kwargs = client.chat.completions.create.call_args.kwargs
    assert call_kwargs["temperature"] == 0.0
    assert call_kwargs["extra_body"]["reasoning_effort"] == "low"

    # Persistent malformed output yields judge_error instead of crashing
    failing_client = MagicMock()
    failing_client.chat.completions.create = AsyncMock(return_value=bad_resp)
    failed = await score_answer_row(
        failing_client, row, {}, model="openai/gpt-oss-120b", max_attempts=2
    )
    assert failed["judge_error"] is not None

    monkeypatch.setenv("GROQ_API_KEY", "")
    assert await run_judge(answers_path=tmp_path / "missing.jsonl") is None


def test_export_audit_sheet_and_agreement_metrics(tmp_path: Path) -> None:
    answers_path = tmp_path / "answers_sample.jsonl"
    audit_csv = tmp_path / "human_audit_sheet.csv"

    rows = []
    for cls in ("hook", "engagement_stats", "comparison", "single_video"):
        for idx in range(5):
            rows.append(
                {
                    "id": f"{cls}_{idx}",
                    "split": "dev",
                    "query_class": cls,
                    "question": f"Question {cls} {idx}",
                    "retrieved_chunks": [],
                    "answer": f"Answer {cls} {idx}",
                    "grounding": {"verified_citations": 0, "total_citations": 0, "invalid_tags": []},
                }
            )
    answers_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    count = export_audit_sheet(answers_path=answers_path, output_csv=audit_csv, per_class=4, seed=42)
    assert count == 16

    with audit_csv.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == AUDIT_COLUMNS
        csv_rows = list(reader)
    assert len(csv_rows) == 16
    assert all(r["human_faithful_binary"] == "" for r in csv_rows)

    # Cohen's kappa and agreement calculations
    assert cohens_kappa([1, 1, 0, 0], [1, 1, 0, 0]) == 1.0
    assert cohens_kappa([1, 0, 1, 0], [1, 1, 0, 0]) == pytest.approx(0.0)

    audit_completed = [
        {"id": "q1", "query_class": "hook", "question": "Q1", "human_faithful_binary": "1", "human_relevance_1_to_5": "5", "human_notes": ""},
        {"id": "q2", "query_class": "comparison", "question": "Q2", "human_faithful_binary": "0", "human_relevance_1_to_5": "2", "human_notes": "Hallucinated"},
        {"id": "q3", "query_class": "single_video", "question": "Q3", "human_faithful_binary": "1", "human_relevance_1_to_5": "4", "human_notes": ""},
        {"id": "q4", "query_class": "engagement_stats", "question": "Q4", "human_faithful_binary": "0", "human_relevance_1_to_5": "3", "human_notes": ""},
    ]
    judge_by_id = {
        "q1": {"id": "q1", "faithfulness": 0.9, "relevance": 5, "judge_error": None},
        "q2": {"id": "q2", "faithfulness": 0.5, "relevance": 3, "judge_error": None},
        "q3": {"id": "q3", "faithfulness": 0.8, "relevance": 4, "judge_error": None},
        "q4": {"id": "q4", "faithfulness": 0.85, "relevance": 4, "judge_error": None},
    }
    agreement = compute_agreement(audit_completed, judge_by_id, faithfulness_threshold=0.8)
    assert agreement["paired_count"] == 4
    assert agreement["faithfulness_exact_agreement"] == pytest.approx(0.75)
    assert agreement["faithfulness_cohens_kappa"] == pytest.approx(0.5)
    assert agreement["relevance_exact_match_pct"] == pytest.approx(50.0)
    assert agreement["relevance_within_1_pct"] == pytest.approx(100.0)
    assert agreement["relevance_mae"] == pytest.approx(0.5)
    assert agreement["top_disagreements"][0]["id"] == "q4"
