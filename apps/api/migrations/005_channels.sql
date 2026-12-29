-- Owner-scoped YouTube channel OAuth connections and 30-day bounded channel video stats (F8).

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
