"""Unit and integration tests for F13 owner-scoped competitor/topic watch & weekly digest."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.routes.watch import purge_expired_watch_snapshots
from app.routes.watch import router as watch_router


class _FakeWatchPool:
    """In-memory asyncpg.Pool stand-in for /api/watch SQL queries."""

    def __init__(self) -> None:
        self.targets: dict[str, dict[str, Any]] = {}
        self.snapshots: dict[str, dict[str, Any]] = {}

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        upper = sql.strip().upper()
        if upper.startswith("DELETE FROM WATCH_SNAPSHOTS"):
            now = datetime.now(UTC)
            expired = [k for k, v in self.snapshots.items() if v["expires_at"] <= now]
            for k in expired:
                del self.snapshots[k]
            return [{"id": k} for k in expired]

        if "FROM WATCH_TARGETS" in upper:
            owner_id = args[0]
            rows = [t for t in self.targets.values() if t["owner_id"] == owner_id]
            rows.sort(key=lambda r: r["created_at"], reverse=True)
            return rows

        if "FROM WATCH_SNAPSHOTS" in upper:
            owner_id = args[0]
            now = datetime.now(UTC)
            rows = [
                s
                for s in self.snapshots.values()
                if s["owner_id"] == owner_id and s["expires_at"] > now
            ]
            rows.sort(
                key=lambda s: (s["published_at"] or s["fetched_at"], s["fetched_at"]),
                reverse=True,
            )
            return rows

        return []

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        upper = sql.strip().upper()
        if upper.startswith("INSERT INTO WATCH_TARGETS"):
            owner_id, kind, target_value, label, cadence = args
            existing = next(
                (
                    t
                    for t in self.targets.values()
                    if t["owner_id"] == owner_id
                    and t["kind"] == kind
                    and t["target_value"] == target_value
                ),
                None,
            )
            if existing:
                existing["label"] = label
                existing["cadence"] = cadence
                return existing

            tid = str(uuid.uuid4())
            row = {
                "id": tid,
                "owner_id": owner_id,
                "kind": kind,
                "target_value": target_value,
                "label": label,
                "cadence": cadence,
                "created_at": datetime.now(UTC),
            }
            self.targets[tid] = row
            return row

        if upper.startswith("INSERT INTO WATCH_SNAPSHOTS"):
            (
                target_id,
                owner_id,
                title,
                video_id,
                published_at,
                metric_note,
                fetched_at,
                expires_at,
            ) = args
            sid = str(uuid.uuid4())
            row = {
                "id": sid,
                "target_id": target_id,
                "owner_id": owner_id,
                "title": title,
                "video_id": video_id,
                "published_at": published_at,
                "metric_note": metric_note,
                "fetched_at": fetched_at,
                "expires_at": expires_at,
            }
            self.snapshots[sid] = row
            return row

        if "FROM WATCH_TARGETS" in upper:
            tid = args[0]
            return self.targets.get(tid)

        return None

    async def execute(self, sql: str, *args: Any) -> str:
        upper = sql.strip().upper()
        if upper.startswith("DELETE FROM WATCH_SNAPSHOTS"):
            tid, owner_id = args
            to_del = [
                k
                for k, s in self.snapshots.items()
                if s["target_id"] == tid and s["owner_id"] == owner_id
            ]
            for k in to_del:
                del self.snapshots[k]
            return f"DELETE {len(to_del)}"
        if upper.startswith("DELETE FROM WATCH_TARGETS"):
            tid, owner_id = args
            t = self.targets.get(tid)
            if t and t["owner_id"] == owner_id:
                del self.targets[tid]
                return "DELETE 1"
            return "DELETE 0"
        return "OK"


def _make_client() -> tuple[TestClient, _FakeWatchPool]:
    app = FastAPI()
    pool = _FakeWatchPool()
    app.state.db_pool = pool
    app.include_router(watch_router, prefix="/api")
    return TestClient(app), pool


def test_watch_endpoints_require_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", False)
    client, _ = _make_client()
    fake_id = str(uuid.uuid4())

    assert client.get("/api/watch/targets").status_code == 401
    assert (
        client.post(
            "/api/watch/targets",
            json={"kind": "topic", "target_value": "youtube hooks"},
        ).status_code
        == 401
    )
    assert client.delete(f"/api/watch/targets/{fake_id}").status_code == 401
    assert (
        client.post(
            "/api/watch/snapshots",
            json={
                "target_id": fake_id,
                "items": [{"title": "Example", "video_id": "dQw4w9WgXcQ"}],
            },
        ).status_code
        == 401
    )
    assert client.get("/api/watch/digest").status_code == 401
    assert (
        client.get("/api/watch/digest", headers={"X-User-Id": "spoofed"}).status_code
        == 401
    )


def test_watch_targets_owner_isolation_and_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    user_a = {"X-User-Id": "creator-a"}
    user_b = {"X-User-Id": "creator-b"}

    # User A creates a channel target and a topic target
    r_ch = client.post(
        "/api/watch/targets",
        headers=user_a,
        json={
            "kind": "channel",
            "target_value": "https://www.youtube.com/@MKBHD",
            "label": "MKBHD",
        },
    )
    assert r_ch.status_code == 201
    ch_target = r_ch.json()
    assert ch_target["target_value"] == "@mkbhd"
    ch_id = ch_target["id"]

    r_topic = client.post(
        "/api/watch/targets",
        headers=user_a,
        json={"kind": "topic", "target_value": "  AI Video Hooks  "},
    )
    assert r_topic.status_code == 201
    topic_id = r_topic.json()["id"]
    assert r_topic.json()["target_value"] == "ai video hooks"

    assert len(client.get("/api/watch/targets", headers=user_a).json()) == 2
    assert client.get("/api/watch/targets", headers=user_b).json() == []

    # User B cannot record snapshots or delete User A's target
    assert (
        client.post(
            "/api/watch/snapshots",
            headers=user_b,
            json={
                "target_id": ch_id,
                "items": [{"title": "Stolen", "video_id": "vid_123"}],
            },
        ).status_code
        == 404
    )
    assert client.delete(f"/api/watch/targets/{ch_id}", headers=user_b).status_code == 404
    assert ch_id in pool.targets

    # User A records snapshots for ch_id
    r_snap = client.post(
        "/api/watch/snapshots",
        headers=user_a,
        json={
            "target_id": ch_id,
            "items": [
                {
                    "title": "Why Smartphone Cameras Peaked\x00?",
                    "video_id": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "metric_note": "1.2M views in 48h",
                }
            ],
        },
    )
    assert r_snap.status_code == 201
    snaps = r_snap.json()
    assert snaps[0]["video_id"] == "dQw4w9WgXcQ"
    assert "\x00" not in snaps[0]["title"]

    # Digest returns grouped targets + missing_data for empty topic target + F3 note
    digest = client.get("/api/watch/digest", headers=user_a).json()
    assert digest["cadence"] == "weekly"
    assert digest["retention_days"] == 30
    assert digest["target_count"] == 2
    assert digest["total_snapshots"] == 1
    assert any("CTR" in m for m in digest["missing_data"])
    assert any(topic_id == g["target"]["id"] and g["snapshot_count"] == 0 for g in digest["groups"])
    assert "guarantee" in digest["epistemic_note"].lower()

    # User A deletes ch_id -> cascades watch_snapshots
    del_resp = client.delete(f"/api/watch/targets/{ch_id}", headers=user_a)
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "id": ch_id}
    assert ch_id not in pool.targets
    assert all(s["target_id"] != ch_id for s in pool.snapshots.values())


@pytest.mark.asyncio
async def test_watch_30_day_expiry_filtering_and_purge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    user_a = {"X-User-Id": "creator-a"}

    t_resp = client.post(
        "/api/watch/targets",
        headers=user_a,
        json={"kind": "topic", "target_value": "camera lighting"},
    )
    tid = t_resp.json()["id"]
    now = datetime.now(UTC)

    pool.snapshots["exp-1"] = {
        "id": "exp-1",
        "target_id": tid,
        "owner_id": "creator-a",
        "title": "Expired Watch Video",
        "video_id": "old_vid_1",
        "published_at": now - timedelta(days=35),
        "metric_note": "stale",
        "fetched_at": now - timedelta(days=31),
        "expires_at": now - timedelta(minutes=10),
    }
    pool.snapshots["fresh-1"] = {
        "id": "fresh-1",
        "target_id": tid,
        "owner_id": "creator-a",
        "title": "Fresh Watch Video",
        "video_id": "new_vid_1",
        "published_at": now - timedelta(days=2),
        "metric_note": "50K views",
        "fetched_at": now - timedelta(days=1),
        "expires_at": now + timedelta(days=29),
    }

    digest = client.get("/api/watch/digest", headers=user_a).json()
    assert digest["total_snapshots"] == 1
    assert digest["groups"][0]["items"][0]["video_id"] == "new_vid_1"

    purged = await purge_expired_watch_snapshots(pool)
    assert purged == {"deleted_snapshots": 1}
    assert "exp-1" not in pool.snapshots
    assert "fresh-1" in pool.snapshots
