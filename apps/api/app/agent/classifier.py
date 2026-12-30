"""Hybrid query classifier and target-video detector.

Strategy:
1. Heuristic keyword match — free, instant, covers ~85% of real queries.
2. LLM fallback — small Groq call when no heuristic fires.

The classifier output drives which retrieval branch the graph takes:

  engagement_stats  →  no vector retrieval; inject videos table row
  hook              →  metadata-filtered intro chunks (deterministic)
  comparison        →  parallel hybrid RRF top-k from each video
  single_video      →  hybrid RRF top-k scoped to the referenced video (or both)
"""

from __future__ import annotations

import logging
import re
from typing import Literal

from groq import AsyncGroq

from app.agent.state import QueryClass
from app.config import settings

logger = logging.getLogger(__name__)

TargetVideo = Literal["A", "B"]

# ─── Heuristic patterns ───────────────────────────────────────────────────

_HOOK_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\bhook(s)?\b", re.IGNORECASE),
    re.compile(r"\bintro(s|duction)?\b", re.IGNORECASE),
    re.compile(r"\bopening\b", re.IGNORECASE),
    re.compile(r"\bfirst\s+\d+\s+(seconds?|secs?|s)\b", re.IGNORECASE),
    re.compile(r"\b(pehle|pahle|shuruati)\s+\d+\s+(seconds?|secs?|s)\b", re.IGNORECASE),
    re.compile(r"\bshuruat\b", re.IGNORECASE),
    re.compile(r"\bstart\s+of\b", re.IGNORECASE),
    re.compile(r"(हुक|शुरुआत|शुरुआती|ओपनिंग)"),
]

# Causal / qualitative comparisons take precedence over pure stat lookups
# (e.g. "Why did Video A get more views than Video B?" needs transcript context).
_CAUSAL_COMPARISON_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\bwhy\s+(did|does|is|was)\b.*\b(more|better|worse|outperform|higher|lower|beat)\b", re.IGNORECASE),
    re.compile(r"\boutperform(ed|ing|s)?\b", re.IGNORECASE),
    re.compile(r"\b(suggest|improvement|improve)\b.*\b(based on|from|like|video)\b", re.IGNORECASE),
    re.compile(r"\bdifference\s+between\b", re.IGNORECASE),
    re.compile(r"\bwhich\s+(video|one)\s+(is|was|has|had|performed)\s+(better|worse|more)\b", re.IGNORECASE),
    re.compile(r"\b(compare|vs\.?|versus|tulna|fark)\b", re.IGNORECASE),
    re.compile(r"\b(dono|donon)\b.*\b(behtar|achha|accha|zyada|jyada|kyun|fark)\b", re.IGNORECASE),
    re.compile(r"(तुलना|फर्क|बेहतर|क्यों\s+ज्यादा)"),
]

_STATS_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\bengagement\s+rate\b", re.IGNORECASE),
    re.compile(r"\b(view|like|comment|subscriber|follower)s?\b", re.IGNORECASE),
    re.compile(r"\bhow\s+many\b", re.IGNORECASE),
    re.compile(r"\bkitne\b", re.IGNORECASE),
    re.compile(r"\bwho('?s| is)\s+the\s+creator\b", re.IGNORECASE),
    re.compile(r"\bupload(ed)?\s+(date|on)\b", re.IGNORECASE),
    re.compile(r"\bhow\s+long\b.*\b(video|duration)\b", re.IGNORECASE),
    re.compile(r"(व्यूज|लाइक्स|कमेंट्स|सब्सक्राइबर|एंगेजमेंट\s+रेट|कितने)"),
]

# Pure metric comparisons like "compare the engagement rate of both videos"
# can be answered strictly from structured stats without chunk retrieval.
_PURE_STAT_COMPARE_RE = re.compile(
    r"(\b(engagement\s+rate|view\s+count|views?|likes?|comments?|subscribers?|followers?|duration|upload\s+date)\b|व्यूज|लाइक्स|कमेंट्स|सब्सक्राइबर|एंगेजमेंट\s+रेट)",
    re.IGNORECASE,
)
_CAUSAL_OR_CONTENT_RE = re.compile(
    r"(\b(why|because|reason|explain|script|pacing|content|story|topic|say|said|talk|mention|improve|suggest|kyun|wajah|kaha|bola|samjhao|sudhar)\b|क्यों|वजह|कहा|बोला|समझाओ|सुधार|स्क्रिप्ट)",
    re.IGNORECASE,
)

# ─── Target-video detection (for single_video scoping) ────────────────────

_VIDEO_A_RE = re.compile(r"(\b(video\s*a|first\s+video|creator\s*a|pehla\s+video|pahla\s+video)\b|वीडियो\s*A|पहला\s+वीडियो)", re.IGNORECASE)
_VIDEO_B_RE = re.compile(r"(\b(video\s*b|second\s+video|creator\s*b|doosra\s+video|dusra\s+video)\b|वीडियो\s*B|दूसरा\s+वीडियो)", re.IGNORECASE)


def detect_target_video(question: str) -> TargetVideo | None:
    """Return 'A' or 'B' when the query explicitly targets only one video."""
    mentions_a = bool(_VIDEO_A_RE.search(question))
    mentions_b = bool(_VIDEO_B_RE.search(question))
    if mentions_a and not mentions_b:
        return "A"
    if mentions_b and not mentions_a:
        return "B"
    return None


def classify_heuristic(question: str) -> QueryClass | None:
    """Return a class if any heuristic pattern matches, else None."""
    for p in _HOOK_PATTERNS:
        if p.search(question):
            logger.debug("heuristic matched hook for %r", question[:60])
            return "hook"

    is_causal_or_content = bool(_CAUSAL_OR_CONTENT_RE.search(question))
    is_pure_stat = bool(_PURE_STAT_COMPARE_RE.search(question)) and not is_causal_or_content

    if is_pure_stat:
        for p in _STATS_PATTERNS:
            if p.search(question):
                logger.debug("heuristic matched engagement_stats (pure stat) for %r", question[:60])
                return "engagement_stats"

    for p in _CAUSAL_COMPARISON_PATTERNS:
        if p.search(question):
            logger.debug("heuristic matched comparison for %r", question[:60])
            return "comparison"

    for p in _STATS_PATTERNS:
        if p.search(question):
            logger.debug("heuristic matched engagement_stats for %r", question[:60])
            return "engagement_stats"

    return None


# ─── LLM fallback ─────────────────────────────────────────────────────────

_LLM_SYSTEM = """You are a query classifier. Read the user's question about two videos and respond with EXACTLY ONE of these labels:

- engagement_stats — question is purely about views, likes, comments, follower/subscriber counts, engagement rate, upload date, or who the creator is
- hook — question is about the intro, opening, hook, or first N seconds of the video(s)
- comparison — question compares the two videos (why one outperformed, what's the difference, suggest improvements based on the other)
- single_video — anything else; questions about one specific video's content

Respond with only the label. No punctuation, no explanation."""


_VALID: set[QueryClass] = {"single_video", "comparison", "hook", "engagement_stats"}


async def classify_llm(question: str) -> QueryClass:
    """Tiny Groq call — ~50 tokens in, 1-2 tokens out, ~$0.0001."""
    client = AsyncGroq(api_key=settings.groq_api_key)
    response = await client.chat.completions.create(
        model=settings.groq_classifier_model,
        messages=[
            {"role": "system", "content": _LLM_SYSTEM},
            {"role": "user", "content": question},
        ],
        temperature=0.0,
        extra_body={"max_completion_tokens": 256, "reasoning_effort": "low"},
    )
    raw = (response.choices[0].message.content or "").strip().lower()
    raw = raw.replace(".", "").replace(",", "").strip()
    if raw in _VALID:
        return raw  # type: ignore[return-value]
    logger.warning("LLM classifier returned unexpected label %r, defaulting to single_video", raw)
    return "single_video"


# ─── Public entry point ───────────────────────────────────────────────────


async def classify(question: str) -> QueryClass:
    if cls := classify_heuristic(question):
        return cls
    return await classify_llm(question)
