"""Unit and integration tests for F12 owner-scoped channel audit across 20–50 videos."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.routes.channel_audit import router as channel_audit_router


class _FakeAuditPool:
    """In-memory asyncpg.Pool stand-in for /api/channels/{id}/audit queries."""

    def __init__(self) -> None:
        self.channels: dict[str, dict[str, Any]] = {}
        self.videos: list[dict[str, Any]] = []
        self.curves: list[dict[str, Any]] = []
        self.chunks: list[dict[str, Any]] = []

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        if "FROM CONNECTED_CHANNELS" in sql.strip().upper():
            conn_id = args[0]
            return self.channels.get(conn_id)
        return None

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        upper = sql.strip().upper()
        if "FROM CHANNEL_VIDEOS" in upper:
            conn_id, owner_id, limit = args
            rows = [
                v
                for v in self.videos
                if v["connection_id"] == conn_id and v["owner_id"] == owner_id
            ]
            rows.sort(
                key=lambda v: v["published_at"] or datetime.min.replace(tzinfo=UTC),
                reverse=True,
            )
            return rows[:limit]

        if "FROM RETENTION_CURVES" in upper:
            owner_id = args[0]
            return [c for c in self.curves if c["owner_id"] == owner_id]

        if "FROM CHUNKS" in upper:
            vids = set(args[0])
            rows = [c for c in self.chunks if c["video_id"] in vids]
            rows.sort(key=lambda c: (c["video_id"], float(c["start_time"])))
            return rows

        return []


def _make_client() -> tuple[TestClient, _FakeAuditPool]:
    app = FastAPI()
    pool = _FakeAuditPool()
    app.state.db_pool = pool
    app.include_router(channel_audit_router, prefix="/api")
    return TestClient(app), pool


def _seed_channel_with_videos(
    pool: _FakeAuditPool,
    *,
    owner_id: str = "creator-a",
    count: int = 28,
) -> str:
    conn_id = str(uuid.uuid4())
    now = datetime.now(UTC)
    pool.channels[conn_id] = {
        "id": conn_id,
        "owner_id": owner_id,
        "provider": "youtube",
        "channel_id": f"UC_{owner_id.upper()}",
        "channel_title": f"{owner_id} Studio",
        "scopes": "https://www.googleapis.com/auth/youtube.readonly",
        "stats_fetched_at": now,
        "expires_at": now + timedelta(days=30),
        "created_at": now,
        "updated_at": now,
    }

    titles = [
        "How to Fix Lighting Fast",
        "Sony A7IV vs Canon R6",
        "5 Mistakes Ruins Your Audio",
        "Why Is Your Retention Dropping?",
    ]
    for idx in range(count):
        vid = f"{owner_id}_v{idx:02d}"
        views = (idx + 1) * 1000
        pool.videos.append(
            {
                "connection_id": conn_id,
                "owner_id": owner_id,
                "video_id": vid,
                "title": f"{titles[idx % len(titles)]} #{idx + 1}",
                "view_count": views,
                "like_count": int(views * 0.05),
                "comment_count": int(views * 0.01),
                "published_at": now - timedelta(days=idx),
            }
        )
    return conn_id


def test_channel_audit_requires_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", False)
    client, _ = _make_client()
    cid = str(uuid.uuid4())

    assert client.post(f"/api/channels/{cid}/audit").status_code == 401
    assert client.get(f"/api/channels/{cid}/audit").status_code == 401
    assert (
        client.post(
            f"/api/channels/{cid}/audit",
            headers={"X-User-Id": "attacker"},
        ).status_code
        == 401
    )


def test_channel_audit_owner_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    conn_a = _seed_channel_with_videos(pool, owner_id="creator-a", count=5)

    assert (
        client.post(
            f"/api/channels/{conn_a}/audit",
            headers={"X-User-Id": "creator-b"},
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/channels/{conn_a}/audit",
            headers={"X-User-Id": "creator-b"},
        ).status_code
        == 404
    )


def test_channel_audit_aggregates_20_to_50_videos_with_examples(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    conn_a = _seed_channel_with_videos(pool, owner_id="creator-a", count=28)

    # Seed an owner retention curve + aligned chunk on v27
    pool.curves.append(
        {
            "owner_id": "creator-a",
            "video_id": "creator-a_v27",
            "source": "csv",
            "duration_seconds": 90,
            "points_json": json.dumps(
                [
                    {"t_sec": 0, "retention_pct": 100.0},
                    {"t_sec": 10, "retention_pct": 96.0},
                    {"t_sec": 24, "retention_pct": 72.0},  # -24.0% early drop
                ]
            ),
        }
    )
    pool.chunks.append(
        {
            "chunk_id": "ch-v27",
            "video_id": "creator-a_v27",
            "text": "Long pre-roll greeting before showing the result.",
            "start_time": 10.0,
            "end_time": 40.0,
            "chunk_type": "body",
        }
    )

    # Also seed a different user's curve to confirm zero cross-owner leak
    pool.curves.append(
        {
            "owner_id": "creator-b",
            "video_id": "creator-a_v00",
            "source": "csv",
            "duration_seconds": 60,
            "points_json": json.dumps(
                [
                    {"t_sec": 0, "retention_pct": 100.0},
                    {"t_sec": 10, "retention_pct": 10.0},
                ]
            ),
        }
    )

    # Default (50) audits all 28 videos
    resp_all = client.post(
        f"/api/channels/{conn_a}/audit",
        headers={"X-User-Id": "creator-a"},
    )
    assert resp_all.status_code == 200
    body = resp_all.json()
    assert body["audited_video_count"] == 28
    assert body["requested_limit"] == 50

    dist = body["distribution"]
    assert dist["video_count"] == 28
    assert dist["median_views"] == 14500.0
    assert dist["iqr_views"] > 0
    assert dist["top_quartile_avg_views"] > dist["bottom_quartile_avg_views"]
    assert len(dist["top_examples"]) == 3
    assert len(dist["bottom_examples"]) == 3

    pattern_types = {p["pattern_type"] for p in body["patterns"]}
    assert {"distribution", "title_format", "retention_dropoff"} <= pattern_types

    ret_pattern = next(
        p for p in body["patterns"] if p["pattern_type"] == "retention_dropoff"
    )
    assert ret_pattern["sample_size"] == 1
    assert ret_pattern["examples"][0]["video_id"] == "creator-a_v27"
    assert ret_pattern["examples"][0]["metric_value"] == 24.0
    assert ret_pattern["examples"][0]["citation_tag"] == "[0:17]"

    # Limit < 20 clamps cleanly to 20 when enough videos exist
    resp_clamped = client.get(
        f"/api/channels/{conn_a}/audit?limit=5",
        headers={"X-User-Id": "creator-a"},
    )
    assert resp_clamped.status_code == 200
    assert resp_clamped.json()["requested_limit"] == 20
    assert resp_clamped.json()["audited_video_count"] == 20

    # F3 non-promissory framing + CTR/demographics missing_data disclosure
    assert "do not establish single-factor causation" in body["epistemic_note"].lower()
    assert "guarantee" in body["epistemic_note"].lower()
    assert any("ctr" in m.lower() for m in body["missing_data"])


def test_channel_audit_handles_small_fixture_gracefully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    conn_a = _seed_channel_with_videos(pool, owner_id="creator-a", count=4)

    resp = client.get(
        f"/api/channels/{conn_a}/audit",
        headers={"X-User-Id": "creator-a"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["audited_video_count"] == 4
    assert any("<20 target" in m for m in body["missing_data"])
    assert any("No owner retention curves" in m for m in body["missing_data"])
