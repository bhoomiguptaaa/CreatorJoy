"""Unit tests for inline citation parsing and grounding verification."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agent.grounding import (
    count_uncited_claims,
    extract_time_window_seconds,
    parse_citations,
    verify_citations,
    verify_claims_against_citations,
)


def test_parse_citations_supports_mmss_and_hmmss() -> None:
    text = "Hook lands at [A:0:04], mid-roll at [B:12:30], and finale at [A:1:02:05]."
    parsed = parse_citations(text)
    assert [(c.label, c.seconds) for c in parsed] == [
        ("A", 4.0),
        ("B", 750.0),
        ("A", 3725.0),
    ]


def test_verify_citations_accepts_grounded_timestamps() -> None:
    chunks = [
        {"video_label": "A", "start_time": 0.0, "end_time": 5.0},
        {"video_label": "B", "start_time": 60.0, "end_time": 90.0},
    ]
    report = verify_citations(
        "Video A hooks immediately [A:0:03] while Video B builds up [B:1:15].",
        chunks,
        video_a_duration=300,
        video_b_duration=300,
    )
    assert report.total_citations == 2
    assert report.verified_citations == 2
    assert report.unverified_citations == 0
    assert report.grounding_rate == 1.0
    assert report.invalid_tags == []


def test_verify_citations_flags_hallucinated_and_swapped_labels() -> None:
    chunks = [
        {"video_label": "A", "start_time": 30.0, "end_time": 60.0},
    ]
    report = verify_citations(
        "Grounded [A:0:45], swapped label [B:0:45], and past duration [A:9:00].",
        chunks,
        video_a_duration=120,
        video_b_duration=120,
    )
    assert report.total_citations == 3
    assert report.verified_citations == 1
    assert report.unverified_citations == 2
    assert report.verified_tags == ["[A:0:45]"]
    assert report.invalid_tags == ["[B:0:45]", "[A:9:00]"]


def test_verify_citations_handles_zero_citations() -> None:
    report = verify_citations("Video A has a 6.4% engagement rate.", [])
    assert report.total_citations == 0
    assert report.grounding_rate == 1.0


async def test_claim_verifier_accepts_supported_and_catches_false_claim_at_valid_ts() -> None:
    chunks = [
        {
            "video_label": "A",
            "start_time": 0.0,
            "end_time": 30.0,
            "text": "HTML defines the structure of content on a web page.",
        },
        {
            "video_label": "B",
            "start_time": 25.0,
            "end_time": 55.0,
            "text": "CSS selectors target elements and apply cascading rules.",
        },
    ]
    # Both timestamps are structurally valid, but the second claim is hallucinated!
    answer = (
        "HTML defines web page structure [A:0:05]. "
        "Video B compiles CSS directly into WebAssembly [B:0:30]."
    )

    structural = verify_citations(answer, chunks, video_a_duration=150, video_b_duration=150)
    assert structural.verified_citations == 2  # structural check alone passes both!

    mock_payload = json.dumps(
        {
            "verdicts": [
                {
                    "tag": "[A:0:05]",
                    "claim": "HTML defines web page structure [A:0:05].",
                    "verdict": "supported",
                    "reason": "Chunk A explicitly states HTML defines web page structure.",
                },
                {
                    "tag": "[B:0:30]",
                    "claim": "Video B compiles CSS directly into WebAssembly [B:0:30].",
                    "verdict": "unsupported",
                    "reason": "Chunk B discusses CSS selectors and cascading rules, not WebAssembly.",
                },
            ]
        }
    )
    client = MagicMock()
    client.chat.completions.create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=mock_payload))]
        )
    )

    claim_report = await verify_claims_against_citations(answer, chunks, client=client)
    assert claim_report.claim_check_status == "ok"
    assert claim_report.claim_total == 2
    assert claim_report.claim_supported == 1
    assert claim_report.claim_unsupported == 1
    assert claim_report.claim_support_rate == pytest.approx(0.5)
    assert len(claim_report.unsupported_claims) == 1
    assert claim_report.unsupported_claims[0]["tag"] == "[B:0:30]"


async def test_claim_verifier_mixed_verdicts_and_graceful_degradation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunks = [
        {
            "video_label": "A",
            "start_time": 0.0,
            "end_time": 30.0,
            "text": "Python is dynamically typed.",
        }
    ]
    answer = (
        "Python uses dynamic typing [A:0:02]. "
        "It is also the fastest compiled language ever [A:0:10]."
    )

    mixed_payload = json.dumps(
        {
            "verdicts": [
                {
                    "tag": "[A:0:02]",
                    "claim": "Python uses dynamic typing [A:0:02].",
                    "verdict": "supported",
                    "reason": "Matches transcript.",
                },
                {
                    "tag": "[A:0:10]",
                    "claim": "It is also the fastest compiled language ever [A:0:10].",
                    "verdict": "partial",
                    "reason": "Exaggerated claim not supported by chunk.",
                },
            ]
        }
    )
    client_mixed = MagicMock()
    client_mixed.chat.completions.create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=mixed_payload))]
        )
    )
    mixed_report = await verify_claims_against_citations(answer, chunks, client=client_mixed)
    assert mixed_report.claim_total == 2
    assert mixed_report.claim_supported == 1
    assert mixed_report.claim_partial == 1
    assert mixed_report.claim_unsupported == 0
    assert mixed_report.claim_support_rate == pytest.approx(0.5)

    # Malformed JSON -> graceful error fallback
    client_bad = MagicMock()
    client_bad.chat.completions.create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="not json"))]
        )
    )
    bad_report = await verify_claims_against_citations(answer, chunks, client=client_bad)
    assert bad_report.claim_check_status == "error"
    assert bad_report.claim_total == 0

    # Timeout -> graceful error fallback
    client_timeout = MagicMock()
    client_timeout.chat.completions.create = AsyncMock(side_effect=TimeoutError("timed out"))
    timeout_report = await verify_claims_against_citations(
        answer, chunks, client=client_timeout, timeout_seconds=0.1
    )
    assert timeout_report.claim_check_status == "error"

    # Missing API key (client=None) -> graceful skipped fallback
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setattr("app.agent.grounding.settings.groq_api_key", "")
    skipped_report = await verify_claims_against_citations(answer, chunks, client=None)
    assert skipped_report.claim_check_status == "skipped"
    assert skipped_report.claim_support_rate == 1.0


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Compare hooks in the first 5 seconds", (0, 5)),
        ("What happens at 0-5s?", (0, 5)),
        ("Analyze the opening 10s of Video A", (0, 10)),
        ("How do both videos start in the first 15 seconds?", (0, 15)),
        ("Compare 5-15s of both clips", (5, 15)),
        ("Compare the hooks", None),
    ],
)
def test_extract_time_window_seconds(
    question: str, expected: tuple[int, int] | None
) -> None:
    assert extract_time_window_seconds(question) == expected


def test_verify_citations_flags_out_of_window_citations() -> None:
    chunks = [
        {"video_label": "A", "start_time": 0.0, "end_time": 15.0},
        {"video_label": "B", "start_time": 0.0, "end_time": 15.0},
    ]
    report = verify_citations(
        "Video A hooks fast [A:0:03], while Video B pivots later [B:0:12].",
        chunks,
        video_a_duration=120,
        video_b_duration=120,
        window_seconds=(0, 5),
    )
    assert report.window_seconds == [0, 5]
    assert report.out_of_window_citations == ["[B:0:12]"]
    assert report.verified_citations == 2


def test_count_uncited_claims_detects_missing_timestamps_and_ignores_headers_stats() -> None:
    chunks = [{"video_label": "A", "start_time": 0.0, "end_time": 30.0}]
    answer = (
        "## Hook Comparison\n"
        "- Observed Evidence\n"
        "- Video A opens with a bold contrarian statement that immediately sets tension for viewers.\n"
        "- Video B explains its workflow clearly with live code examples [B:0:10].\n"
        "- Video A has 812,000 views and a 4.32% engagement rate.\n"
        "- Missing Data: CTR and retention curves are unavailable."
    )
    assert count_uncited_claims(answer, chunks) == 1
    report = verify_citations(answer, chunks)
    assert report.uncited_claims == 1

    # Stats-only queries without transcript chunks should yield 0 uncited claims
    assert count_uncited_claims(answer, []) == 0
