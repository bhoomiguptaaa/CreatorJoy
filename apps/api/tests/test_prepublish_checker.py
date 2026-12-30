"""Unit and integration tests for F10 owner-scoped pre-publish checker."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.routes.prepublish import router as prepublish_router


class _FakePrepublishPool:
    """In-memory asyncpg.Pool stand-in for /api/prepublish/check queries."""

    def __init__(self) -> None:
        self.channel_videos: list[dict[str, Any]] = []
        self.retention_curves: list[dict[str, Any]] = []
        self.chunks: list[dict[str, Any]] = []

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        upper = sql.strip().upper()
        if "FROM CHANNEL_VIDEOS" in upper:
            owner_id, channel_id = args
            return [
                r
                for r in self.channel_videos
                if r["owner_id"] == owner_id
                and (channel_id is None or r["channel_id"] == channel_id)
            ]

        if "FROM RETENTION_CURVES" in upper:
            owner_id = args[0]
            return [r for r in self.retention_curves if r["owner_id"] == owner_id]

        if "FROM CHUNKS" in upper:
            video_ids = set(args[0])
            rows = [c for c in self.chunks if c["video_id"] in video_ids]
            rows.sort(key=lambda c: (c["video_id"], float(c["start_time"])))
            return rows

        return []


def _make_client() -> tuple[TestClient, _FakePrepublishPool]:
    app = FastAPI()
    pool = _FakePrepublishPool()
    app.state.db_pool = pool
    app.include_router(prepublish_router, prefix="/api")
    return TestClient(app), pool


def _seed_user_a(pool: _FakePrepublishPool) -> None:
    pool.channel_videos.append(
        {
            "owner_id": "creator-a",
            "channel_id": "UC_CREATOR_A",
            "video_id": "vid_a1",
            "title": "Camera Lighting Mistakes That Ruin Your Hook",
            "view_count": 24500,
            "like_count": 1400,
            "comment_count": 95,
            "published_at": datetime.now(UTC),
        }
    )
    pool.retention_curves.append(
        {
            "owner_id": "creator-a",
            "video_id": "vid_a1",
            "source": "csv",
            "duration_seconds": 120,
            "points_json": json.dumps(
                [
                    {"t_sec": 0, "retention_pct": 100.0},
                    {"t_sec": 10, "retention_pct": 95.0},
                    {"t_sec": 22, "retention_pct": 70.0},  # -25.0% early drop
                ]
            ),
        }
    )
    pool.chunks.append(
        {
            "chunk_id": "chunk-a1",
            "video_id": "vid_a1",
            "text": "Before testing the camera lighting setup, let me pitch today's sponsor.",
            "start_time": 8.0,
            "end_time": 38.0,
            "chunk_type": "body",
        }
    )


def test_prepublish_requires_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", False)
    client, _ = _make_client()

    assert (
        client.post(
            "/api/prepublish/check",
            json={
                "title": "My Next Camera Test",
                "script": "Here is what happened when I tested three lenses.",
            },
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/prepublish/check",
            headers={"X-User-Id": "attacker"},
            json={
                "title": "My Next Camera Test",
                "script": "Here is what happened when I tested three lenses.",
            },
        ).status_code
        == 401
    )


def test_prepublish_owner_isolation_and_missing_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    _seed_user_a(pool)

    # User B probes User A's channel_id and video_ids explicitly
    resp = client.post(
        "/api/prepublish/check",
        headers={"X-User-Id": "creator-b"},
        json={
            "title": "Camera Lighting Secrets",
            "script": "Watch this lighting breakdown.",
            "channel_id": "UC_CREATOR_A",
            "video_ids": ["vid_a1"],
            "goal": "hook",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["matched_prior_videos"] == []
    assert "Camera Lighting Mistakes" not in resp.text
    assert any("No connected YouTube channel videos" in m for m in body["missing_data"])
    assert any("No owner retention curves" in m for m in body["missing_data"])
    assert any("CTR" in m for m in body["missing_data"])


def test_prepublish_links_prior_videos_dropoffs_and_enforces_f3_framing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    _seed_user_a(pool)

    resp = client.post(
        "/api/prepublish/check",
        headers={"X-User-Id": "creator-a"},
        json={
            "title": "3 Camera Lighting Mistakes You Still Make",
            "script": (
                "Hey guys welcome back! Before jumping in to this sponsor setup, "
                "this guaranteed trick fixes every lighting problem in two minutes."
            ),
            "goal": "retention",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["goal"] == "retention"

    # Matches User A's earlier video + aligned drop-off citation
    assert len(body["matched_prior_videos"]) == 1
    prior = body["matched_prior_videos"][0]
    assert prior["video_id"] == "vid_a1"
    assert prior["citation_tag"] == "[0:16]"
    assert "-25.0%" in prior["reason"]

    # Title notes surface overlap with prior video
    assert any("Camera Lighting Mistakes That Ruin Your Hook" in n for n in body["title_notes"])

    # Hook feedback flags preamble and links to prior drop-off with hypothesis framing
    assert any("preamble" in f.lower() for f in body["hook_feedback"])
    assert any("-25.0%" in f and "[0:16]" in f for f in body["hook_feedback"])

    # Risk flags catch preamble, repeated early-drop pattern, and promissory phrasing
    assert any("Intro preamble risk" in r for r in body["risk_flags"])
    assert any("Repeated early-drop pattern" in r for r in body["risk_flags"])
    assert any("Overclaiming" in r for r in body["risk_flags"])

    # F3 non-promissory / missing-data disclosures
    assert "do not guarantee" in body["epistemic_note"].lower()
    assert "hypotheses" in body["epistemic_note"].lower()
    assert any("demographics" in m.lower() for m in body["missing_data"])
