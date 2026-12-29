"""Unit tests for prompt F3 rules (evidence vs hypotheses, missing data, windows) and F6 YouTube-only UI scope."""

from __future__ import annotations

from pathlib import Path

from app.agent.prompt import build_system_prompt
from app.agent.state import ChunkRow, VideoMeta


def test_system_prompt_enforces_hypothesis_missing_data_and_time_windows() -> None:
    meta_a: VideoMeta = {
        "video_id": "aaaaaaaaaaa",
        "video_label": "A",
        "title": "Video A",
        "channel_name": "Chan A",
        "view_count": 10_000,
        "like_count": 500,
        "comment_count": 40,
        "engagement_rate": 5.4,
    }
    meta_b: VideoMeta = {
        "video_id": "bbbbbbbbbbb",
        "video_label": "B",
        "title": "Video B",
        "channel_name": "Chan B",
        "view_count": 2_000,
        "like_count": 80,
        "comment_count": 10,
        "engagement_rate": 4.5,
    }
    chunks: list[ChunkRow] = [
        {
            "chunk_id": "c1",
            "video_id": "aaaaaaaaaaa",
            "video_label": "A",
            "text": "Opening hook text.",
            "start_time": 0.0,
            "end_time": 5.0,
            "chunk_type": "intro_5s",
        }
    ]

    prompt = build_system_prompt(video_a_meta=meta_a, video_b_meta=meta_b, chunks=chunks)
    lower = prompt.lower()

    assert "youtube" in lower
    assert "observed evidence" in lower
    assert "hypotheses" in lower
    assert "missing data" in lower
    assert "ctr" in lower
    assert "retention curves" in lower
    assert "audience demographics" in lower
    assert "single-factor causation" in lower
    assert "guarantee" in lower
    assert "only transcript evidence inside that requested window" in lower
    assert "[LABEL:M:SS]" in prompt


def test_frontend_ui_components_have_youtube_only_scope() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    components_dir = repo_root / "apps" / "web" / "components"
    assert components_dir.is_dir()

    for tsx in components_dir.glob("*.tsx"):
        text = tsx.read_text(encoding="utf-8").lower()
        assert "instagram" not in text, f"Found Instagram reference in {tsx.name}"
        assert "tiktok" not in text, f"Found TikTok reference in {tsx.name}"

    video_input_card = (components_dir / "VideoInputCard.tsx").read_text(encoding="utf-8")
    assert "Paste YouTube URL" in video_input_card
    assert "YouTube" in video_input_card
