// Shared types — kept manually in sync with apps/api/app/schemas.py.
// Kept in sync with apps/api/app/schemas.py manually.

export interface VideoMetadata {
  video_id: string;
  url: string;
  title: string;
  channel_name: string;
  channel_id?: string | null;
  follower_count?: number | null;
  view_count: number;
  like_count: number;
  comment_count: number;
  engagement_rate: number;
  duration_seconds?: number | null;
  upload_date?: string | null;
  thumbnail_url?: string | null;
  language?: string | null;
  transcript_source?: "native_captions" | "whisper_fallback" | null;
  ingested_at: string;
  cache_hit?: boolean | null;
  ingest_ms?: number | null;
  chunk_count?: number | null;
}

export interface IngestProgressEvent {
  video_label: "A" | "B";
  stage: string;
  message: string;
  cache_hit?: boolean;
  chunk_count?: number;
  ingest_ms?: number;
}

export interface IngestVideoDoneEvent {
  video_label: "A" | "B";
  video: VideoMetadata;
}

export interface IngestResponse {
  video_a: VideoMetadata;
  video_b: VideoMetadata;
}

export type QueryClass =
  | "single_video"
  | "comparison"
  | "hook"
  | "engagement_stats";

export type RetrievalMode =
  | "structured_stats"
  | "metadata_filter"
  | "hybrid_rrf_parallel"
  | "hybrid_rrf_scoped";

export interface Citation {
  video_id: string;
  video_label: "A" | "B";
  start_time: number;
  end_time: number;
  chunk_type: string;
  text_preview: string;
}

export interface UnsupportedClaim {
  tag: string;
  claim: string;
  verdict?: "partial" | "unsupported";
  reason: string;
}

export interface GroundingTelemetry {
  total_citations: number;
  verified_citations: number;
  unverified_citations: number;
  grounding_rate: number;
  verified_tags: string[];
  invalid_tags: string[];
  retrieval_ms?: number | null;
  ttft_ms?: number | null;
  total_ms?: number | null;
  window_seconds?: [number, number] | null;
  out_of_window_citations?: string[];
  uncited_claims?: number | null;
  claim_total?: number | null;
  claim_supported?: number | null;
  claim_partial?: number | null;
  claim_unsupported?: number | null;
  claim_support_rate?: number | null;
  unsupported_claims?: UnsupportedClaim[];
  claim_check_status?: "ok" | "skipped" | "error" | null;
}

export interface ChatMetadataEvent {
  query_class: QueryClass;
  retrieval_mode?: RetrievalMode;
  retrieval_ms?: number;
  citations: Citation[];
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  query_class?: QueryClass;
  retrieval_mode?: RetrievalMode;
  retrieval_ms?: number;
  citations?: Citation[];
  grounding?: GroundingTelemetry;
  // Client-only flags
  isStreaming?: boolean;
}

export interface ThreadHistoryResponse {
  thread_id: string;
  video_a_id?: string | null;
  video_b_id?: string | null;
  messages: Array<{
    role: "user" | "assistant";
    content: string;
    citations: Citation[];
    created_at: string;
  }>;
}

export interface ProjectItem {
  id: string;
  owner_id: string;
  title: string;
  video_a_url: string;
  video_b_url: string;
  video_a_id: string;
  video_b_id: string;
  thread_id: string;
  created_at: string;
  updated_at: string;
}

export interface ProjectCreateInput {
  title: string;
  video_a_url: string;
  video_b_url: string;
  thread_id?: string | null;
}

export interface ChannelConnection {
  id: string;
  owner_id: string;
  provider: string;
  channel_id: string;
  channel_title: string;
  scopes: string[];
  stats_fetched_at?: string | null;
  expires_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChannelAuthorizeResponse {
  authorize_url: string;
  state: string;
}

export interface ChannelVideo {
  id: string;
  connection_id: string;
  video_id: string;
  title: string;
  view_count: number;
  like_count: number;
  comment_count: number;
  published_at?: string | null;
  fetched_at: string;
  expires_at: string;
}

export interface ChannelSyncResponse {
  connection: ChannelConnection;
  synced_count: number;
  videos: ChannelVideo[];
}

export type RetentionSource = "csv" | "json" | "youtube_analytics";

export interface RetentionPoint {
  t_sec: number;
  retention_pct: number;
}

export interface RetentionDropOff {
  start_sec: number;
  end_sec: number;
  from_pct: number;
  to_pct: number;
  drop_pct: number;
  delta_pct: number;
  citation_tag?: string | null;
  chunk_id?: string | null;
  chunk_start_sec?: number | null;
  chunk_end_sec?: number | null;
  chunk_type?: string | null;
  transcript_excerpt?: string | null;
}

export interface RetentionCurve {
  id: string;
  owner_id: string;
  video_id: string;
  source: RetentionSource;
  duration_seconds?: number | null;
  points: RetentionPoint[];
  drop_offs: RetentionDropOff[];
  created_at: string;
  updated_at: string;
}

export interface RetentionImportInput {
  video_id: string;
  source: RetentionSource;
  duration_seconds?: number | null;
  points?: RetentionPoint[];
  csv_text?: string;
  drop_threshold_pct?: number;
  max_dropoffs?: number;
}

export type PrepublishGoal = "retention" | "hook" | "clarity";

export interface PrepublishCheckInput {
  title: string;
  script: string;
  channel_id?: string | null;
  video_ids?: string[] | null;
  goal?: PrepublishGoal;
}

export interface MatchedPriorVideo {
  video_id: string;
  title: string;
  reason: string;
  citation_tag?: string | null;
}

export interface PrepublishCheckResult {
  goal: PrepublishGoal;
  title_notes: string[];
  hook_feedback: string[];
  matched_prior_videos: MatchedPriorVideo[];
  risk_flags: string[];
  missing_data: string[];
  epistemic_note: string;
}

export interface CommentSourceItem {
  comment_id: string;
  author_label?: string | null;
  text: string;
  like_count: number;
  published_at?: string | null;
}

export interface CommentInsightGroup {
  topic: string;
  count: number;
  comments: CommentSourceItem[];
}

export interface CommentInsightsResult {
  video_id: string;
  total_comments: number;
  questions: CommentInsightGroup[];
  requests: CommentInsightGroup[];
  praise_or_feedback: CommentInsightGroup[];
  expires_at?: string | null;
  retention_note: string;
}

export interface CommentInputItem {
  comment_id?: string | null;
  author_label?: string | null;
  text: string;
  like_count?: number;
  published_at?: string | null;
}

export interface CommentsImportInput {
  video_id: string;
  comments?: CommentInputItem[];
  raw_text?: string;
}

export interface CommentsImportResult {
  video_id: string;
  imported_count: number;
  expires_at: string;
  insights: CommentInsightsResult;
}

export interface ChannelAuditExample {
  video_id: string;
  title: string;
  metric_label: string;
  metric_value: number;
  citation_tag?: string | null;
}

export interface ChannelAuditDistribution {
  video_count: number;
  median_views: number;
  q1_views: number;
  q3_views: number;
  iqr_views: number;
  median_engagement_rate: number;
  top_quartile_avg_views: number;
  bottom_quartile_avg_views: number;
  top_examples: ChannelAuditExample[];
  bottom_examples: ChannelAuditExample[];
}

export interface ChannelAuditPattern {
  pattern_type: "distribution" | "title_format" | "retention_dropoff";
  summary: string;
  sample_size: number;
  examples: ChannelAuditExample[];
}

export interface ChannelAuditResult {
  connection_id: string;
  channel_id: string;
  channel_title: string;
  audited_video_count: number;
  requested_limit: number;
  distribution: ChannelAuditDistribution;
  patterns: ChannelAuditPattern[];
  missing_data: string[];
  epistemic_note: string;
}

export type WatchTargetKind = "channel" | "topic";

export interface WatchTarget {
  id: string;
  owner_id: string;
  kind: WatchTargetKind;
  target_value: string;
  label: string;
  cadence: "weekly";
  created_at: string;
}

export interface WatchTargetCreateInput {
  kind: WatchTargetKind;
  target_value: string;
  label?: string | null;
  cadence?: "weekly";
}

export interface WatchSnapshot {
  id: string;
  target_id: string;
  video_id: string;
  title: string;
  published_at?: string | null;
  metric_note: string;
  fetched_at: string;
  expires_at: string;
}

export interface WatchSnapshotItemInput {
  title: string;
  video_id: string;
  published_at?: string | null;
  metric_note?: string;
}

export interface WatchDigestGroup {
  target: WatchTarget;
  snapshot_count: number;
  summary: string;
  items: WatchSnapshot[];
}

export interface WatchDigestResult {
  generated_at: string;
  cadence: "weekly";
  retention_days: number;
  target_count: number;
  total_snapshots: number;
  groups: WatchDigestGroup[];
  missing_data: string[];
  epistemic_note: string;
}

export type VisualHookSource = "frames_json" | "manifest" | "youtube_thumbs";
export type HookPacingTag =
  | "pattern_interrupt"
  | "proof_flash"
  | "question_card"
  | "static_intro";

export interface VisualHookFrameInput {
  t_sec: number;
  scene_cut_score?: number;
  ocr_summary?: string;
  framing_note?: string;
  hook_pattern_tag?: HookPacingTag | null;
}

export interface VisualHookAnalyzeInput {
  video_id: string;
  source?: VisualHookSource;
  window_seconds?: number;
  frames?: VisualHookFrameInput[];
  timestamps_sec?: number[];
}

export interface VisualHookFrame {
  t_sec: number;
  scene_cut_score: number;
  is_scene_cut: boolean;
  ocr_summary: string;
  framing_note: string;
  hook_pattern_tag: HookPacingTag;
  citation_tag: string;
}

export interface VisualHookSummary {
  frame_count: number;
  scene_cut_count: number;
  cut_density_per_10s: number;
  dominant_pacing_tag: HookPacingTag;
  earliest_payoff_sec?: number | null;
  earliest_payoff_note?: string | null;
  ocr_frame_count: number;
  aligned_drop_offs: RetentionDropOff[];
  observations: string[];
}

export interface VisualHookAnalysis {
  id: string;
  owner_id: string;
  video_id: string;
  source: VisualHookSource;
  window_seconds: number;
  frames: VisualHookFrame[];
  summary: VisualHookSummary;
  missing_data: string[];
  epistemic_note: string;
  retention_days: number;
  created_at: string;
  updated_at: string;
  expires_at: string;
}
