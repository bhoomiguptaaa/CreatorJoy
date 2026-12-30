-- Owner-scoped competitor channel & topic watch targets + 30-day bounded snapshots (F13).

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
