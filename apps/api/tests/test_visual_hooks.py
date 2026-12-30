"""Unit and integration tests for F14 owner-scoped visual hook analysis."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.routes.visual_hooks import (
    MAX_VISUAL_HOOK_FRAMES,
    purge_expired_visual_hooks,
)
from app.routes.visual_hooks import router as visual_hooks_router


class _FakeVisualHooksPool:
    """In-memory asyncpg.Pool stand-in for /api/visual-hooks queries."""

    def __init__(self) -> None:
        self.analyses: dict[tuple[str, str], dict[str, Any]] = {}
        self.curves: dict[tuple[str, str], dict[str, Any]] = {}
        self.chunks: dict[str, list[dict[str, Any]]] = {}

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        upper = sql.strip().upper()
        if "FROM CHUNKS" in upper:
            video_id = args[0]
            rows = list(self.chunks.get(video_id, []))
            rows.sort(key=lambda c: float(c["start_time"]))
            return rows

        if upper.startswith("DELETE FROM VISUAL_HOOK_ANALYSES"):
            if "EXPIRES_AT <= NOW()" in upper:
                now = datetime.now(UTC)
                expired = [
                    k for k, v in self.analyses.items() if v["expires_at"] <= now
                ]
                for k in expired:
                    del self.analyses[k]
                return [{"id": k[1]} for k in expired]

            owner_id, video_id = args
            key = (owner_id, video_id)
            row = self.analyses.pop(key, None)
            return [{"id": row["id"]}] if row else []

        return []

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        upper = sql.strip().upper()
        if "FROM RETENTION_CURVES" in upper:
            owner_id, video_id = args
            return self.curves.get((owner_id, video_id))

        if upper.startswith("INSERT INTO VISUAL_HOOK_ANALYSES"):
            (
                owner_id,
                video_id,
                source,
                window_seconds,
                frames_json,
                summary_json,
                expires_at,
            ) = args
            now = datetime.now(UTC)
            key = (owner_id, video_id)
            existing = self.analyses.get(key)
            if existing:
                existing.update(
                    {
                        "source": source,
                        "window_seconds": window_seconds,
                        "frames_json": frames_json,
                        "summary_json": summary_json,
                        "expires_at": expires_at,
                        "updated_at": now,
                    }
                )
                return existing

            row = {
                "id": str(uuid.uuid4()),
                "owner_id": owner_id,
                "video_id": video_id,
                "source": source,
                "window_seconds": window_seconds,
                "frames_json": frames_json,
                "summary_json": summary_json,
                "created_at": now,
                "updated_at": now,
                "expires_at": expires_at,
            }
            self.analyses[key] = row
            return row

        if "FROM VISUAL_HOOK_ANALYSES" in upper:
            owner_id, video_id = args
            row = self.analyses.get((owner_id, video_id))
            if row and row["expires_at"] > datetime.now(UTC):
                return row
            return None

        return None


def _make_client() -> tuple[TestClient, _FakeVisualHooksPool]:
    app = FastAPI()
    pool = _FakeVisualHooksPool()
    app.state.db_pool = pool
    app.include_router(visual_hooks_router, prefix="/api")
    return TestClient(app), pool


def test_visual_hooks_require_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", False)
    client, _ = _make_client()

    assert (
        client.post(
            "/api/visual-hooks/analyze",
            json={"video_id": "dQw4w9WgXcQ", "timestamps_sec": [0.0, 2.5]},
        ).status_code
        == 401
    )
    assert client.get("/api/visual-hooks/dQw4w9WgXcQ").status_code == 401
    assert client.delete("/api/visual-hooks/dQw4w9WgXcQ").status_code == 401
    assert (
        client.get(
            "/api/visual-hooks/dQw4w9WgXcQ",
            headers={"X-User-Id": "attacker"},
        ).status_code
        == 401
    )


def test_visual_hooks_bounds_and_sanitization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, _ = _make_client()
    headers = {"X-User-Id": "creator-a"}

    # Exceeding MAX_VISUAL_HOOK_FRAMES (24) -> 422
    too_many = [{"t_sec": float(i), "scene_cut_score": 0.1} for i in range(MAX_VISUAL_HOOK_FRAMES + 1)]
    assert (
        client.post(
            "/api/visual-hooks/analyze",
            headers=headers,
            json={"video_id": "vid_bounds", "frames": too_many},
        ).status_code
        == 422
    )

    # Out-of-range t_sec -> 422
    assert (
        client.post(
            "/api/visual-hooks/analyze",
            headers=headers,
            json={
                "video_id": "vid_bounds",
                "frames": [{"t_sec": 125.0, "scene_cut_score": 0.5}],
            },
        ).status_code
        == 422
    )

    # Control chars stripped from ocr_summary & framing_note
    resp = client.post(
        "/api/visual-hooks/analyze",
        headers=headers,
        json={
            "video_id": "vid_clean",
            "source": "frames_json",
            "window_seconds": 30,
            "frames": [
                {
                    "t_sec": 0.5,
                    "scene_cut_score": 0.8,
                    "ocr_summary": "Result:\x00 40% faster?\x07",
                    "framing_note": "Tight close-up\nwith text card",
                }
            ],
        },
    )
    assert resp.status_code == 200
    f0 = resp.json()["frames"][0]
    assert "\x00" not in f0["ocr_summary"]
    assert "\x07" not in f0["ocr_summary"]
    assert f0["ocr_summary"] == "Result: 40% faster?"
    assert f0["framing_note"] == "Tight close-up with text card"


def test_visual_hooks_pacing_retention_alignment_and_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    user_a = {"X-User-Id": "creator-a"}
    user_b = {"X-User-Id": "creator-b"}

    # Seed User A retention curve + transcript chunks
    pool.curves[("creator-a", "vid_hook_1")] = {
        "owner_id": "creator-a",
        "video_id": "vid_hook_1",
        "points_json": json.dumps(
            [
                {"t_sec": 0, "retention_pct": 100.0},
                {"t_sec": 6, "retention_pct": 98.5},  # 1.5% dip (below 3.0 threshold)
                {"t_sec": 16, "retention_pct": 75.5},  # -23.0% early drop
            ]
        ),
    }
    pool.chunks["vid_hook_1"] = [
        {
            "chunk_id": "ch-intro",
            "text": "Here is the final lens test result before any intro.",
            "start_time": 0.0,
            "end_time": 18.0,
            "chunk_type": "intro_15s",
        }
    ]

    resp = client.post(
        "/api/visual-hooks/analyze",
        headers=user_a,
        json={
            "video_id": "https://www.youtube.com/watch?v=vid_hook_01",
            "source": "frames_json",
            "window_seconds": 30,
            "frames": [
                {"t_sec": 11.0, "scene_cut_score": 0.72, "ocr_summary": "Before vs After 3x"},
                {"t_sec": 0.0, "scene_cut_score": 0.65, "ocr_summary": "Why did this lens win?"},
                {"t_sec": 4.2, "scene_cut_score": 0.15, "framing_note": "Medium shot"},
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["video_id"] == "vid_hook_01"
    # Frames sorted ascending
    assert [f["t_sec"] for f in body["frames"]] == [0.0, 4.2, 11.0]
    assert body["summary"]["scene_cut_count"] == 2
    assert body["summary"]["dominant_pacing_tag"] == "pattern_interrupt"
    assert body["summary"]["earliest_payoff_sec"] == 0.0
    assert body["retention_days"] == 30
    assert "guarantee" in body["epistemic_note"].lower()
    # Missing curve/chunks for vid_hook_01 disclosed cleanly
    assert any("No owner retention curve" in m for m in body["missing_data"])

    # Now analyze vid_hook_1 where curve + chunks exist
    resp2 = client.post(
        "/api/visual-hooks/analyze",
        headers=user_a,
        json={
            "video_id": "vid_hook_1",
            "source": "manifest",
            "window_seconds": 20,
            "timestamps_sec": [0.0, 5.0, 10.0],
        },
    )
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert len(body2["summary"]["aligned_drop_offs"]) == 1
    drop = body2["summary"]["aligned_drop_offs"][0]
    assert drop["drop_pct"] == 23.0
    assert drop["citation_tag"] == "[0:11]"
    assert any("OCR descriptors" in m for m in body2["missing_data"])

    # Owner isolation: User B gets 404 on GET and DELETE
    assert client.get("/api/visual-hooks/vid_hook_1", headers=user_b).status_code == 404
    assert client.delete("/api/visual-hooks/vid_hook_1", headers=user_b).status_code == 404
    assert ("creator-a", "vid_hook_1") in pool.analyses

    # User A can GET and DELETE
    assert client.get("/api/visual-hooks/vid_hook_1", headers=user_a).status_code == 200
    del_resp = client.delete("/api/visual-hooks/vid_hook_1", headers=user_a)
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "video_id": "vid_hook_1"}
    assert client.get("/api/visual-hooks/vid_hook_1", headers=user_a).status_code == 404


@pytest.mark.asyncio
async def test_visual_hooks_30_day_expiry_and_purge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "allow_dev_auth_header", True)
    client, pool = _make_client()
    user_a = {"X-User-Id": "creator-a"}
    now = datetime.now(UTC)

    payload_summary = json.dumps(
        {
            "summary": {
                "frame_count": 1,
                "scene_cut_count": 0,
                "cut_density_per_10s": 0.0,
                "dominant_pacing_tag": "static_intro",
                "ocr_frame_count": 0,
                "aligned_drop_offs": [],
                "observations": ["obs"],
            },
            "missing_data": [],
            "epistemic_note": "note",
        }
    )
    payload_frames = json.dumps(
        [
            {
                "t_sec": 0.0,
                "scene_cut_score": 0.0,
                "is_scene_cut": False,
                "ocr_summary": "",
                "framing_note": "",
                "hook_pattern_tag": "static_intro",
                "citation_tag": "[0:00]",
            }
        ]
    )

    pool.analyses[("creator-a", "vid_expired")] = {
        "id": str(uuid.uuid4()),
        "owner_id": "creator-a",
        "video_id": "vid_expired",
        "source": "manifest",
        "window_seconds": 30,
        "frames_json": payload_frames,
        "summary_json": payload_summary,
        "created_at": now - timedelta(days=31),
        "updated_at": now - timedelta(days=31),
        "expires_at": now - timedelta(minutes=5),
    }
    pool.analyses[("creator-a", "vid_fresh")] = {
        "id": str(uuid.uuid4()),
        "owner_id": "creator-a",
        "video_id": "vid_fresh",
        "source": "manifest",
        "window_seconds": 30,
        "frames_json": payload_frames,
        "summary_json": payload_summary,
        "created_at": now - timedelta(days=1),
        "updated_at": now - timedelta(days=1),
        "expires_at": now + timedelta(days=29),
    }

    assert client.get("/api/visual-hooks/vid_expired", headers=user_a).status_code == 404
    assert client.get("/api/visual-hooks/vid_fresh", headers=user_a).status_code == 200

    purged = await purge_expired_visual_hooks(pool)
    assert purged == {"deleted_analyses": 1}
    assert ("creator-a", "vid_expired") not in pool.analyses
    assert ("creator-a", "vid_fresh") in pool.analyses
