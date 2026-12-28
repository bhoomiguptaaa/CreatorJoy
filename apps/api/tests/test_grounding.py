"""Unit tests for inline citation parsing and grounding verification."""

from __future__ import annotations

from app.agent.grounding import parse_citations, verify_citations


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
