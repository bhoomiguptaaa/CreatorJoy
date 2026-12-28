"""Unit tests for timestamp-aware transcript chunking."""

from __future__ import annotations

from app.services.chunker import chunk_transcript
from app.services.transcripts import TranscriptSegment


def _make_segments(count: int, step: float = 5.0) -> list[TranscriptSegment]:
    return [
        TranscriptSegment(
            text=f"segment {i} at {int(i * step)}s",
            start=i * step,
            duration=step,
        )
        for i in range(count)
    ]


def test_chunk_transcript_empty_returns_empty() -> None:
    assert chunk_transcript([], video_id="vid12345678") == []


def test_chunk_transcript_emits_deterministic_intro_and_overlapping_body() -> None:
    segments = _make_segments(14, step=5.0)  # 0s..70s
    chunks = chunk_transcript(segments, video_id="vid12345678")

    intro_5s = [c for c in chunks if c.chunk_type == "intro_5s"]
    intro_15s = [c for c in chunks if c.chunk_type == "intro_15s"]
    body = [c for c in chunks if c.chunk_type == "body"]

    assert len(intro_5s) == 1
    assert intro_5s[0].start_time == 0.0
    assert intro_5s[0].end_time == 5.0
    assert "segment 0" in intro_5s[0].text
    assert "segment 1" not in intro_5s[0].text

    assert len(intro_15s) == 1
    assert intro_15s[0].start_time == 0.0
    assert intro_15s[0].end_time == 15.0
    assert "segment 2" in intro_15s[0].text
    assert "segment 3" not in intro_15s[0].text

    # 30s window, 5s overlap => step 25s => windows at 0, 25, 50
    assert [c.start_time for c in body] == [0.0, 25.0, 50.0]
    assert body[0].end_time == 30.0
    assert body[1].end_time == 55.0
    assert body[2].end_time == 70.0
    assert all(c.token_count > 0 for c in chunks)


def test_chunk_transcript_deduplicates_identical_short_intros() -> None:
    segments = [TranscriptSegment(text="Quick four second hook.", start=0.0, duration=4.0)]
    chunks = chunk_transcript(segments, video_id="shortvid123")

    types = [c.chunk_type for c in chunks]
    assert "intro_5s" in types
    assert "intro_15s" not in types
    assert "body" in types
