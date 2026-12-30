"""Pydantic schemas shared across routes.

These are wire-format types — the JSON shape the frontend sees. Keep them
flat and serializable; do not put DB types here.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl

# ─── Ingest ───────────────────────────────────────────────────────────────


class IngestRequest(BaseModel):
    url_a: HttpUrl
    url_b: HttpUrl


class VideoMetadata(BaseModel):
    video_id: str
    url: str
    title: str
    channel_name: str
    channel_id: str | None = None
    follower_count: int | None = None
    view_count: int
    like_count: int
    comment_count: int
    engagement_rate: float
    duration_seconds: int | None = None
    upload_date: date | None = None
    thumbnail_url: str | None = None
    language: str | None = None
    transcript_source: Literal["native_captions", "whisper_fallback"] | None = None
    ingested_at: datetime
    cache_hit: bool | None = None
    ingest_ms: int | None = None
    chunk_count: int | None = None


class IngestResponse(BaseModel):
    video_a: VideoMetadata
    video_b: VideoMetadata


# ─── Chat ─────────────────────────────────────────────────────────────────


QueryClass = Literal["single_video", "comparison", "hook", "engagement_stats"]


class ChatRequest(BaseModel):
    thread_id: str = Field(..., description="Client-generated thread ID")
    video_a_id: str
    video_b_id: str
    question: str


class Citation(BaseModel):
    """One citation that the frontend will render as a clickable badge."""

    video_id: str
    video_label: Literal["A", "B"]
    start_time: float
    end_time: float
    chunk_type: str
    text_preview: str = Field(..., description="First ~120 chars of the chunk")


class UnsupportedClaim(BaseModel):
    """Flagged claim whose cited chunk does not fully entail the statement."""

    tag: str
    claim: str
    verdict: Literal["partial", "unsupported"] | None = None
    reason: str


class GroundingTelemetry(BaseModel):
    """Post-generation structural and claim-level citation verification payload."""

    total_citations: int
    verified_citations: int
    unverified_citations: int
    grounding_rate: float
    verified_tags: list[str]
    invalid_tags: list[str]
    retrieval_ms: float | None = None
    ttft_ms: float | None = None
    total_ms: float | None = None
    window_seconds: list[int] | None = None
    out_of_window_citations: list[str] = []
    uncited_claims: int | None = None
    claim_total: int | None = None
    claim_supported: int | None = None
    claim_partial: int | None = None
    claim_unsupported: int | None = None
    claim_support_rate: float | None = None
    unsupported_claims: list[UnsupportedClaim] = []
    claim_check_status: Literal["ok", "skipped", "error"] | None = None


# ─── Threads ──────────────────────────────────────────────────────────────


class ThreadMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    citations: list[Citation] = []
    created_at: datetime


class ThreadHistory(BaseModel):
    thread_id: str
    video_a_id: str | None = None
    video_b_id: str | None = None
    messages: list[ThreadMessage] = []


# ─── Projects (Saved Comparisons) ─────────────────────────────────────────


class ProjectCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    video_a_url: str = Field(..., min_length=1, max_length=500)
    video_b_url: str = Field(..., min_length=1, max_length=500)
    thread_id: str | None = Field(default=None, min_length=1, max_length=128)


class ProjectOut(BaseModel):
    id: str
    owner_id: str
    title: str
    video_a_url: str
    video_b_url: str
    video_a_id: str
    video_b_id: str
    thread_id: str
    created_at: datetime
    updated_at: datetime


# ─── Connected Channels (F8 OAuth) ────────────────────────────────────────


class ChannelAuthorizeOut(BaseModel):
    authorize_url: str
    state: str


class ChannelCallbackRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=2000)
    state: str = Field(..., min_length=1, max_length=2000)


class ChannelConnectionOut(BaseModel):
    id: str
    owner_id: str
    provider: str
    channel_id: str
    channel_title: str
    scopes: list[str]
    stats_fetched_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ChannelVideoOut(BaseModel):
    id: str
    connection_id: str
    video_id: str
    title: str
    view_count: int
    like_count: int
    comment_count: int
    published_at: datetime | None = None
    fetched_at: datetime
    expires_at: datetime


class ChannelSyncOut(BaseModel):
    connection: ChannelConnectionOut
    synced_count: int
    videos: list[ChannelVideoOut]


# ─── Retention Curves & Drop-Off Alignment (F9) ───────────────────────────


class RetentionPoint(BaseModel):
    t_sec: int = Field(..., ge=0, le=86400)
    retention_pct: float = Field(..., ge=0.0, le=100.0)


class RetentionImportRequest(BaseModel):
    video_id: str = Field(..., min_length=1, max_length=300)
    source: Literal["csv", "json", "youtube_analytics"] = "json"
    duration_seconds: int | None = Field(default=None, ge=1, le=86400)
    points: list[RetentionPoint] | None = None
    csv_text: str | None = Field(default=None, max_length=250_000)
    drop_threshold_pct: float = Field(default=3.0, ge=0.5, le=100.0)
    max_dropoffs: int = Field(default=5, ge=1, le=20)


class RetentionDropOff(BaseModel):
    start_sec: int
    end_sec: int
    from_pct: float
    to_pct: float
    drop_pct: float
    delta_pct: float
    citation_tag: str | None = None
    chunk_id: str | None = None
    chunk_start_sec: float | None = None
    chunk_end_sec: float | None = None
    chunk_type: str | None = None
    transcript_excerpt: str | None = None


class RetentionCurveOut(BaseModel):
    id: str
    owner_id: str
    video_id: str
    source: Literal["csv", "json", "youtube_analytics"]
    duration_seconds: int | None = None
    points: list[RetentionPoint]
    drop_offs: list[RetentionDropOff]
    created_at: datetime
    updated_at: datetime


# ─── Pre-Publish Checker (F10) ────────────────────────────────────────────


class PrepublishCheckRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    script: str = Field(..., min_length=1, max_length=30000)
    channel_id: str | None = Field(default=None, max_length=128)
    video_ids: list[str] | None = Field(default=None, max_length=25)
    goal: Literal["retention", "hook", "clarity"] = "retention"


class MatchedPriorVideo(BaseModel):
    video_id: str
    title: str
    reason: str
    citation_tag: str | None = None


class PrepublishCheckOut(BaseModel):
    goal: Literal["retention", "hook", "clarity"]
    title_notes: list[str]
    hook_feedback: list[str]
    matched_prior_videos: list[MatchedPriorVideo]
    risk_flags: list[str]
    missing_data: list[str]
    epistemic_note: str


# ─── Comment Insights (F11) ───────────────────────────────────────────────


class CommentInput(BaseModel):
    comment_id: str | None = Field(default=None, max_length=128)
    author_label: str | None = Field(default=None, max_length=64)
    text: str = Field(..., min_length=1, max_length=3000)
    like_count: int = Field(default=0, ge=0, le=100_000_000)
    published_at: datetime | None = None


class CommentsImportRequest(BaseModel):
    video_id: str = Field(..., min_length=1, max_length=300)
    comments: list[CommentInput] | None = None
    raw_text: str | None = Field(default=None, max_length=150_000)


class CommentSourceItem(BaseModel):
    comment_id: str
    author_label: str | None = None
    text: str
    like_count: int
    published_at: datetime | None = None


class CommentInsightGroup(BaseModel):
    topic: str
    count: int
    comments: list[CommentSourceItem]


class CommentInsightsOut(BaseModel):
    video_id: str
    total_comments: int
    questions: list[CommentInsightGroup]
    requests: list[CommentInsightGroup]
    praise_or_feedback: list[CommentInsightGroup]
    expires_at: datetime | None = None
    retention_note: str


class CommentsImportOut(BaseModel):
    video_id: str
    imported_count: int
    expires_at: datetime
    insights: CommentInsightsOut


# ─── Channel Audit Across 20–50 Videos (F12) ──────────────────────────────


class ChannelAuditExample(BaseModel):
    video_id: str
    title: str
    metric_label: str
    metric_value: float
    citation_tag: str | None = None


class ChannelAuditDistribution(BaseModel):
    video_count: int
    median_views: float
    q1_views: float
    q3_views: float
    iqr_views: float
    median_engagement_rate: float
    top_quartile_avg_views: float
    bottom_quartile_avg_views: float
    top_examples: list[ChannelAuditExample]
    bottom_examples: list[ChannelAuditExample]


class ChannelAuditPattern(BaseModel):
    pattern_type: Literal["distribution", "title_format", "retention_dropoff"]
    summary: str
    sample_size: int
    examples: list[ChannelAuditExample]


class ChannelAuditOut(BaseModel):
    connection_id: str
    channel_id: str
    channel_title: str
    audited_video_count: int
    requested_limit: int
    distribution: ChannelAuditDistribution
    patterns: list[ChannelAuditPattern]
    missing_data: list[str]
    epistemic_note: str


# ─── Competitor & Topic Watch Weekly Digest (F13) ────────────────────────


class WatchTargetCreate(BaseModel):
    kind: Literal["channel", "topic"]
    target_value: str = Field(..., min_length=1, max_length=200)
    label: str | None = Field(default=None, max_length=120)
    cadence: Literal["weekly"] = "weekly"


class WatchTargetOut(BaseModel):
    id: str
    owner_id: str
    kind: Literal["channel", "topic"]
    target_value: str
    label: str
    cadence: Literal["weekly"]
    created_at: datetime


class WatchSnapshotItemInput(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    video_id: str = Field(..., min_length=1, max_length=300)
    published_at: datetime | None = None
    metric_note: str = Field(default="", max_length=300)


class WatchSnapshotCreateRequest(BaseModel):
    target_id: str = Field(..., min_length=1, max_length=64)
    items: list[WatchSnapshotItemInput] = Field(..., min_length=1, max_length=50)


class WatchSnapshotOut(BaseModel):
    id: str
    target_id: str
    video_id: str
    title: str
    published_at: datetime | None = None
    metric_note: str
    fetched_at: datetime
    expires_at: datetime


class WatchDigestGroup(BaseModel):
    target: WatchTargetOut
    snapshot_count: int
    summary: str
    items: list[WatchSnapshotOut]


class WatchDigestOut(BaseModel):
    generated_at: datetime
    cadence: Literal["weekly"]
    retention_days: int
    target_count: int
    total_snapshots: int
    groups: list[WatchDigestGroup]
    missing_data: list[str]
    epistemic_note: str


# ─── Visual Hook Analysis (F14) ───────────────────────────────────────────


VisualHookSource = Literal["frames_json", "manifest", "youtube_thumbs"]
HookPacingTag = Literal[
    "pattern_interrupt",
    "proof_flash",
    "question_card",
    "static_intro",
]


class VisualHookFrameInput(BaseModel):
    t_sec: float = Field(..., ge=0.0, le=120.0)
    scene_cut_score: float = Field(default=0.0, ge=0.0, le=1.0)
    ocr_summary: str = Field(default="", max_length=400)
    framing_note: str = Field(default="", max_length=300)
    hook_pattern_tag: HookPacingTag | None = None


class VisualHookAnalyzeRequest(BaseModel):
    video_id: str = Field(..., min_length=1, max_length=300)
    source: VisualHookSource = "frames_json"
    window_seconds: int = Field(default=30, ge=5, le=120)
    frames: list[VisualHookFrameInput] | None = None
    timestamps_sec: list[float] | None = None


class VisualHookFrameOut(BaseModel):
    t_sec: float
    scene_cut_score: float
    is_scene_cut: bool
    ocr_summary: str
    framing_note: str
    hook_pattern_tag: HookPacingTag
    citation_tag: str


class VisualHookSummaryOut(BaseModel):
    frame_count: int
    scene_cut_count: int
    cut_density_per_10s: float
    dominant_pacing_tag: HookPacingTag
    earliest_payoff_sec: float | None = None
    earliest_payoff_note: str | None = None
    ocr_frame_count: int
    aligned_drop_offs: list[RetentionDropOff] = []
    observations: list[str]


class VisualHookAnalysisOut(BaseModel):
    id: str
    owner_id: str
    video_id: str
    source: VisualHookSource
    window_seconds: int
    frames: list[VisualHookFrameOut]
    summary: VisualHookSummaryOut
    missing_data: list[str]
    epistemic_note: str
    retention_days: int
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
