"""Post-generation citation grounding verifier.

Validates every inline ``[A:M:SS]`` or ``[B:M:SS]`` citation emitted by the LLM
against the chunks actually supplied to the prompt (and optional video duration
bounds) so hallucinated timestamps or swapped A/B labels are caught deterministically.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

# Matches [A:0:32], [B:12:05], or [A:1:02:15]
_CITATION_RE = re.compile(r"\[([AB]):(\d+):(\d{2})(?::(\d{2}))?\]")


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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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


def verify_citations(
    response_text: str,
    retrieved_chunks: Sequence[Mapping[str, Any]],
    *,
    video_a_duration: float | None = None,
    video_b_duration: float | None = None,
    tolerance_seconds: float = 2.0,
) -> GroundingReport:
    """Verify each emitted citation falls inside a retrieved chunk for that video."""
    parsed = parse_citations(response_text)
    if not parsed:
        return GroundingReport(
            total_citations=0,
            verified_citations=0,
            unverified_citations=0,
            grounding_rate=1.0,
            verified_tags=[],
            invalid_tags=[],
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

    for cit in parsed:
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
    )
