"""GET /api/chat — Server-Sent Events stream of the chat agent.

Event types emitted to the client:

  metadata   — sent once before generation starts. Payload:
               { "query_class", "retrieval_mode", "retrieval_ms", "citations": [...] }

  token      — each delta from Groq's stream. Payload is raw text.

  grounding  — sent once after generation completes. Payload:
               { "total_citations", "verified_citations", "unverified_citations",
                 "grounding_rate", "verified_tags", "invalid_tags",
                 "retrieval_ms", "ttft_ms", "total_ms" }

  done       — terminal event when streaming finishes successfully.

  error      — terminal event on failure. Payload is JSON error.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Query, Request
from sse_starlette.sse import EventSourceResponse

from app.agent.graph import build_chat_graph
from app.agent.grounding import (
    extract_time_window_seconds,
    verify_citations,
    verify_claims_against_citations,
)
from app.agent.memory import (
    load_history,
    save_assistant_message,
    save_user_message,
)
from app.agent.state import ChatState, QueryClass
from app.agent.streaming import stream_completion
from app.db import get_pool
from app.embeddings import get_embedder

logger = logging.getLogger(__name__)
router = APIRouter()

_RETRIEVAL_MODE_BY_CLASS: dict[QueryClass, str] = {
    "engagement_stats": "structured_stats",
    "hook": "metadata_filter",
    "comparison": "hybrid_rrf_parallel",
    "single_video": "hybrid_rrf_scoped",
}


def _citations_payload(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shape retrieved chunks for the frontend citation resolver."""
    return [
        {
            "video_id": c["video_id"],
            "video_label": c["video_label"],
            "start_time": float(c["start_time"]),
            "end_time": float(c["end_time"]),
            "chunk_type": c["chunk_type"],
            "text_preview": c["text"][:160].strip() + ("…" if len(c["text"]) > 160 else ""),
        }
        for c in chunks
    ]


@router.get("/chat")
async def chat_stream(
    request: Request,
    thread_id: str = Query(..., min_length=1, max_length=128),
    video_a_id: str = Query(..., min_length=11, max_length=128),
    video_b_id: str = Query(..., min_length=11, max_length=128),
    question: str = Query(..., min_length=1, max_length=2000),
):
    pool = get_pool(request.app)
    embedder = get_embedder(request.app)

    async def event_generator() -> AsyncIterator[dict[str, Any]]:
        started_at = time.perf_counter()
        try:
            # 1. Load prior conversation
            history = await load_history(pool, thread_id)

            # 2. Persist user message immediately (so refresh shows it)
            await save_user_message(
                pool,
                thread_id=thread_id,
                video_a_id=video_a_id,
                video_b_id=video_b_id,
                content=question,
            )

            # 3. Run the LangGraph: classify → route → retrieve → assemble
            graph_start = time.perf_counter()
            graph = build_chat_graph(pool, embedder)
            initial: ChatState = {
                "history": history,
                "video_a_id": video_a_id,
                "video_b_id": video_b_id,
                "question": question,
            }
            final = await graph.ainvoke(initial)
            retrieval_ms = round((time.perf_counter() - graph_start) * 1000, 1)

            query_class: QueryClass = final["query_class"]
            retrieval_mode = _RETRIEVAL_MODE_BY_CLASS[query_class]
            retrieved_chunks = final.get("chunks", [])
            citations = _citations_payload(retrieved_chunks)

            # 4. Emit metadata so the frontend can resolve [A:M:SS] citations
            yield {
                "event": "metadata",
                "data": json.dumps(
                    {
                        "query_class": query_class,
                        "retrieval_mode": retrieval_mode,
                        "retrieval_ms": retrieval_ms,
                        "citations": citations,
                    }
                ),
            }

            # 5. Stream the answer while measuring TTFT
            full_response = ""
            ttft_ms: float | None = None
            stream_start = time.perf_counter()
            async for token in stream_completion(final["user_messages"]):
                if ttft_ms is None:
                    ttft_ms = round((time.perf_counter() - stream_start) * 1000, 1)
                full_response += token
                yield {"event": "token", "data": token}

            total_ms = round((time.perf_counter() - started_at) * 1000, 1)

            # 6. Verify inline citation grounding (bounds, window, uncited & claim support)
            video_a_meta = final.get("video_a_meta", {})
            video_b_meta = final.get("video_b_meta", {})
            window_seconds = (
                extract_time_window_seconds(question) if query_class == "hook" else None
            )
            report = verify_citations(
                full_response,
                retrieved_chunks,
                video_a_duration=video_a_meta.get("duration_seconds"),
                video_b_duration=video_b_meta.get("duration_seconds"),
                window_seconds=window_seconds,
            )
            claim_report = await verify_claims_against_citations(
                full_response,
                retrieved_chunks,
                video_stats={"A": video_a_meta, "B": video_b_meta},
            )

            logger.info(
                "chat_telemetry %s",
                json.dumps(
                    {
                        "route_class": query_class,
                        "retrieval_mode": retrieval_mode,
                        "chunks_retrieved": len(retrieved_chunks),
                        "retrieval_ms": retrieval_ms,
                        "ttft_ms": ttft_ms,
                        "total_ms": total_ms,
                        "citations_total": report.total_citations,
                        "citations_verified": report.verified_citations,
                        "grounding_rate": report.grounding_rate,
                        "claim_total": claim_report.claim_total,
                        "claim_supported": claim_report.claim_supported,
                        "claim_unsupported": claim_report.claim_unsupported,
                        "claim_check_status": claim_report.claim_check_status,
                    }
                ),
            )

            yield {
                "event": "grounding",
                "data": json.dumps(
                    {
                        **report.to_dict(),
                        **claim_report.to_dict(),
                        "retrieval_ms": retrieval_ms,
                        "ttft_ms": ttft_ms,
                        "total_ms": total_ms,
                    }
                ),
            }

            # 7. Persist the assistant message
            await save_assistant_message(
                pool,
                thread_id=thread_id,
                video_a_id=video_a_id,
                video_b_id=video_b_id,
                content=full_response,
                query_class=query_class,
                citations=citations,
            )

            yield {"event": "done", "data": "[DONE]"}

        except Exception as e:  # noqa: BLE001
            logger.exception("chat stream failed")
            yield {"event": "error", "data": json.dumps({"error": str(e)})}

    return EventSourceResponse(event_generator())
