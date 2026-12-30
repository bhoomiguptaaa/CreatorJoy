"""Unit tests for F15 Hindi/Hinglish support, Devanagari citations, and multilingual eval."""

from __future__ import annotations

from pathlib import Path

from app.agent.classifier import classify_heuristic, detect_target_video
from app.agent.grounding import (
    count_uncited_claims,
    extract_cited_claims,
    extract_time_window_seconds,
    parse_citations,
    verify_citations,
)
from app.agent.language import detect_language_mode, detect_script_breakdown
from app.agent.prompt import build_system_prompt
from app.agent.state import ChunkRow, VideoMeta
from eval.metrics import verify_test_lock
from eval.run_eval import QUERIES_PATH, TEST_LOCK_PATH
from eval.run_multilingual_eval import evaluate_multilingual_suite


def test_language_and_script_detection() -> None:
    assert detect_language_mode("शुरुआती 5 सेकंड में दोनों वीडियो के हुक की तुलना करें") == "hindi_devanagari"
    assert detect_language_mode("Pehle 5 seconds mein dono videos ke hooks kaise hain?") == "hinglish"
    assert detect_language_mode("Video A aur Video B ke beech kya fark hai?") == "hinglish"
    assert detect_language_mode("Compare the hooks in the first 5 seconds") == "english"

    breakdown = detect_script_breakdown("वीडियो A [A:0:12] शानदार है।")
    assert breakdown["language_mode"] == "hindi_devanagari"
    assert breakdown["has_devanagari"] is True
    assert breakdown["devanagari_chars"] > 0


def test_multilingual_prompt_preserves_citations_and_f3_rules() -> None:
    meta_a: VideoMeta = {
        "video_id": "ml_a",
        "video_label": "A",
        "title": "Camera Setup Hindi",
        "channel_name": "Creator A",
        "view_count": 1000,
        "like_count": 100,
        "comment_count": 10,
        "engagement_rate": 11.0,
    }
    meta_b: VideoMeta = {
        "video_id": "ml_b",
        "video_label": "B",
        "title": "Budget Setup",
        "channel_name": "Creator B",
        "view_count": 500,
        "like_count": 40,
        "comment_count": 5,
        "engagement_rate": 9.0,
    }
    chunks: list[ChunkRow] = [
        {
            "chunk_id": "c1",
            "video_id": "ml_a",
            "video_label": "A",
            "text": "पहले सेकंड में कैमरा लाइटिंग समस्या देखें।",
            "start_time": 0.0,
            "end_time": 15.0,
            "chunk_type": "intro_15s",
        }
    ]

    hi_prompt = build_system_prompt(
        video_a_meta=meta_a,
        video_b_meta=meta_b,
        chunks=chunks,
        question="शुरुआती 5 सेकंड में हुक कैसा है?",
    )
    assert "Hindi (Devanagari script)" in hi_prompt
    assert "[A:M:SS]" in hi_prompt
    assert "Observed Evidence" in hi_prompt
    assert "Hypotheses" in hi_prompt
    assert "Missing Data" in hi_prompt

    hg_prompt = build_system_prompt(
        video_a_meta=meta_a,
        video_b_meta=meta_b,
        chunks=chunks,
        question="Pehle 5 seconds mein hook kaisa hai?",
    )
    assert "Romanized Hinglish" in hg_prompt
    assert "[A:M:SS]" in hg_prompt


def test_devanagari_and_hinglish_citation_grounding_and_windows() -> None:
    chunks = [
        {
            "video_label": "A",
            "start_time": 0.0,
            "end_time": 15.0,
            "text": "पहले सेकंड में कैमरा लाइटिंग सेटअप।",
        },
        {
            "video_label": "B",
            "start_time": 30.0,
            "end_time": 60.0,
            "text": "स्पॉन्सर सेगमेंट परिचय।",
        },
    ]

    hindi_answer = (
        "देखा गया सबूत: वीडियो A सीधे कैमरा लाइटिंग समस्या से शुरू होता है [A:0:05]। "
        "वीडियो B में लंबा स्पॉन्सर सेगमेंट आता है [B:0:35]।\n"
        "अनुपलब्ध डेटा: CTR और ऑडियंस रिटेंशन कर्व उपलब्ध नहीं हैं।"
    )
    parsed = parse_citations(hindi_answer)
    assert [c.raw for c in parsed] == ["[A:0:05]", "[B:0:35]"]

    extracted = extract_cited_claims(hindi_answer)
    assert len(extracted) == 2
    assert "[A:0:05]" in extracted[0][0]
    assert "[B:0:35]" in extracted[1][0]

    report = verify_citations(hindi_answer, chunks)
    assert report.verified_citations == 2
    assert report.unverified_citations == 0
    assert report.grounding_rate == 1.0
    assert count_uncited_claims(hindi_answer, chunks) == 0

    assert extract_time_window_seconds("शुरुआती 5 सेकंड में हुक कैसा है?") == (0, 5)
    assert extract_time_window_seconds("Pehle 15 seconds mein kya hua?") == (0, 15)


def test_multilingual_heuristic_routing_and_target_detection() -> None:
    assert classify_heuristic("शुरुआती 5 सेकंड में दोनों वीडियो के हुक की तुलना करें") == "hook"
    assert classify_heuristic("Pehle 5 seconds mein dono videos ke hooks kaise hain?") == "hook"
    assert classify_heuristic("दोनों वीडियो के व्यूज और लाइक्स की संख्या कितनी है?") == "engagement_stats"
    assert classify_heuristic("Video A ko Video B se zyada views kyun mile, tulna karo") == "comparison"
    assert detect_target_video("पहला वीडियो में ऑडियो सेटिंग क्या है?") == "A"
    assert detect_target_video("Doosra video mein sponsor pitch kab aata hai?") == "B"


def test_multilingual_eval_suite_runs_independently_of_test_lock() -> None:
    import json

    english_queries = [
        json.loads(ln)
        for ln in Path(QUERIES_PATH).read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    verify_test_lock(english_queries, TEST_LOCK_PATH)

    summary = evaluate_multilingual_suite()
    assert summary["separate_from_english_test_lock"] is True
    assert summary["total_queries"] == 20
    assert summary["language_detection_accuracy"] == 1.0
    assert summary["router_accuracy"] >= 0.9
    assert summary["window_parse_accuracy"] == 1.0
    assert summary["citation_grounding_rate"] == 1.0
    assert summary["retrieval"]["recall@5"] >= 0.9
    assert set(summary["by_language"].keys()) == {"hindi_devanagari", "hinglish"}
