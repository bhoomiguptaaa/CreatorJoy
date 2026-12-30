"""FastAPI entry point for the Creatorjoy RAG backend.

Lifecycle: open Postgres pool → load BGE embedder → mount routes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db import db_lifespan
from app.embeddings import embedder_lifespan
from app.rate_limit import RateLimitMiddleware, default_rate_limiter

# Routes are imported lazily inside lifespan to avoid heavy imports at module
# load time when running tests / migrations.


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with db_lifespan(app), embedder_lifespan(app):
        # Mount routers after dependencies are ready
        from app.routes import (
            channel_audit,
            channels,
            chat,
            comments,
            ingest,
            prepublish,
            projects,
            retention,
            threads,
            videos,
            visual_hooks,
            watch,
        )

        app.include_router(ingest.router, prefix="/api", tags=["ingest"])
        app.include_router(videos.router, prefix="/api", tags=["videos"])
        app.include_router(chat.router, prefix="/api", tags=["chat"])
        app.include_router(threads.router, prefix="/api", tags=["threads"])
        app.include_router(projects.router, prefix="/api", tags=["projects"])
        app.include_router(channels.router, prefix="/api", tags=["channels"])
        app.include_router(channel_audit.router, prefix="/api", tags=["channels"])
        app.include_router(retention.router, prefix="/api", tags=["retention"])
        app.include_router(prepublish.router, prefix="/api", tags=["prepublish"])
        app.include_router(comments.router, prefix="/api", tags=["comments"])
        app.include_router(watch.router, prefix="/api", tags=["watch"])
        app.include_router(visual_hooks.router, prefix="/api", tags=["visual-hooks"])

        yield


app = FastAPI(
    title="Creatorjoy RAG",
    description="The intelligence layer for creator analytics.",
    version="0.1.0",
    lifespan=lifespan,
)
app.state.rate_limiter = default_rate_limiter

app.add_middleware(RateLimitMiddleware, limiter=default_rate_limiter)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/healthz", tags=["meta"])
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
