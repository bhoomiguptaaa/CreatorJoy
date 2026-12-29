-- Owner-scoped audience retention curves for F9 transcript drop-off alignment.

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
