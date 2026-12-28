"""Unit tests for hybrid query classification and target-video scoping."""

from __future__ import annotations

import pytest

from app.agent import classifier


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Compare the hooks in the first 5 seconds", "hook"),
        ("What happens in the first 15 seconds of both videos?", "hook"),
        ("Compare follower counts between both channels", "engagement_stats"),
        ("Which video has better pacing and editing cuts?", "comparison"),
        ("How strong is the intro of Video A?", "hook"),
        ("What happens at the opening of both videos?", "hook"),
        ("What is the engagement rate of each video?", "engagement_stats"),
        ("Compare the views and likes of Video A and Video B", "engagement_stats"),
        ("Who is the creator of Video B?", "engagement_stats"),
        ("Why did Video A get more views than Video B?", "comparison"),
        ("Why did Video A outperform Video B?", "comparison"),
        ("What is the difference between their storytelling styles?", "comparison"),
        ("Suggest improvements for Video B based on Video A", "comparison"),
        ("What did the creator say about productivity in Video A?", None),
        ("Summarize the sponsor segment in the second video", None),
    ],
)
def test_classify_heuristic(question: str, expected: str | None) -> None:
    assert classifier.classify_heuristic(question) == expected


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What did Video A say about lighting?", "A"),
        ("Summarize the first video's sponsor pitch", "A"),
        ("What camera did Video B recommend?", "B"),
        ("How does the second video handle pacing?", "B"),
        ("Compare Video A and Video B pacing", None),
        ("What tools were mentioned?", None),
    ],
)
def test_detect_target_video(question: str, expected: str | None) -> None:
    assert classifier.detect_target_video(question) == expected


async def test_classify_uses_llm_fallback_when_heuristic_misses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called_with: list[str] = []

    async def fake_llm(question: str) -> str:
        called_with.append(question)
        return "single_video"

    monkeypatch.setattr(classifier, "classify_llm", fake_llm)

    result = await classifier.classify("What framework did they demo at the end?")
    assert result == "single_video"
    assert called_with == ["What framework did they demo at the end?"]


async def test_classify_skips_llm_when_heuristic_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_if_called(question: str) -> str:
        raise AssertionError(f"LLM fallback should not run for {question!r}")

    monkeypatch.setattr(classifier, "classify_llm", fail_if_called)

    result = await classifier.classify("Compare the hooks in the first 5 seconds")
    assert result == "hook"
