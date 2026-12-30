-- Owner-scoped visual hook analysis descriptors with 30-day retention cap (F14).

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
