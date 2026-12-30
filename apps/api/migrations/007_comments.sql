-- Owner-scoped video comments for F11 grouped questions/requests with 30-day retention.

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
