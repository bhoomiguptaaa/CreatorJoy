"""Ingest routes: POST /api/ingest and SSE GET /api/ingest/stream."""

from __future__ import annotations

import asyncio
import json
import logging
import traceback
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.db import get_pool
from app.embeddings import get_embedder
from app.schemas import IngestRequest, IngestResponse
from app.services.ingest import ingest_video

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/ingest", response_model=IngestResponse)
async def ingest(req: IngestRequest, request: Request) -> IngestResponse:
    """Ingest both videos sequentially and return metadata + telemetry.

    Sequential ingestion keeps peak memory within Render's 512 MB cap.
    """
    pool = get_pool(request.app)
    embedder = get_embedder(request.app)

    async def _safe(label: str, url: str) -> object:
        try:
            return await ingest_video(pool, embedder, url)
        except Exception as e:  # noqa: BLE001 — we log + surface every type
            tb = traceback.format_exc()
            logger.error("ingest failed for %s (%s):\n%s", label, url, tb)
            return RuntimeError(f"{label}: {type(e).__name__}: {e}")

    result_a = await _safe("video A", str(req.url_a))
    result_b = await _safe("video B", str(req.url_b))
    results = [result_a, result_b]

    failures = [r for r in results if isinstance(r, Exception)]
    if failures:
        detail = " | ".join(str(f) for f in failures)
        raise HTTPException(status_code=400, detail=detail)

    return IngestResponse(video_a=results[0], video_b=results[1])  # type: ignore[arg-type]


def _sse_frame(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@router.get("/ingest/stream")
async def ingest_stream(
    request: Request,
    url_a: str = Query(..., min_length=1, max_length=500),
    url_b: str = Query(..., min_length=1, max_length=500),
) -> StreamingResponse:
    """Stream stage-by-stage ingestion progress for Video A then Video B."""
    pool = get_pool(request.app)
    embedder = get_embedder(request.app)

    async def event_generator() -> AsyncIterator[str]:
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def _run() -> None:
            current_label = "A"
            try:
                async def _progress_a(payload: dict[str, Any]) -> None:
                    await queue.put(("progress", {"video_label": "A", **payload}))

                meta_a = await ingest_video(
                    pool, embedder, url_a, on_progress=_progress_a
                )
                await queue.put(
                    (
                        "video_done",
                        {"video_label": "A", "video": meta_a.model_dump(mode="json")},
                    )
                )

                current_label = "B"

                async def _progress_b(payload: dict[str, Any]) -> None:
                    await queue.put(("progress", {"video_label": "B", **payload}))

                meta_b = await ingest_video(
                    pool, embedder, url_b, on_progress=_progress_b
                )
                await queue.put(
                    (
                        "video_done",
                        {"video_label": "B", "video": meta_b.model_dump(mode="json")},
                    )
                )

                await queue.put(
                    (
                        "done",
                        {
                            "video_a": meta_a.model_dump(mode="json"),
                            "video_b": meta_b.model_dump(mode="json"),
                        },
                    )
                )
            except Exception as e:  # noqa: BLE001 — surface typed failure to SSE client
                tb = traceback.format_exc()
                logger.error("SSE ingest failed for video %s:\n%s", current_label, tb)
                await queue.put(
                    (
                        "error",
                        {"error": f"video {current_label}: {type(e).__name__}: {e}"},
                    )
                )
            finally:
                await queue.put(None)

        task = asyncio.create_task(_run())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event_name, data = item
                yield _sse_frame(event_name, data)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
