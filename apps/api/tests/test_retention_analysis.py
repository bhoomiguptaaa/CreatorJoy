"""Unit and integration tests for F9 audience retention analysis & transcript alignment."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.routes.retention import MAX_RETENTION_POINTS
from app.routes.retention import router as retention_router


class _FakeRetentionPool:
    """In-memory asyncpg.Pool stand-in for /api/retention and chunks queries."""

    def __init__(self) -> None:
        self.curves: dict[tuple[str, str], dict[str, Any]] = {}
        self.chunks: dict[str, list[dict[str, Any]]] = {}

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        upper = sql.strip().upper()
        if "FROM CHUNKS" in upper:
            video_id = args[0]
            rows = list(self.chunks.get(video_id, []))
            rows.sort(key=lambda c: float(c["start_time"]))
            return rows
        return []

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        upper = sql.strip().upper()
        if upper.startswith("INSERT INTO RETENTION_CURVES"):
            owner_id, video_id, source, duration_seconds, points_payload = args
            now = datetime.now(UTC)
            key = (owner_id, video_id)
            existing = self.curves.get(key)
            if existing:
                existing.update(
                    {
                        "source": source,
                        "duration_seconds": duration_seconds,
                        "points_json": points_payload,
                        "updated_at": now,
                    }
                )
                return existing

            row = {
                "id": str(uuid.uuid4()),
                "owner_id": owner_id,
                "video_id": video_id,
                "source": source,
                "duration_seconds": duration_seconds,
                "points_json": points_payload,
                "created_at": now,
                "updated_at": now,
            }
            self.curves[key] = row
            return row

        if "FROM RETENTION_CURVES" in upper:
            owner_id, video_id = args
            return self.curves.get((owner_id, video_id))

        return None

    async def execute(self, sql: str, *args: Any) -> str:
        upper = sql.strip().upper()
        if upper.startswith("DELETE FROM RETENTION_CURVES"):
            owner_id, video_id = args
            if (owner_id, video_id) in self.curves:
                del self.curves[(owner_id, video_id)]
                return "DELETE 1"
            return "DELETE 0"
        return "OK"


def _make_client() -> tuple[TestClient, _FakeRetentionPool]:
    app = FastAPI()
    pool = _FakeRetentionPool()
    app.state.db_pool = pool
    app.include_router(retention_router, prefix="/api")
    return TestClient(app), pool


def test_retention_endpoints_require_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", False)
    client, _ = _make_client()

    assert (
        client.post(
            "/api/retention/import",
            json={
                "video_id": "dQw4w9WgXcQ",
                "source": "json",
                "points": [{"t_sec": 0, "retention_pct": 100.0}],
            },
        ).status_code
        == 401
    )
    assert client.get("/api/retention/dQw4w9WgXcQ").status_code == 401
    assert client.delete("/api/retention/dQw4w9WgXcQ").status_code == 401

    assert (
        client.get(
            "/api/retention/dQw4w9WgXcQ",
            headers={"X-User-Id": "spoofed"},
        ).status_code
        == 401
    )


def test_retention_dropoff_alignment_and_graceful_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    user_a = {"X-User-Id": "creator-a"}

    pool.chunks["vid_aligned"] = [
        {
            "chunk_id": "chunk-intro-15",
            "text": "Welcome back everyone, today we test this wild camera setup.",
            "start_time": 0.0,
            "end_time": 15.0,
            "chunk_type": "intro_15s",
        },
        {
            "chunk_id": "chunk-body-1",
            "text": "Before jumping into results, let me read this long sponsor pitch.",
            "start_time": 12.0,
            "end_time": 42.0,
            "chunk_type": "body",
        },
        {
            "chunk_id": "chunk-body-2",
            "text": "Here is the final benchmark comparison chart on screen.",
            "start_time": 38.0,
            "end_time": 68.0,
            "chunk_type": "body",
        },
    ]

    resp = client.post(
        "/api/retention/import",
        headers=user_a,
        json={
            "video_id": "vid_aligned",
            "source": "json",
            "duration_seconds": 70,
            "points": [
                {"t_sec": 0, "retention_pct": 100.0},
                {"t_sec": 12, "retention_pct": 98.5},  # 1.5% dip (below 3.0 threshold)
                {"t_sec": 26, "retention_pct": 68.5},  # 30.0% drop inside 12..42s body chunk
                {"t_sec": 40, "retention_pct": 68.0},  # 0.5% dip (below 3.0 threshold)
                {"t_sec": 50, "retention_pct": 59.5},  # 8.5% drop inside 38..68s body chunk
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["drop_offs"]) == 2

    steepest = body["drop_offs"][0]
    assert steepest["start_sec"] == 12
    assert steepest["end_sec"] == 26
    assert steepest["drop_pct"] == 30.0
    assert steepest["delta_pct"] == -30.0
    assert steepest["chunk_id"] == "chunk-body-1"
    assert steepest["citation_tag"] == "[0:19]"
    assert "sponsor pitch" in steepest["transcript_excerpt"]

    second = body["drop_offs"][1]
    assert second["chunk_id"] == "chunk-body-2"
    assert second["citation_tag"] == "[0:45]"

    # CSV import on a video without ingested transcript chunks degrades gracefully
    csv_resp = client.post(
        "/api/retention/import",
        headers=user_a,
        json={
            "video_id": "vid_no_transcript",
            "source": "csv",
            "csv_text": "t_sec,retention_pct\n0,100\n5,80.5\n15,79.5\n",
        },
    )
    assert csv_resp.status_code == 200
    csv_body = csv_resp.json()
    assert len(csv_body["points"]) == 3
    assert len(csv_body["drop_offs"]) == 1
    assert csv_body["drop_offs"][0]["drop_pct"] == 19.5
    assert csv_body["drop_offs"][0]["transcript_excerpt"] is None
    assert csv_body["drop_offs"][0]["citation_tag"] is None
    assert csv_body["drop_offs"][0]["chunk_id"] is None


def test_retention_owner_isolation_and_crud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    user_a = {"X-User-Id": "creator-a"}
    user_b = {"X-User-Id": "creator-b"}

    r_create = client.post(
        "/api/retention/import",
        headers=user_a,
        json={
            "video_id": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "source": "youtube_analytics",
            "points": [
                {"t_sec": 0, "retention_pct": 100.0},
                {"t_sec": 10, "retention_pct": 85.0},
            ],
        },
    )
    assert r_create.status_code == 200
    assert r_create.json()["video_id"] == "dQw4w9WgXcQ"

    # User A can fetch
    assert client.get("/api/retention/dQw4w9WgXcQ", headers=user_a).status_code == 200

    # User B cannot read or delete User A's curve
    assert client.get("/api/retention/dQw4w9WgXcQ", headers=user_b).status_code == 404
    assert client.delete("/api/retention/dQw4w9WgXcQ", headers=user_b).status_code == 404
    assert ("creator-a", "dQw4w9WgXcQ") in pool.curves

    # User A deletes cleanly
    del_resp = client.delete("/api/retention/dQw4w9WgXcQ", headers=user_a)
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "video_id": "dQw4w9WgXcQ"}
    assert client.get("/api/retention/dQw4w9WgXcQ", headers=user_a).status_code == 404


def test_retention_bounds_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, _ = _make_client()
    headers = {"X-User-Id": "creator-a"}

    # Negative timestamp
    assert (
        client.post(
            "/api/retention/import",
            headers=headers,
            json={
                "video_id": "vid_bounds",
                "points": [{"t_sec": -1, "retention_pct": 90.0}],
            },
        ).status_code
        == 422
    )

    # Percentage > 100
    assert (
        client.post(
            "/api/retention/import",
            headers=headers,
            json={
                "video_id": "vid_bounds",
                "points": [{"t_sec": 0, "retention_pct": 105.0}],
            },
        ).status_code
        == 422
    )

    # Negative percentage in CSV
    assert (
        client.post(
            "/api/retention/import",
            headers=headers,
            json={
                "video_id": "vid_bounds",
                "source": "csv",
                "csv_text": "t_sec,retention_pct\n0,100\n5,-2.5\n",
            },
        ).status_code
        == 422
    )

    # Empty points list
    assert (
        client.post(
            "/api/retention/import",
            headers=headers,
            json={"video_id": "vid_bounds", "points": []},
        ).status_code
        == 422
    )

    # Exceeding MAX_RETENTION_POINTS cap
    too_many = [
        {"t_sec": i, "retention_pct": 50.0}
        for i in range(MAX_RETENTION_POINTS + 1)
    ]
    assert (
        client.post(
            "/api/retention/import",
            headers=headers,
            json={"video_id": "vid_bounds", "points": too_many},
        ).status_code
        == 422
    )
