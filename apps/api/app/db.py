"""Database connection pool lifecycle.

We use asyncpg directly (no ORM) for two reasons:
  1. pgvector queries with HNSW are simpler as raw SQL.
  2. We want full control over the per-query metadata filters used by the
     query router; an ORM abstraction adds noise without helping here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI

from app.config import settings


async def _init_connection(conn: asyncpg.Connection) -> None:
    """Register pgvector type codec on each new connection."""
    await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # pgvector type registration — sends/receives as text for portability
    await conn.set_type_codec(
        "vector",
        encoder=lambda v: "[" + ",".join(str(x) for x in v) + "]",
        decoder=lambda s: [float(x) for x in s.strip("[]").split(",") if x],
        schema="public",
        format="text",
    )


PROJECTS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id    TEXT NOT NULL,
    title       TEXT NOT NULL,
    video_a_url TEXT NOT NULL,
    video_b_url TEXT NOT NULL,
    video_a_id  TEXT NOT NULL,
    video_b_id  TEXT NOT NULL,
    thread_id   TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_projects_owner_created
    ON projects(owner_id, created_at DESC);
"""

CHANNELS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS connected_channels (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id                TEXT NOT NULL,
    provider                TEXT NOT NULL DEFAULT 'youtube',
    channel_id              TEXT NOT NULL,
    channel_title           TEXT NOT NULL,
    scopes                  TEXT NOT NULL DEFAULT '',
    encrypted_refresh_token TEXT NOT NULL,
    stats_fetched_at        TIMESTAMPTZ,
    expires_at              TIMESTAMPTZ,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_connected_channels_owner_provider
    ON connected_channels(owner_id, provider);

CREATE TABLE IF NOT EXISTS channel_videos (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    connection_id UUID NOT NULL REFERENCES connected_channels(id) ON DELETE CASCADE,
    owner_id      TEXT NOT NULL,
    video_id      TEXT NOT NULL,
    title         TEXT NOT NULL,
    view_count    BIGINT NOT NULL DEFAULT 0,
    like_count    BIGINT NOT NULL DEFAULT 0,
    comment_count BIGINT NOT NULL DEFAULT 0,
    published_at  TIMESTAMPTZ,
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at    TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '30 days')
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_channel_videos_conn_video
    ON channel_videos(connection_id, video_id);

CREATE INDEX IF NOT EXISTS idx_channel_videos_owner_conn
    ON channel_videos(owner_id, connection_id);

CREATE INDEX IF NOT EXISTS idx_channel_videos_expires
    ON channel_videos(expires_at);
"""

RETENTION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS retention_curves (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id         TEXT NOT NULL,
    video_id         TEXT NOT NULL,
    source           TEXT NOT NULL CHECK (source IN ('csv', 'json', 'youtube_analytics')),
    duration_seconds INT,
    points_json      JSONB NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_retention_curves_owner_video
    ON retention_curves(owner_id, video_id);

CREATE INDEX IF NOT EXISTS idx_retention_curves_owner_updated
    ON retention_curves(owner_id, updated_at DESC);
"""

COMMENTS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS video_comments (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id     TEXT NOT NULL,
    video_id     TEXT NOT NULL,
    comment_id   TEXT NOT NULL,
    author_label TEXT,
    text         TEXT NOT NULL,
    like_count   INT NOT NULL DEFAULT 0,
    published_at TIMESTAMPTZ,
    expires_at   TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '30 days'),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_video_comments_owner_video_cid
    ON video_comments(owner_id, video_id, comment_id);

CREATE INDEX IF NOT EXISTS idx_video_comments_owner_video
    ON video_comments(owner_id, video_id);

CREATE INDEX IF NOT EXISTS idx_video_comments_expires
    ON video_comments(expires_at);
"""

WATCH_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS watch_targets (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id     TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('channel', 'topic')),
    target_value TEXT NOT NULL,
    label        TEXT NOT NULL,
    cadence      TEXT NOT NULL DEFAULT 'weekly' CHECK (cadence IN ('weekly')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_watch_targets_owner_kind_val
    ON watch_targets(owner_id, kind, target_value);

CREATE TABLE IF NOT EXISTS watch_snapshots (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    target_id    UUID NOT NULL REFERENCES watch_targets(id) ON DELETE CASCADE,
    owner_id     TEXT NOT NULL,
    title        TEXT NOT NULL,
    video_id     TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    metric_note  TEXT NOT NULL DEFAULT '',
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at   TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '30 days')
);

CREATE INDEX IF NOT EXISTS idx_watch_snapshots_owner_target_exp
    ON watch_snapshots(owner_id, target_id, expires_at);
"""

VISUAL_HOOKS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS visual_hook_analyses (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id       TEXT NOT NULL,
    video_id       TEXT NOT NULL,
    source         TEXT NOT NULL CHECK (source IN ('frames_json', 'manifest', 'youtube_thumbs')),
    window_seconds INTEGER NOT NULL DEFAULT 30 CHECK (window_seconds BETWEEN 5 AND 120),
    frames_json    JSONB NOT NULL,
    summary_json   JSONB NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at     TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '30 days')
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_visual_hooks_owner_video
    ON visual_hook_analyses(owner_id, video_id);

CREATE INDEX IF NOT EXISTS idx_visual_hooks_owner_expiry
    ON visual_hook_analyses (owner_id, expires_at DESC);
"""


async def ensure_projects_table(pool: asyncpg.Pool) -> None:
    """Idempotently ensure the projects table and owner index exist."""
    await pool.execute(PROJECTS_SCHEMA_SQL)


async def ensure_channel_connections_table(pool: asyncpg.Pool) -> None:
    """Idempotently ensure connected_channels and channel_videos tables exist."""
    await pool.execute(CHANNELS_SCHEMA_SQL)


async def ensure_retention_curves_table(pool: asyncpg.Pool) -> None:
    """Idempotently ensure the retention_curves table and indexes exist."""
    await pool.execute(RETENTION_SCHEMA_SQL)


async def ensure_comments_table(pool: asyncpg.Pool) -> None:
    """Idempotently ensure the video_comments table and indexes exist."""
    await pool.execute(COMMENTS_SCHEMA_SQL)


async def ensure_watch_tables(pool: asyncpg.Pool) -> None:
    """Idempotently ensure watch_targets and watch_snapshots tables exist."""
    await pool.execute(WATCH_SCHEMA_SQL)


async def ensure_visual_hooks_table(pool: asyncpg.Pool) -> None:
    """Idempotently ensure visual_hook_analyses table and indexes exist."""
    await pool.execute(VISUAL_HOOKS_SCHEMA_SQL)


@asynccontextmanager
async def db_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open and close the asyncpg pool around the app lifecycle."""
    pool = await asyncpg.create_pool(
        dsn=settings.database_url,
        min_size=2,
        max_size=10,
        init=_init_connection,
        command_timeout=30,
    )
    await ensure_projects_table(pool)
    await ensure_channel_connections_table(pool)
    await ensure_retention_curves_table(pool)
    await ensure_comments_table(pool)
    await ensure_watch_tables(pool)
    await ensure_visual_hooks_table(pool)
    app.state.db_pool = pool
    try:
        yield
    finally:
        await pool.close()


def get_pool(app: FastAPI) -> asyncpg.Pool:
    return app.state.db_pool
