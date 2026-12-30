"""Lightweight language and script detection for English, Hindi (Devanagari), and Hinglish."""

from __future__ import annotations

import re
from typing import Any, Literal

LanguageMode = Literal["hindi_devanagari", "hinglish", "english"]

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_WORD_RE = re.compile(r"[a-z]+")

# Unambiguous Romanized Hindi markers unlikely to appear as normal English words.
_STRONG_HINGLISH_WORDS = frozenset(
    {
        "achha",
        "accha",
        "batao",
        "behtar",
        "beech",
        "dono",
        "fark",
        "hain",
        "iski",
        "iska",
        "iske",
        "jyada",
        "kaisa",
        "kaise",
        "kitna",
        "kitne",
        "kitni",
        "kya",
        "kyun",
        "kyuki",
        "kyunki",
        "mein",
        "nahi",
        "nahin",
        "pahla",
        "pahle",
        "pehla",
        "pehle",
        "samjhao",
        "shuruat",
        "shuruati",
        "tulna",
        "unka",
        "unki",
        "uska",
        "uski",
        "wajah",
        "zyada",
    }
)

# Common Hinglish connectors/auxiliaries counted only when >= 2 co-occur.
_MEDIUM_HINGLISH_WORDS = frozenset(
    {
        "aur",
        "baad",
        "bura",
        "dekho",
        "doosra",
        "dusra",
        "hai",
        "karna",
        "karo",
        "kaun",
        "kiya",
        "lekin",
        "liye",
        "mile",
        "sabse",
        "shuru",
        "wala",
        "wali",
    }
)


def has_devanagari(text: str) -> bool:
    """Return True if text contains Devanagari script characters."""
    return bool(_DEVANAGARI_RE.search(text or ""))


def detect_language_mode(text: str) -> LanguageMode:
    """Classify text into 'hindi_devanagari', 'hinglish', or 'english'."""
    if not text or not text.strip():
        return "english"

    devanagari_chars = _DEVANAGARI_RE.findall(text)
    if len(devanagari_chars) >= 2:
        return "hindi_devanagari"

    words = set(_LATIN_WORD_RE.findall(text.lower()))
    if words & _STRONG_HINGLISH_WORDS:
        return "hinglish"
    if len(words & _MEDIUM_HINGLISH_WORDS) >= 2:
        return "hinglish"

    return "english"


def detect_script_breakdown(text: str) -> dict[str, Any]:
    """Return diagnostic script/language metadata for tests and telemetry."""
    dev_chars = _DEVANAGARI_RE.findall(text or "")
    words = set(_LATIN_WORD_RE.findall((text or "").lower()))
    return {
        "language_mode": detect_language_mode(text),
        "has_devanagari": bool(dev_chars),
        "devanagari_chars": len(dev_chars),
        "strong_hinglish_hits": sorted(words & _STRONG_HINGLISH_WORDS),
        "medium_hinglish_hits": sorted(words & _MEDIUM_HINGLISH_WORDS),
    }
