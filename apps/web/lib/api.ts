// Thin typed client for the FastAPI backend.
//
// All requests bypass Next.js's dev-server proxy via an absolute URL.
// Reasons:
//   - The proxy buffers SSE responses (chat would arrive as a blob)
//   - The proxy times out long-running requests (ingest of long videos
//     gets cut to a generic 500 even though the backend eventually returns 200)
//
// Set NEXT_PUBLIC_API_URL in .env.local to the FastAPI origin
// (http://127.0.0.1:8000 locally, your Render URL in prod).
// CORS is preconfigured on the backend for http://localhost:3000.

import type {
  ChannelAuditResult,
  ChannelAuthorizeResponse,
  ChannelConnection,
  ChannelSyncResponse,
  CommentInsightsResult,
  CommentsImportInput,
  CommentsImportResult,
  IngestResponse,
  PrepublishCheckInput,
  PrepublishCheckResult,
  ProjectCreateInput,
  ProjectItem,
  RetentionCurve,
  RetentionImportInput,
  ThreadHistoryResponse,
  VisualHookAnalysis,
  VisualHookAnalyzeInput,
  WatchDigestResult,
  WatchSnapshot,
  WatchSnapshotItemInput,
  WatchTarget,
  WatchTargetCreateInput,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "";

export const AUTH_TOKEN_KEY = "creatorjoy_auth_token";
export const DEV_USER_ID_KEY = "creatorjoy_dev_user_id";
export const AUTH_CHANGED_EVENT = "creatorjoy-auth-changed";

interface ClerkWindow extends Window {
  Clerk?: {
    session?: {
      getToken?: () => Promise<string | null>;
    } | null;
  };
}

export interface ProjectAuthOptions {
  bearerToken?: string | null;
  devUserId?: string | null;
}

export async function resolveProjectAuth(): Promise<ProjectAuthOptions | null> {
  if (typeof window === "undefined") return null;

  try {
    const clerkToken = await (window as ClerkWindow).Clerk?.session?.getToken?.();
    if (clerkToken && clerkToken.trim()) {
      return { bearerToken: clerkToken.trim() };
    }
  } catch {
    // Ignore Clerk lookup failures when Clerk is not mounted
  }

  try {
    const storedToken = window.localStorage.getItem(AUTH_TOKEN_KEY)?.trim();
    if (storedToken) {
      return { bearerToken: storedToken };
    }
  } catch {
    // Ignore storage read errors
  }

  if (isDevProjectAuthEnabled()) {
    try {
      const devId =
        window.localStorage.getItem(DEV_USER_ID_KEY)?.trim() ||
        process.env.NEXT_PUBLIC_DEV_USER_ID?.trim();
      if (devId) {
        return { devUserId: devId };
      }
    } catch {
      const envDevId = process.env.NEXT_PUBLIC_DEV_USER_ID?.trim();
      if (envDevId) {
        return { devUserId: envDevId };
      }
    }
  }

  return null;
}

export function isDevProjectAuthEnabled(): boolean {
  return (
    process.env.NODE_ENV !== "production" ||
    process.env.NEXT_PUBLIC_ALLOW_DEV_AUTH === "true"
  );
}

export function buildProjectAuthHeaders(
  auth?: ProjectAuthOptions,
): Record<string, string> {
  const token = auth?.bearerToken?.trim();
  if (token) {
    return { Authorization: `Bearer ${token}` };
  }
  const devUserId = auth?.devUserId?.trim();
  if (devUserId && isDevProjectAuthEnabled()) {
    return { "X-User-Id": devUserId };
  }
  return {};
}

class ApiError extends Error {
  constructor(public status: number, public detail: string) {
    super(detail);
  }
}

async function jsonOrThrow<T>(res: Response): Promise<T> {
  if (res.ok) return res.json();
  let detail = `${res.status} ${res.statusText}`;
  try {
    const body = await res.json();
    detail = body.detail ?? detail;
  } catch {
    // body wasn't JSON; keep status text
  }
  throw new ApiError(res.status, detail);
}

export async function ingestVideos(
  urlA: string,
  urlB: string,
  signal?: AbortSignal,
): Promise<IngestResponse> {
  const res = await fetch(`${API_BASE}/api/ingest`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url_a: urlA, url_b: urlB }),
    signal,
  });
  return jsonOrThrow<IngestResponse>(res);
}

export function buildIngestStreamUrl(urlA: string, urlB: string): string {
  const qs = new URLSearchParams({
    url_a: urlA,
    url_b: urlB,
  });
  return `${API_BASE}/api/ingest/stream?${qs.toString()}`;
}

export async function fetchThreadHistory(
  threadId: string,
  signal?: AbortSignal,
): Promise<ThreadHistoryResponse> {
  const res = await fetch(
    `${API_BASE}/api/threads/${encodeURIComponent(threadId)}`,
    { signal },
  );
  return jsonOrThrow<ThreadHistoryResponse>(res);
}

/**
 * Build the /api/chat URL for an EventSource. Same absolute-URL approach
 * as the other endpoints — bypasses dev-server SSE buffering.
 */
export function buildChatUrl(params: {
  threadId: string;
  videoAId: string;
  videoBId: string;
  question: string;
}): string {
  const qs = new URLSearchParams({
    thread_id: params.threadId,
    video_a_id: params.videoAId,
    video_b_id: params.videoBId,
    question: params.question,
  });
  return `${API_BASE}/api/chat?${qs.toString()}`;
}

export async function listProjects(
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<ProjectItem[]> {
  const res = await fetch(`${API_BASE}/api/projects`, {
    headers: buildProjectAuthHeaders(auth),
    signal,
  });
  return jsonOrThrow<ProjectItem[]>(res);
}

export async function createProject(
  input: ProjectCreateInput,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<ProjectItem> {
  const res = await fetch(`${API_BASE}/api/projects`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...buildProjectAuthHeaders(auth),
    },
    body: JSON.stringify(input),
    signal,
  });
  return jsonOrThrow<ProjectItem>(res);
}

export async function deleteProject(
  projectId: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<{ deleted: boolean; id: string }> {
  const res = await fetch(
    `${API_BASE}/api/projects/${encodeURIComponent(projectId)}`,
    {
      method: "DELETE",
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<{ deleted: boolean; id: string }>(res);
}

export async function getYouTubeAuthorizeUrl(
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<ChannelAuthorizeResponse> {
  const res = await fetch(`${API_BASE}/api/channels/youtube/authorize`, {
    headers: buildProjectAuthHeaders(auth),
    signal,
  });
  return jsonOrThrow<ChannelAuthorizeResponse>(res);
}

export async function completeYouTubeCallback(
  code: string,
  state: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<ChannelConnection> {
  const res = await fetch(`${API_BASE}/api/channels/youtube/callback`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...buildProjectAuthHeaders(auth),
    },
    body: JSON.stringify({ code, state }),
    signal,
  });
  return jsonOrThrow<ChannelConnection>(res);
}

export async function listConnectedChannels(
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<ChannelConnection[]> {
  const res = await fetch(`${API_BASE}/api/channels`, {
    headers: buildProjectAuthHeaders(auth),
    signal,
  });
  return jsonOrThrow<ChannelConnection[]>(res);
}

export async function syncChannel(
  connectionId: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<ChannelSyncResponse> {
  const res = await fetch(
    `${API_BASE}/api/channels/${encodeURIComponent(connectionId)}/sync`,
    {
      method: "POST",
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<ChannelSyncResponse>(res);
}

export async function disconnectChannel(
  connectionId: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<{ deleted: boolean; id: string; revoked: boolean }> {
  const res = await fetch(
    `${API_BASE}/api/channels/${encodeURIComponent(connectionId)}`,
    {
      method: "DELETE",
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<{ deleted: boolean; id: string; revoked: boolean }>(res);
}

export async function importRetentionCurve(
  input: RetentionImportInput,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<RetentionCurve> {
  const res = await fetch(`${API_BASE}/api/retention/import`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...buildProjectAuthHeaders(auth),
    },
    body: JSON.stringify(input),
    signal,
  });
  return jsonOrThrow<RetentionCurve>(res);
}

export async function getRetentionCurve(
  videoId: string,
  auth?: ProjectAuthOptions,
  options?: { thresholdPct?: number; maxDropoffs?: number },
  signal?: AbortSignal,
): Promise<RetentionCurve> {
  const qs = new URLSearchParams();
  if (options?.thresholdPct !== undefined) {
    qs.set("threshold_pct", String(options.thresholdPct));
  }
  if (options?.maxDropoffs !== undefined) {
    qs.set("max_dropoffs", String(options.maxDropoffs));
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await fetch(
    `${API_BASE}/api/retention/${encodeURIComponent(videoId)}${suffix}`,
    {
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<RetentionCurve>(res);
}

export async function deleteRetentionCurve(
  videoId: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<{ deleted: boolean; video_id: string }> {
  const res = await fetch(
    `${API_BASE}/api/retention/${encodeURIComponent(videoId)}`,
    {
      method: "DELETE",
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<{ deleted: boolean; video_id: string }>(res);
}

export async function runPrepublishCheck(
  input: PrepublishCheckInput,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<PrepublishCheckResult> {
  const res = await fetch(`${API_BASE}/api/prepublish/check`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...buildProjectAuthHeaders(auth),
    },
    body: JSON.stringify(input),
    signal,
  });
  return jsonOrThrow<PrepublishCheckResult>(res);
}

export async function importVideoComments(
  input: CommentsImportInput,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<CommentsImportResult> {
  const res = await fetch(`${API_BASE}/api/comments/import`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...buildProjectAuthHeaders(auth),
    },
    body: JSON.stringify(input),
    signal,
  });
  return jsonOrThrow<CommentsImportResult>(res);
}

export async function getCommentInsights(
  videoId: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<CommentInsightsResult> {
  const res = await fetch(
    `${API_BASE}/api/comments/${encodeURIComponent(videoId)}/insights`,
    {
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<CommentInsightsResult>(res);
}

export async function deleteVideoComments(
  videoId: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<{ deleted: boolean; video_id: string; deleted_count: number }> {
  const res = await fetch(
    `${API_BASE}/api/comments/${encodeURIComponent(videoId)}`,
    {
      method: "DELETE",
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<{ deleted: boolean; video_id: string; deleted_count: number }>(
    res,
  );
}

export async function runChannelAudit(
  connectionId: string,
  limit = 30,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<ChannelAuditResult> {
  const qs = new URLSearchParams({ limit: String(limit) });
  const res = await fetch(
    `${API_BASE}/api/channels/${encodeURIComponent(connectionId)}/audit?${qs.toString()}`,
    {
      method: "POST",
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<ChannelAuditResult>(res);
}

export async function listWatchTargets(
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<WatchTarget[]> {
  const res = await fetch(`${API_BASE}/api/watch/targets`, {
    headers: buildProjectAuthHeaders(auth),
    signal,
  });
  return jsonOrThrow<WatchTarget[]>(res);
}

export async function createWatchTarget(
  input: WatchTargetCreateInput,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<WatchTarget> {
  const res = await fetch(`${API_BASE}/api/watch/targets`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...buildProjectAuthHeaders(auth),
    },
    body: JSON.stringify(input),
    signal,
  });
  return jsonOrThrow<WatchTarget>(res);
}

export async function deleteWatchTarget(
  targetId: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<{ deleted: boolean; id: string }> {
  const res = await fetch(
    `${API_BASE}/api/watch/targets/${encodeURIComponent(targetId)}`,
    {
      method: "DELETE",
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<{ deleted: boolean; id: string }>(res);
}

export async function addWatchSnapshots(
  targetId: string,
  items: WatchSnapshotItemInput[],
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<WatchSnapshot[]> {
  const res = await fetch(`${API_BASE}/api/watch/snapshots`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...buildProjectAuthHeaders(auth),
    },
    body: JSON.stringify({ target_id: targetId, items }),
    signal,
  });
  return jsonOrThrow<WatchSnapshot[]>(res);
}

export async function getWatchDigest(
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<WatchDigestResult> {
  const res = await fetch(`${API_BASE}/api/watch/digest`, {
    headers: buildProjectAuthHeaders(auth),
    signal,
  });
  return jsonOrThrow<WatchDigestResult>(res);
}

export async function analyzeVisualHooks(
  input: VisualHookAnalyzeInput,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<VisualHookAnalysis> {
  const res = await fetch(`${API_BASE}/api/visual-hooks/analyze`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...buildProjectAuthHeaders(auth),
    },
    body: JSON.stringify(input),
    signal,
  });
  return jsonOrThrow<VisualHookAnalysis>(res);
}

export async function getVisualHookAnalysis(
  videoId: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<VisualHookAnalysis> {
  const res = await fetch(
    `${API_BASE}/api/visual-hooks/${encodeURIComponent(videoId)}`,
    {
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<VisualHookAnalysis>(res);
}

export async function deleteVisualHookAnalysis(
  videoId: string,
  auth?: ProjectAuthOptions,
  signal?: AbortSignal,
): Promise<{ deleted: boolean; video_id: string }> {
  const res = await fetch(
    `${API_BASE}/api/visual-hooks/${encodeURIComponent(videoId)}`,
    {
      method: "DELETE",
      headers: buildProjectAuthHeaders(auth),
      signal,
    },
  );
  return jsonOrThrow<{ deleted: boolean; video_id: string }>(res);
}

export { ApiError };
