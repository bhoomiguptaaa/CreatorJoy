"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  HelpCircle,
  Loader2,
  MessageSquareText,
  Sparkles,
  ThumbsUp,
  Trash2,
  Upload,
} from "lucide-react";
import {
  AUTH_CHANGED_EVENT,
  ApiError,
  type ProjectAuthOptions,
  deleteVideoComments,
  getCommentInsights,
  importVideoComments,
  resolveProjectAuth,
} from "@/lib/api";
import type {
  CommentInsightGroup,
  CommentInsightsResult,
  VideoMetadata,
} from "@/lib/types";

interface CommentInsightsPanelProps {
  videoA: VideoMetadata | null;
  videoB: VideoMetadata | null;
  ingesting?: boolean;
}

function InsightBucketSection({
  title,
  groups,
  badgeClassName,
  icon,
}: {
  title: string;
  groups: CommentInsightGroup[];
  badgeClassName: string;
  icon: React.ReactNode;
}) {
  const [expandedTopics, setExpandedTopics] = useState<Record<string, boolean>>(
    {}
  );

  if (groups.length === 0) return null;

  const toggleTopic = (topic: string) => {
    setExpandedTopics((prev) => ({
      ...prev,
      [topic]: prev[topic] === undefined ? false : !prev[topic],
    }));
  };

  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-1 font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/50">
        {icon}
        <span>{title}</span>
      </div>
      <div className="space-y-1.5">
        {groups.map((group) => {
          const isOpen = expandedTopics[group.topic] ?? true;
          return (
            <div
              key={group.topic}
              className="rounded-lg border border-gray-200 dark:border-white/8 bg-white/80 dark:bg-white/[0.02] p-2 space-y-1.5"
            >
              <button
                type="button"
                onClick={() => toggleTopic(group.topic)}
                className="w-full flex items-center justify-between gap-2 text-left cursor-pointer"
              >
                <span className="inline-flex items-center gap-1 text-[11px] font-medium text-gray-900 dark:text-white/90 truncate">
                  {isOpen ? (
                    <ChevronDown className="w-3 h-3 text-gray-400 shrink-0" />
                  ) : (
                    <ChevronRight className="w-3 h-3 text-gray-400 shrink-0" />
                  )}
                  <span className="truncate">{group.topic}</span>
                </span>
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-mono font-semibold shrink-0 ${badgeClassName}`}
                >
                  {group.count}
                </span>
              </button>

              {isOpen && (
                <div className="space-y-1 pl-4 border-l border-gray-200 dark:border-white/10">
                  {group.comments.map((c) => (
                    <div
                      key={c.comment_id}
                      className="text-[11px] text-gray-700 dark:text-white/75 leading-snug space-y-0.5"
                    >
                      <p>{c.text}</p>
                      <div className="flex items-center gap-2 text-[10px] font-mono text-gray-400 dark:text-white/40">
                        <span>{c.author_label || "Viewer"}</span>
                        <span>·</span>
                        <span>{c.comment_id}</span>
                        {c.like_count > 0 && (
                          <>
                            <span>·</span>
                            <span className="inline-flex items-center gap-0.5">
                              <ThumbsUp className="w-2.5 h-2.5" />
                              {c.like_count}
                            </span>
                          </>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function CommentInsightsPanel({
  videoA,
  videoB,
  ingesting = false,
}: CommentInsightsPanelProps) {
  const [selectedLabel, setSelectedLabel] = useState<"A" | "B">("A");
  const [auth, setAuth] = useState<ProjectAuthOptions | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [status, setStatus] = useState<
    "signed_out" | "loading" | "authenticated"
  >("signed_out");
  const [insights, setInsights] = useState<CommentInsightsResult | null>(null);
  const [rawText, setRawText] = useState("");
  const [showImport, setShowImport] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const activeVideo =
    selectedLabel === "A" ? videoA ?? videoB : videoB ?? videoA;
  const activeLabel: "A" | "B" =
    selectedLabel === "B" && videoB ? "B" : videoA ? "A" : "B";

  const loadInsights = useCallback(
    async (creds: ProjectAuthOptions, videoId: string) => {
      setStatus("loading");
      setErrorMsg(null);
      try {
        const res = await getCommentInsights(videoId, creds);
        setInsights(res);
        setShowImport(false);
        setStatus("authenticated");
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setInsights(null);
          setStatus("signed_out");
          return;
        }
        if (err instanceof ApiError && err.status === 404) {
          setInsights(null);
          setStatus("authenticated");
          return;
        }
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Could not load comment insights."
        );
        setStatus("authenticated");
      }
    },
    []
  );

  const refreshAll = useCallback(async () => {
    const creds = await resolveProjectAuth();
    setAuth(creds);
    setAuthChecked(true);
    if (!creds) {
      setInsights(null);
      setStatus("signed_out");
      return;
    }
    if (!activeVideo?.video_id) {
      setInsights(null);
      setStatus("authenticated");
      return;
    }
    await loadInsights(creds, activeVideo.video_id);
  }, [activeVideo?.video_id, loadInsights]);

  useEffect(() => {
    void refreshAll();
    const onAuthChanged = () => {
      void refreshAll();
    };
    window.addEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    };
  }, [refreshAll]);

  const handleImport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!auth || !activeVideo || submitting || ingesting) return;

    const trimmed = rawText.trim();
    if (!trimmed) {
      setErrorMsg("Paste one comment per line first.");
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await importVideoComments(
        {
          video_id: activeVideo.video_id,
          raw_text: trimmed,
        },
        auth
      );
      setInsights(res.insights);
      setShowImport(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setInsights(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Failed to import comments."
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async () => {
    if (!auth || !activeVideo || !insights || deleting) return;
    setDeleting(true);
    setErrorMsg(null);
    try {
      await deleteVideoComments(activeVideo.video_id, auth);
      setInsights(null);
      setShowImport(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setInsights(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Could not delete stored comments."
        );
      }
    } finally {
      setDeleting(false);
    }
  };

  if (!authChecked) {
    return null;
  }

  return (
    <div className="pt-2 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-widest text-gray-500 dark:text-[#6B7280] font-mono">
          <MessageSquareText className="w-3 h-3" />
          <span>Comment Insights</span>
        </div>

        {(videoA || videoB) && status === "authenticated" && (
          <div className="flex items-center gap-1">
            {videoA && videoB && (
              <div className="inline-flex rounded-md border border-gray-200 dark:border-white/10 p-0.5 bg-white/70 dark:bg-white/[0.03]">
                {(["A", "B"] as const).map((lbl) => (
                  <button
                    key={lbl}
                    type="button"
                    onClick={() => setSelectedLabel(lbl)}
                    className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold transition-colors cursor-pointer ${
                      activeLabel === lbl
                        ? lbl === "A"
                          ? "bg-[#7C3AED] text-white"
                          : "bg-cyan-600 text-white"
                        : "text-gray-500 dark:text-white/50 hover:text-gray-900 dark:hover:text-white"
                    }`}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            )}

            {insights && (
              <>
                <button
                  type="button"
                  onClick={() => setShowImport((v) => !v)}
                  title="Import more comments"
                  className="p-1 rounded text-gray-400 hover:text-gray-700 dark:text-white/45 dark:hover:text-white/85 transition-colors cursor-pointer"
                >
                  <Upload className="w-3 h-3" />
                </button>
                <button
                  type="button"
                  onClick={() => void handleDelete()}
                  disabled={deleting}
                  title="Delete stored comments for this video"
                  aria-label="Delete stored comments"
                  className="p-1 rounded text-gray-400 hover:text-rose-500 dark:text-white/45 dark:hover:text-rose-400 transition-colors cursor-pointer disabled:opacity-40"
                >
                  {deleting ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : (
                    <Trash2 className="w-3 h-3" />
                  )}
                </button>
              </>
            )}
          </div>
        )}
      </div>

      {status === "signed_out" && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          Sign in to group viewer questions and topic requests from comments.
        </div>
      )}

      {status === "loading" && (
        <div className="flex items-center gap-2 rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          <Loader2 className="w-3 h-3 animate-spin" />
          <span>Loading comment insights...</span>
        </div>
      )}

      {errorMsg && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-200">
          {errorMsg}
        </div>
      )}

      {status === "authenticated" &&
        activeVideo &&
        (!insights || showImport) && (
          <form
            onSubmit={(e) => void handleImport(e)}
            className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-3 space-y-2"
          >
            <div className="text-[11px] font-medium text-gray-700 dark:text-white/80 truncate">
              Video {activeLabel}: {activeVideo.title}
            </div>

            <textarea
              value={rawText}
              onChange={(e) => setRawText(e.target.value)}
              rows={4}
              placeholder={
                "Paste comments (one per line):\nWhat mic did you use?\nCould you make a part 2 on lighting?"
              }
              className="w-full rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1.5 text-[11px] text-gray-900 dark:text-white/90 placeholder:text-gray-400 focus:outline-none focus:ring-1 focus:ring-[#7C3AED]"
            />

            <div className="flex items-center gap-2">
              <button
                type="submit"
                disabled={submitting || ingesting || !rawText.trim()}
                className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg bg-[#7C3AED] hover:bg-[#6D28D9] px-3 py-1.5 text-[11px] font-medium text-white transition-colors cursor-pointer disabled:opacity-50"
              >
                {submitting ? (
                  <Loader2 className="w-3 h-3 animate-spin" />
                ) : (
                  <Upload className="w-3 h-3" />
                )}
                <span>{submitting ? "Grouping..." : "Import & group"}</span>
              </button>

              {insights && (
                <button
                  type="button"
                  onClick={() => setShowImport(false)}
                  className="rounded-lg border border-gray-300 dark:border-white/10 px-2.5 py-1.5 text-[11px] text-gray-600 dark:text-white/60 hover:text-gray-900 dark:hover:text-white cursor-pointer"
                >
                  Cancel
                </button>
              )}
            </div>
          </form>
        )}

      {status === "authenticated" && insights && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.03] p-3 space-y-3">
          <div className="flex items-center justify-between text-[10px] font-mono text-gray-500 dark:text-white/50">
            <span>
              Video {activeLabel} · {insights.total_comments} comments
            </span>
            <span>30d retention</span>
          </div>

          <InsightBucketSection
            title="Questions"
            groups={insights.questions}
            badgeClassName="bg-purple-500/15 text-purple-700 dark:text-purple-300"
            icon={<HelpCircle className="w-3 h-3 text-purple-500" />}
          />

          <InsightBucketSection
            title="Requests"
            groups={insights.requests}
            badgeClassName="bg-cyan-500/15 text-cyan-700 dark:text-cyan-300"
            icon={<Sparkles className="w-3 h-3 text-cyan-500" />}
          />

          <InsightBucketSection
            title="Feedback & Praise"
            groups={insights.praise_or_feedback}
            badgeClassName="bg-gray-500/15 text-gray-700 dark:text-white/70"
            icon={<MessageSquareText className="w-3 h-3 text-gray-400" />}
          />

          <div className="text-[10px] text-gray-400 dark:text-white/40 leading-snug border-t border-gray-200 dark:border-white/8 pt-2">
            {insights.retention_note}
          </div>
        </div>
      )}
    </div>
  );
}
