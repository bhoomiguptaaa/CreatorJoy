"""Post-generation citation grounding and claim-level support verifiers.

1. Structural verifier (``verify_citations``): validates every inline
   ``[A:M:SS]`` or ``[B:M:SS]`` timestamp against retrieved chunk bounds and
   video duration.
2. Semantic claim verifier (``verify_claims_against_citations``): checks
   whether the retrieved chunk at each cited timestamp actually supports the
   claim attached to it using Groq ``openai/gpt-oss-20b``, failing open on
   timeouts, malformed JSON, or missing API keys.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from groq import AsyncGroq

from app.config import settings

logger = logging.getLogger(__name__)

# Matches [A:0:32], [B:12:05], or [A:1:02:15]
_CITATION_RE = re.compile(r"\[([AB]):(\d+):(\d{2})(?::(\d{2}))?\]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।॥])\s+(?=[\u0900-\u097FA-Z0-9\[•\-])")
_BULLET_PREFIX_RE = re.compile(r"^(?:[-*•]+|\d+[.)])\s+")
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_RANGE_WINDOW_RE = re.compile(
    r"\b(\d+)\s*(?:-|–|to)\s*(\d+)\s*(seconds?|secs?|s|minutes?|mins?|m|सेकंड|मिनट)(?=\s|$|[?.!,।॥])",
    re.IGNORECASE,
)
_PREFIX_WINDOW_RE = re.compile(
    r"(?:first|opening|initial|top|pehle|pahle|shuruati|पहले|शुरुआती)\s+(\d+)\s*(seconds?|secs?|s|minutes?|mins?|m|सेकंड|मिनट)(?=\s|$|[?.!,।॥])",
    re.IGNORECASE,
)
_STATS_ONLY_RE = re.compile(
    r"\b(views?|likes?|comments?|subscribers?|followers?|engagement\s+rate|upload\s+date|duration)\b",
    re.IGNORECASE,
)
_MISSING_DATA_RE = re.compile(
    r"(missing\s+data|not\s+available|unavailable|cannot\s+determine|ctr|retention\s+curves?|audience\s+demographics|traffic\s+sources|अनुपलब्ध|डेटा\s+उपलब्ध\s+नहीं)",
    re.IGNORECASE,
)
_PLACEHOLDER_PREFIXES = ("gsk_test", "gsk_eval", "gsk_ci", "gsk_xxx")

_CLAIM_JUDGE_SYSTEM = """You are a strict citation auditor.
For each (tag, claim) pair, decide if the provided matched transcript chunk(s) (and optional video stats) actually support the claim attached to that tag.

Respond ONLY with a valid JSON object of the form:
{
  "verdicts": [
    {
      "tag": "[A:0:12]",
      "claim": "<exact claim>",
      "verdict": "supported" | "partial" | "unsupported",
      "reason": "<brief 1-sentence reason>"
    }
  ]
}

Rules:
- "supported": the matched chunk(s) (or stats) directly state or clearly entail the claim for that video label.
- "partial": part of the claim is supported, but it exaggerates, omits an important qualifier, or mixes in unsupported details.
- "unsupported": the matched chunk is empty/missing, contradicts the claim, discusses something unrelated, or swaps Video A and Video B."""


@dataclass(frozen=True, slots=True)
class ParsedCitation:
    raw: str
    label: str
    seconds: float


@dataclass(frozen=True, slots=True)
class GroundingReport:
    total_citations: int
    verified_citations: int
    unverified_citations: int
    grounding_rate: float
    verified_tags: list[str]
    invalid_tags: list[str]
    window_seconds: list[int] | None = None
    out_of_window_citations: list[str] = field(default_factory=list)
    uncited_claims: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ClaimVerdict:
    tag: str
    claim: str
    verdict: Literal["supported", "partial", "unsupported"]
    reason: str


@dataclass(frozen=True, slots=True)
class ClaimVerificationReport:
    claim_total: int
    claim_supported: int
    claim_partial: int
    claim_unsupported: int
    claim_support_rate: float
    unsupported_claims: list[dict[str, str]]
    claim_check_status: Literal["ok", "skipped", "error"]
    verdicts: list[ClaimVerdict] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_total": self.claim_total,
            "claim_supported": self.claim_supported,
            "claim_partial": self.claim_partial,
            "claim_unsupported": self.claim_unsupported,
            "claim_support_rate": self.claim_support_rate,
            "unsupported_claims": self.unsupported_claims,
            "claim_check_status": self.claim_check_status,
        }


def parse_citations(text: str) -> list[ParsedCitation]:
    """Extract all inline timestamp citations from assistant prose."""
    results: list[ParsedCitation] = []
    for match in _CITATION_RE.finditer(text):
        label = match.group(1)
        part1 = int(match.group(2))
        part2 = int(match.group(3))
        part3 = match.group(4)

        if part3 is not None:
            seconds = float(part1 * 3600 + part2 * 60 + int(part3))
        else:
            seconds = float(part1 * 60 + part2)

        results.append(ParsedCitation(raw=match.group(0), label=label, seconds=seconds))
    return results


def _unit_multiplier(unit: str) -> int:
    lowered = unit.lower()
    if lowered.startswith("m") or "मिनट" in lowered:
        return 60
    return 1


def extract_time_window_seconds(question: str) -> tuple[int, int] | None:
    """Parse an explicit time window (e.g. 'first 5 seconds', '0-5s', 'opening 10s')."""
    if not question:
        return None
    range_match = _RANGE_WINDOW_RE.search(question)
    if range_match:
        mult = _unit_multiplier(range_match.group(3))
        start = int(range_match.group(1)) * mult
        end = int(range_match.group(2)) * mult
        if 0 <= start < end:
            return (start, end)
        return None

    prefix_match = _PREFIX_WINDOW_RE.search(question)
    if prefix_match:
        mult = _unit_multiplier(prefix_match.group(2))
        end = int(prefix_match.group(1)) * mult
        if end > 0:
            return (0, end)
    return None


def count_uncited_claims(
    answer: str,
    retrieved_chunks: Sequence[Mapping[str, Any]],
) -> int:
    """Count substantive transcript-eligible sentences/bullets missing citations."""
    if not retrieved_chunks or not answer.strip():
        return 0

    uncited = 0
    lines = answer.splitlines()
    for idx, raw_line in enumerate(lines):
        line = raw_line.strip()
        if not line or line.startswith("#") or set(line) <= set("|-: "):
            continue
        # Skip Markdown table header rows (immediately followed by | --- |)
        if (
            line.startswith("|")
            and idx + 1 < len(lines)
            and set(lines[idx + 1].strip()) <= set("|-: ")
            and "-" in lines[idx + 1]
        ):
            continue
        if line.startswith("|") and line.endswith("|"):
            line = " ".join(cell.strip() for cell in line.strip("|").split("|") if cell.strip())
        line = _BULLET_PREFIX_RE.sub("", line).strip()
        line = line.replace("**", "").strip()

        for sentence in _SENTENCE_SPLIT_RE.split(line):
            cleaned = sentence.strip()
            if not cleaned or _CITATION_RE.search(cleaned):
                continue
            words = cleaned.split()
            if len(cleaned) < 35 or len(words) < 6:
                continue
            lower = cleaned.lower()
            if lower.startswith(
                (
                    "observed evidence",
                    "hypotheses",
                    "missing data",
                    "देखा गया सबूत",
                    "परिकल्पना",
                    "अनुपलब्ध डेटा",
                    "in summary",
                    "overall",
                    "to summarize",
                    "recommendation",
                    "note:",
                )
            ):
                continue
            if _MISSING_DATA_RE.search(cleaned):
                continue
            if _STATS_ONLY_RE.search(cleaned) and not re.search(
                r"\b(said|mentions?|talks?|explains?|opens?|hooks?|shows?|describes?)\b",
                lower,
            ):
                continue
            uncited += 1

    return uncited


def verify_citations(
    response_text: str,
    retrieved_chunks: Sequence[Mapping[str, Any]],
    *,
    video_a_duration: float | None = None,
    video_b_duration: float | None = None,
    tolerance_seconds: float = 2.0,
    window_seconds: tuple[int, int] | None = None,
) -> GroundingReport:
    """Verify each emitted citation falls inside a retrieved chunk and optional window."""
    parsed = parse_citations(response_text)
    uncited_claims = count_uncited_claims(response_text, retrieved_chunks)
    window_list = [window_seconds[0], window_seconds[1]] if window_seconds else None

    if not parsed:
        return GroundingReport(
            total_citations=0,
            verified_citations=0,
            unverified_citations=0,
            grounding_rate=1.0,
            verified_tags=[],
            invalid_tags=[],
            window_seconds=window_list,
            out_of_window_citations=[],
            uncited_claims=uncited_claims,
        )

    ranges_by_label: dict[str, list[tuple[float, float]]] = {"A": [], "B": []}
    for chunk in retrieved_chunks:
        label = str(chunk.get("video_label", ""))
        if label in ranges_by_label:
            start = float(chunk["start_time"])
            end = float(chunk["end_time"])
            ranges_by_label[label].append((start, end))

    durations: dict[str, float | None] = {
        "A": video_a_duration,
        "B": video_b_duration,
    }

    verified_tags: list[str] = []
    invalid_tags: list[str] = []
    out_of_window_citations: list[str] = []

    for cit in parsed:
        if window_seconds is not None:
            w_start, w_end = window_seconds
            if cit.seconds < w_start or cit.seconds > w_end:
                out_of_window_citations.append(cit.raw)

        max_dur = durations.get(cit.label)
        if max_dur is not None and cit.seconds > max_dur + tolerance_seconds:
            invalid_tags.append(cit.raw)
            continue

        matched = any(
            (start - tolerance_seconds) <= cit.seconds <= (end + tolerance_seconds)
            for start, end in ranges_by_label.get(cit.label, [])
        )
        if matched:
            verified_tags.append(cit.raw)
        else:
            invalid_tags.append(cit.raw)

    total = len(parsed)
    verified = len(verified_tags)
    unverified = len(invalid_tags)
    return GroundingReport(
        total_citations=total,
        verified_citations=verified,
        unverified_citations=unverified,
        grounding_rate=round(verified / total, 4),
        verified_tags=verified_tags,
        invalid_tags=invalid_tags,
        window_seconds=window_list,
        out_of_window_citations=out_of_window_citations,
        uncited_claims=uncited_claims,
    )


def extract_cited_claims(answer: str) -> list[tuple[str, list[ParsedCitation]]]:
    """Extract substantive sentences or bullets containing inline citations."""
    extracted: list[tuple[str, list[ParsedCitation]]] = []
    for raw_line in answer.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or set(line) <= set("|-: "):
            continue
        # Flatten table row pipes into readable clause separators
        if line.startswith("|") and line.endswith("|"):
            line = " | ".join(cell.strip() for cell in line.strip("|").split("|") if cell.strip())
        line = _BULLET_PREFIX_RE.sub("", line).strip()
        if not _CITATION_RE.search(line):
            continue

        for sentence in _SENTENCE_SPLIT_RE.split(line):
            cleaned = sentence.strip()
            cits = parse_citations(cleaned)
            if not cits:
                continue
            text_without_tags = _CITATION_RE.sub("", cleaned).strip(" .,:;-—।॥")
            if len(text_without_tags) < 12:
                continue
            extracted.append((cleaned, cits))
    return extracted


def _match_chunks_for_citation(
    cit: ParsedCitation,
    retrieved_chunks: Sequence[Mapping[str, Any]],
    *,
    tolerance_seconds: float = 2.0,
) -> list[Mapping[str, Any]]:
    matched: list[Mapping[str, Any]] = []
    for chunk in retrieved_chunks:
        if str(chunk.get("video_label", "")) != cit.label:
            continue
        start = float(chunk["start_time"])
        end = float(chunk["end_time"])
        if (start - tolerance_seconds) <= cit.seconds <= (end + tolerance_seconds):
            matched.append(chunk)
    return matched


def _parse_claim_verdicts(raw_text: str) -> list[ClaimVerdict]:
    cleaned = _FENCE_RE.sub("", raw_text.strip()).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            arr_start = cleaned.find("[")
            arr_end = cleaned.rfind("]")
            if arr_start == -1 or arr_end <= arr_start:
                raise ValueError("No JSON found in claim verification output") from None
            parsed = json.loads(cleaned[arr_start : arr_end + 1])
        else:
            parsed = json.loads(cleaned[start : end + 1])

    raw_items = parsed.get("verdicts") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_items, list):
        raise ValueError("Claim verifier output must be a list or contain 'verdicts'")

    verdicts: list[ClaimVerdict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError("Each verdict entry must be an object")
        verdict_val = str(item.get("verdict", "")).strip().lower()
        if verdict_val not in {"supported", "partial", "unsupported"}:
            raise ValueError(f"Invalid verdict value: {verdict_val!r}")
        verdicts.append(
            ClaimVerdict(
                tag=str(item.get("tag", "")).strip(),
                claim=str(item.get("claim", "")).strip(),
                verdict=verdict_val,  # type: ignore[arg-type]
                reason=str(item.get("reason", "")).strip(),
            )
        )
    return verdicts


def _has_live_key() -> bool:
    key = (os.environ.get("GROQ_API_KEY") or settings.groq_api_key or "").strip()
    if not key:
        return False
    return not any(key.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


async def verify_claims_against_citations(
    answer: str,
    retrieved_chunks: Sequence[Mapping[str, Any]],
    *,
    video_stats: Mapping[str, Any] | None = None,
    client: Any | None = None,
    timeout_seconds: float = 15.0,
) -> ClaimVerificationReport:
    """Semantically verify cited claims against their matched retrieved chunks.

    Fails open with status ``"skipped"`` or ``"error"`` if the Groq key is
    unavailable, the LLM call times out, or JSON parsing fails.
    """
    cited_claims = extract_cited_claims(answer)
    if not cited_claims:
        return ClaimVerificationReport(
            claim_total=0,
            claim_supported=0,
            claim_partial=0,
            claim_unsupported=0,
            claim_support_rate=1.0,
            unsupported_claims=[],
            claim_check_status="ok",
        )

    if client is None:
        if not _has_live_key():
            return ClaimVerificationReport(
                claim_total=0,
                claim_supported=0,
                claim_partial=0,
                claim_unsupported=0,
                claim_support_rate=1.0,
                unsupported_claims=[],
                claim_check_status="skipped",
            )
        client = AsyncGroq(api_key=os.environ.get("GROQ_API_KEY") or settings.groq_api_key)

    items_payload: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for sentence, cits in cited_claims:
        for cit in cits:
            key = (cit.raw, sentence)
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            matched = _match_chunks_for_citation(cit, retrieved_chunks)
            items_payload.append(
                {
                    "tag": cit.raw,
                    "claim": sentence,
                    "matched_chunks": [
                        f"[{c.get('video_label')}:{int(float(c['start_time'])) // 60}:"
                        f"{int(float(c['start_time'])) % 60:02d}-"
                        f"{int(float(c['end_time'])) // 60}:"
                        f"{int(float(c['end_time'])) % 60:02d}] {str(c.get('text', '')).strip()}"
                        for c in matched
                    ],
                }
            )

    user_prompt = json.dumps(
        {
            "cited_claims": items_payload,
            **({"video_stats": video_stats} if video_stats else {}),
        },
        indent=2,
        ensure_ascii=False,
    )

    try:
        response = await asyncio.wait_for(
            client.chat.completions.create(
                model=settings.groq_classifier_model,
                messages=[
                    {"role": "system", "content": _CLAIM_JUDGE_SYSTEM},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.0,
                extra_body={"max_completion_tokens": 1024, "reasoning_effort": "low"},
            ),
            timeout=timeout_seconds,
        )
        raw_content = response.choices[0].message.content or ""
        verdicts = _parse_claim_verdicts(raw_content)
    except Exception as exc:  # noqa: BLE001 — fail open so chat stream never breaks
        logger.warning("claim verification failed open: %s: %s", type(exc).__name__, exc)
        return ClaimVerificationReport(
            claim_total=0,
            claim_supported=0,
            claim_partial=0,
            claim_unsupported=0,
            claim_support_rate=1.0,
            unsupported_claims=[],
            claim_check_status="error",
        )

    total = len(verdicts)
    supported = sum(1 for v in verdicts if v.verdict == "supported")
    partial = sum(1 for v in verdicts if v.verdict == "partial")
    unsupported = sum(1 for v in verdicts if v.verdict == "unsupported")
    support_rate = round(supported / total, 4) if total > 0 else 1.0
    flagged = [
        {
            "tag": v.tag,
            "claim": v.claim,
            "verdict": v.verdict,
            "reason": v.reason,
        }
        for v in verdicts
        if v.verdict in {"unsupported", "partial"}
    ]

    return ClaimVerificationReport(
        claim_total=total,
        claim_supported=supported,
        claim_partial=partial,
        claim_unsupported=unsupported,
        claim_support_rate=support_rate,
        unsupported_claims=flagged,
        claim_check_status="ok",
        verdicts=verdicts,
    )
