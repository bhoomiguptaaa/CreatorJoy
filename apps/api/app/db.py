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


async def ensure_projects_table(pool: asyncpg.Pool) -> None:
    """Idempotently ensure the projects table and owner index exist."""
    await pool.execute(PROJECTS_SCHEMA_SQL)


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
    app.state.db_pool = pool
    try:
        yield
    finally:
        await pool.close()


def get_pool(app: FastAPI) -> asyncpg.Pool:
    return app.state.db_pool
