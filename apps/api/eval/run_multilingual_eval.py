"""Multilingual (Hindi Devanagari + Hinglish) evaluation runner (separate from test_ids.lock).

Evaluates:
  - Script/language detection accuracy (hindi_devanagari / hinglish / english)
  - Heuristic query routing & A/B target scoping accuracy
  - Time-window extraction accuracy
  - Retrieval Recall@3, Recall@5, MRR, and nDCG@5 over a bilingual corpus fixture
  - Citation grounding across Devanagari (`।`) and Hinglish sentences

Usage:
    PYTHONPATH=apps/api python apps/api/eval/run_multilingual_eval.py
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/creatorjoy_eval")
os.environ.setdefault("GROQ_API_KEY", "gsk_eval_placeholder")

from app.agent.classifier import classify_heuristic, detect_target_video
from app.agent.grounding import extract_time_window_seconds, verify_citations
from app.agent.language import detect_language_mode
from eval.metrics import mrr, ndcg_at_k, recall_at_k, router_classification_report

EVAL_DIR = Path(__file__).resolve().parent
MULTILINGUAL_QUERIES_PATH = EVAL_DIR / "multilingual_queries.jsonl"
QUERY_CLASSES = ("hook", "engagement_stats", "comparison", "single_video")

# Bilingual (Hindi + Hinglish + English) fixture chunks for deterministic offline scoring
_MULTILINGUAL_CORPUS: list[dict[str, Any]] = [
    {
        "chunk_id": "ml_vid_a1:intro_5s:0",
        "video_id": "ml_vid_a1",
        "video_label": "A",
        "chunk_type": "intro_5s",
        "start_time": 0.0,
        "end_time": 5.0,
        "text": "पहले सेकंड में कैमरा लाइटिंग समस्या और परिणाम देखें। Camera lighting mistake hook.",
    },
    {
        "chunk_id": "ml_vid_a1:intro_15s:0",
        "video_id": "ml_vid_a1",
        "video_label": "A",
        "chunk_type": "intro_15s",
        "start_time": 0.0,
        "end_time": 15.0,
        "text": "शुरुआती 15 सेकंड में मुख्य लाइटिंग डेमो और तेज परिणाम। Fast lighting demo.",
    },
    {
        "chunk_id": "ml_vid_a1:body:30",
        "video_id": "ml_vid_a1",
        "video_label": "A",
        "chunk_type": "body",
        "start_time": 30.0,
        "end_time": 60.0,
        "text": "वीडियो A उदाहरण और तेज डेमो दिखाता है। Fast contrast demo before setup.",
    },
    {
        "chunk_id": "ml_vid_a1:body:60",
        "video_id": "ml_vid_a1",
        "video_label": "A",
        "chunk_type": "body",
        "start_time": 60.0,
        "end_time": 90.0,
        "text": "कार्डियोइड माइक माइक्रोफोन ऑडियो स्तर की-लाइट डिफ्यूज़र softbox cardioid mic setup.",
    },
    {
        "chunk_id": "ml_vid_b1:intro_5s:0",
        "video_id": "ml_vid_b1",
        "video_label": "B",
        "chunk_type": "intro_5s",
        "start_time": 0.0,
        "end_time": 5.0,
        "text": "बजट सेटअप कॉस्ट सवाल से शुरुआत। Low-cost budget setup opening hook.",
    },
    {
        "chunk_id": "ml_vid_b1:intro_15s:0",
        "video_id": "ml_vid_b1",
        "video_label": "B",
        "chunk_type": "intro_15s",
        "start_time": 0.0,
        "end_time": 15.0,
        "text": "बजट कैमरा और विंडो सेटअप की शुरुआत। Budget camera opening.",
    },
    {
        "chunk_id": "ml_vid_b1:body:30",
        "video_id": "ml_vid_b1",
        "video_label": "B",
        "chunk_type": "body",
        "start_time": 30.0,
        "end_time": 60.0,
        "text": "स्पॉन्सर सेगमेंट और लंबा परिचय। Sponsor pitch segment before camera settings.",
    },
    {
        "chunk_id": "ml_vid_b1:body:60",
        "video_id": "ml_vid_b1",
        "video_label": "B",
        "chunk_type": "body",
        "start_time": 60.0,
        "end_time": 90.0,
        "text": "प्राकृतिक विंडो लाइट लाइटिंग और कैमरा सेटिंग। Window lighting camera settings.",
    },
]

_WORD_RE = re.compile(r"[\u0900-\u097Fa-z0-9]+")


def _bilingual_tokens(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


def load_multilingual_queries(path: Path = MULTILINGUAL_QUERIES_PATH) -> list[dict[str, Any]]:
    """Load multilingual evaluation queries JSONL."""
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _retrieve_bilingual_fixture(
    query: dict[str, Any],
    predicted_class: str,
    corpus: list[dict[str, Any]],
) -> list[str]:
    """Offline routed retrieval over bilingual chunks matching production strategy."""
    if predicted_class == "engagement_stats":
        return []

    vid_a = query["video_a_id"]
    vid_b = query["video_b_id"]
    question = query["question"]
    q_tokens = _bilingual_tokens(question)

    if predicted_class == "hook":
        return [
            c["chunk_id"]
            for c in corpus
            if c["video_id"] in {vid_a, vid_b} and c["chunk_type"] in {"intro_5s", "intro_15s"}
        ][:5]

    if predicted_class == "comparison":
        ranked: list[str] = []
        for vid in (vid_a, vid_b):
            cands = [c for c in corpus if c["video_id"] == vid and c["chunk_type"] == "body"]
            cands.sort(
                key=lambda c: (-len(q_tokens & _bilingual_tokens(c["text"])), c["start_time"])
            )
            ranked.extend(c["chunk_id"] for c in cands[:3])
        return ranked

    target = detect_target_video(question)
    allowed_ids = [vid_a] if target == "A" else ([vid_b] if target == "B" else [vid_a, vid_b])
    cands = [c for c in corpus if c["video_id"] in allowed_ids and c["chunk_type"] == "body"]
    cands.sort(
        key=lambda c: (-len(q_tokens & _bilingual_tokens(c["text"])), c["start_time"])
    )
    return [c["chunk_id"] for c in cands[:5]]


def evaluate_multilingual_suite(
    queries_path: Path = MULTILINGUAL_QUERIES_PATH,
) -> dict[str, Any]:
    """Run all offline multilingual checks separately from English test_ids.lock."""
    queries = load_multilingual_queries(queries_path)
    y_true: list[str] = []
    y_pred: list[str] = []

    lang_hits = 0
    target_total = 0
    target_hits = 0
    window_total = 0
    window_hits = 0

    retrieval_scores: list[dict[str, float]] = []
    grounding_rates: list[float] = []
    by_language: dict[str, list[dict[str, Any]]] = {}

    for q in queries:
        lang_expected = q["language_mode"]
        lang_pred = detect_language_mode(q["question"])
        if lang_pred == lang_expected:
            lang_hits += 1

        pred_cls = classify_heuristic(q["question"]) or "single_video"
        y_true.append(q["query_class"])
        y_pred.append(pred_cls)

        if q.get("target_video") is not None:
            target_total += 1
            if detect_target_video(q["question"]) == q["target_video"]:
                target_hits += 1

        if "expected_window" in q:
            window_total += 1
            parsed_win = extract_time_window_seconds(q["question"])
            expected_win = tuple(q["expected_window"]) if q["expected_window"] else None
            if parsed_win == expected_win:
                window_hits += 1

        rel_map = {
            item["chunk_id"]: int(item["relevance"])
            for item in q.get("relevant_chunks", [])
        }
        if rel_map:
            retrieved_ids = _retrieve_bilingual_fixture(q, pred_cls, _MULTILINGUAL_CORPUS)
            r3 = recall_at_k(retrieved_ids, rel_map, 3)
            r5 = recall_at_k(retrieved_ids, rel_map, 5)
            q_mrr = mrr(retrieved_ids, rel_map)
            q_ndcg5 = ndcg_at_k(retrieved_ids, rel_map, 5)
            retrieval_scores.append(
                {"recall@3": r3, "recall@5": r5, "mrr": q_mrr, "ndcg@5": q_ndcg5}
            )

        if q.get("sample_answer"):
            rel_chunks = [
                c
                for c in _MULTILINGUAL_CORPUS
                if c["video_id"] in {q["video_a_id"], q["video_b_id"]}
            ]
            report = verify_citations(q["sample_answer"], rel_chunks)
            grounding_rates.append(report.grounding_rate)

        by_language.setdefault(lang_expected, []).append(
            {
                "lang_correct": lang_pred == lang_expected,
                "route_correct": pred_cls == q["query_class"],
            }
        )

    router_report = router_classification_report(y_true, y_pred, QUERY_CLASSES)
    n_ret = len(retrieval_scores) or 1

    return {
        "total_queries": len(queries),
        "separate_from_english_test_lock": True,
        "language_detection_accuracy": round(lang_hits / len(queries), 4) if queries else 0.0,
        "router_accuracy": router_report["accuracy"],
        "router_macro_f1": router_report["macro_f1"],
        "target_scoping_accuracy": round(target_hits / target_total, 4) if target_total else 1.0,
        "window_parse_accuracy": round(window_hits / window_total, 4) if window_total else 1.0,
        "retrieval": {
            "evaluated_queries": len(retrieval_scores),
            "recall@3": round(sum(r["recall@3"] for r in retrieval_scores) / n_ret, 4),
            "recall@5": round(sum(r["recall@5"] for r in retrieval_scores) / n_ret, 4),
            "mrr": round(sum(r["mrr"] for r in retrieval_scores) / n_ret, 4),
            "ndcg@5": round(sum(r["ndcg@5"] for r in retrieval_scores) / n_ret, 4),
        },
        "citation_grounding_rate": round(
            sum(grounding_rates) / len(grounding_rates), 4
        )
        if grounding_rates
        else 1.0,
        "by_language": {
            mode: {
                "count": len(items),
                "language_accuracy": round(
                    sum(1 for it in items if it["lang_correct"]) / len(items), 4
                ),
                "router_accuracy": round(
                    sum(1 for it in items if it["route_correct"]) / len(items), 4
                ),
            }
            for mode, items in by_language.items()
        },
    }


def main() -> None:
    report = evaluate_multilingual_suite()
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
