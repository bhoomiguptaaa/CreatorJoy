-- Saved comparison projects scoped by owner_id (Clerk user ID or dev user ID).
-- Run with: psql "$DATABASE_URL" -f migrations/004_projects.sql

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
