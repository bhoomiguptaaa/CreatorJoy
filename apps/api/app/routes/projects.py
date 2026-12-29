"""Owner-scoped saved comparison projects routes (/api/projects)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.auth import CurrentUser, get_current_user
from app.db import get_pool
from app.schemas import ProjectCreate, ProjectOut
from app.services.youtube import InvalidYouTubeUrlError, canonical_url, extract_video_id

router = APIRouter()

_PROJECT_COLUMNS = """
    id::text AS id,
    owner_id,
    title,
    video_a_url,
    video_b_url,
    video_a_id,
    video_b_id,
    thread_id,
    created_at,
    updated_at
"""


def _row_to_project(row: Any) -> ProjectOut:
    return ProjectOut(
        id=str(row["id"]),
        owner_id=row["owner_id"],
        title=row["title"],
        video_a_url=row["video_a_url"],
        video_b_url=row["video_b_url"],
        video_a_id=row["video_a_id"],
        video_b_id=row["video_b_id"],
        thread_id=row["thread_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _validate_uuid(project_id: str) -> str:
    try:
        return str(uuid.UUID(project_id))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        ) from None


def _parse_youtube_pair(url_a: str, url_b: str) -> tuple[str, str]:
    try:
        vid_a = extract_video_id(url_a.strip())
    except InvalidYouTubeUrlError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid video_a_url: {exc}",
        ) from exc

    try:
        vid_b = extract_video_id(url_b.strip())
    except InvalidYouTubeUrlError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid video_b_url: {exc}",
        ) from exc

    return vid_a, vid_b


@router.get("/projects", response_model=list[ProjectOut])
async def list_projects(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> list[ProjectOut]:
    """List saved projects owned by the authenticated user."""
    pool = get_pool(request.app)
    rows = await pool.fetch(
        f"""
        SELECT {_PROJECT_COLUMNS}
        FROM projects
        WHERE owner_id = $1
        ORDER BY created_at DESC
        """,
        current_user.id,
    )
    return [_row_to_project(r) for r in rows]


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ProjectCreate,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> ProjectOut:
    """Create a saved comparison project owned by the authenticated user."""
    vid_a, vid_b = _parse_youtube_pair(body.video_a_url, body.video_b_url)
    thread_id = (body.thread_id or "").strip() or str(uuid.uuid4())
    url_a = body.video_a_url.strip()
    url_b = body.video_b_url.strip()
    if url_a == vid_a:
        url_a = canonical_url(vid_a)
    if url_b == vid_b:
        url_b = canonical_url(vid_b)

    pool = get_pool(request.app)
    row = await pool.fetchrow(
        f"""
        INSERT INTO projects (
            owner_id, title, video_a_url, video_b_url,
            video_a_id, video_b_id, thread_id
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7)
        RETURNING {_PROJECT_COLUMNS}
        """,
        current_user.id,
        body.title.strip(),
        url_a,
        url_b,
        vid_a,
        vid_b,
        thread_id,
    )
    return _row_to_project(row)


@router.get("/projects/{project_id}", response_model=ProjectOut)
async def get_project(
    project_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> ProjectOut:
    """Fetch a single project if owned by current_user; return 404 otherwise."""
    valid_id = _validate_uuid(project_id)
    pool = get_pool(request.app)
    row = await pool.fetchrow(
        f"""
        SELECT {_PROJECT_COLUMNS}
        FROM projects
        WHERE id = $1::uuid
        """,
        valid_id,
    )
    if not row or row["owner_id"] != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return _row_to_project(row)


@router.delete("/projects/{project_id}")
async def delete_project(
    project_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Delete a project only after verifying ownership."""
    valid_id = _validate_uuid(project_id)
    pool = get_pool(request.app)
    row = await pool.fetchrow(
        "SELECT id::text AS id, owner_id FROM projects WHERE id = $1::uuid",
        valid_id,
    )
    if not row or row["owner_id"] != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )

    await pool.execute(
        "DELETE FROM projects WHERE id = $1::uuid AND owner_id = $2",
        valid_id,
        current_user.id,
    )
    return {"deleted": True, "id": valid_id}
