"use client";

import { useCallback, useEffect, useState } from "react";
import {
  BarChart3,
  ChevronDown,
  ChevronUp,
  Info,
  Loader2,
  Play,
  Sparkles,
} from "lucide-react";
import {
  AUTH_CHANGED_EVENT,
  ApiError,
  type ProjectAuthOptions,
  listConnectedChannels,
  resolveProjectAuth,
  runChannelAudit,
} from "@/lib/api";
import { formatCount, formatRate } from "@/lib/format";
import type {
  ChannelAuditExample,
  ChannelAuditResult,
  ChannelConnection,
} from "@/lib/types";

interface ChannelAuditPanelProps {
  disabled?: boolean;
  onSeekVideoTimestamp?: (videoId: string, seconds: number) => void;
}

function parseCitationSeconds(tag: string): number {
  const cleaned = tag.replace(/[\[\]]/g, "");
  const parts = cleaned.split(":").map((p) => Number(p));
  if (parts.some((n) => Number.isNaN(n))) return 0;
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  return 0;
}

function formatExampleMetric(ex: ChannelAuditExample): string {
  if (ex.metric_label === "views") {
    return `${formatCount(ex.metric_value)} views`;
  }
  if (ex.metric_label === "drop_pct") {
    return `-${ex.metric_value.toFixed(1)}% drop`;
  }
  if (ex.metric_label === "engagement_rate") {
    return `${formatRate(ex.metric_value)} eng.`;
  }
  return `${ex.metric_value} ${ex.metric_label}`;
}

export function ChannelAuditPanel({
  disabled = false,
  onSeekVideoTimestamp,
}: ChannelAuditPanelProps) {
  const [auth, setAuth] = useState<ProjectAuthOptions | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [status, setStatus] = useState<
    "signed_out" | "loading" | "authenticated"
  >("signed_out");
  const [expanded, setExpanded] = useState(true);
  const [channel, setChannel] = useState<ChannelConnection | null>(null);
  const [limit, setLimit] = useState<number>(30);
  const [running, setRunning] = useState(false);
  const [audit, setAudit] = useState<ChannelAuditResult | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadChannelState = useCallback(async () => {
    const creds = await resolveProjectAuth();
    setAuth(creds);
    setAuthChecked(true);
    if (!creds) {
      setChannel(null);
      setAudit(null);
      setStatus("signed_out");
      return;
    }

    setStatus("loading");
    setErrorMsg(null);
    try {
      const items = await listConnectedChannels(creds);
      setChannel(items[0] ?? null);
      setStatus("authenticated");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setChannel(null);
        setAudit(null);
        setStatus("signed_out");
        return;
      }
      setErrorMsg(
        err instanceof ApiError
          ? err.detail
          : "Could not load channel for audit."
      );
      setStatus("authenticated");
    }
  }, []);

  useEffect(() => {
    void loadChannelState();
    const onAuthChanged = () => {
      void loadChannelState();
    };
    window.addEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    };
  }, [loadChannelState]);

  const handleRunAudit = async () => {
    if (!auth || !channel || running || disabled) return;
    setRunning(true);
    setErrorMsg(null);
    try {
      const res = await runChannelAudit(channel.id, limit, auth);
      setAudit(res);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setChannel(null);
        setAudit(null);
        setStatus("signed_out");
      } else if (err instanceof ApiError && err.status === 404) {
        setChannel(null);
        setAudit(null);
      } else {
        setErrorMsg(
          err instanceof ApiError ? err.detail : "Channel audit failed."
        );
      }
    } finally {
      setRunning(false);
    }
  };

  const handleCitationJump = (videoId: string, citationTag: string) => {
    const seconds = parseCitationSeconds(citationTag);
    if (onSeekVideoTimestamp) {
      onSeekVideoTimestamp(videoId, seconds);
    } else {
      window.open(
        `https://www.youtube.com/watch?v=${encodeURIComponent(
          videoId
        )}&t=${Math.floor(seconds)}s`,
        "_blank",
        "noopener,noreferrer"
      );
    }
  };

  if (!authChecked) {
    return null;
  }

  return (
    <div className="pt-2 space-y-2">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="w-full flex items-center justify-between gap-2 text-[10px] font-bold uppercase tracking-widest text-gray-500 dark:text-[#6B7280] font-mono cursor-pointer hover:text-gray-800 dark:hover:text-white/80 transition-colors"
      >
        <span className="inline-flex items-center gap-1.5">
          <BarChart3 className="w-3 h-3" />
          <span>Channel Audit (20–50 Videos)</span>
        </span>
        {expanded ? (
          <ChevronUp className="w-3.5 h-3.5" />
        ) : (
          <ChevronDown className="w-3.5 h-3.5" />
        )}
      </button>

      {expanded && status === "signed_out" && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          Sign in and connect your YouTube channel to audit patterns across
          20–50 uploads.
        </div>
      )}

      {expanded && status === "loading" && (
        <div className="flex items-center gap-2 rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          <Loader2 className="w-3 h-3 animate-spin" />
          <span>Checking connected channel...</span>
        </div>
      )}

      {expanded && errorMsg && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-200">
          {errorMsg}
        </div>
      )}

      {expanded && status === "authenticated" && !channel && (
        <div className="rounded-xl border border-dashed border-gray-200 dark:border-white/10 px-3 py-2 text-[11px] text-gray-500 dark:text-white/45">
          Connect and sync a YouTube channel above to run a multi-video audit.
        </div>
      )}

      {expanded && status === "authenticated" && channel && (
        <div className="space-y-2.5">
          <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-3 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-medium text-gray-800 dark:text-white/85 truncate">
                {channel.channel_title}
              </span>
              <select
                value={limit}
                onChange={(e) => setLimit(Number(e.target.value))}
                aria-label="Channel audit video limit"
                className="rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-1.5 py-0.5 text-[10px] font-mono text-gray-800 dark:text-white/85"
              >
                <option value={20}>20 videos</option>
                <option value={30}>30 videos</option>
                <option value={50}>50 videos</option>
              </select>
            </div>

            <button
              type="button"
              onClick={() => void handleRunAudit()}
              disabled={running || disabled}
              className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg bg-[#7C3AED] hover:bg-[#6D28D9] px-3 py-1.5 text-xs font-medium text-white transition-colors cursor-pointer disabled:opacity-50"
            >
              {running ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Sparkles className="w-3.5 h-3.5" />
              )}
              <span>{running ? "Auditing channel..." : "Run channel audit"}</span>
            </button>
          </div>

          {audit && (
            <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/80 dark:bg-white/[0.03] p-3 space-y-3 text-[11px]">
              <div className="flex items-center justify-between text-[10px] font-mono text-gray-500 dark:text-white/50">
                <span>{audit.audited_video_count} audited videos</span>
                <span>limit {audit.requested_limit}</span>
              </div>

              <div className="grid grid-cols-3 gap-1.5 rounded-lg border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-2 text-center">
                <div>
                  <div className="text-[9px] font-mono uppercase text-gray-400">
                    Median Views
                  </div>
                  <div className="text-xs font-semibold tabular-nums text-gray-900 dark:text-white">
                    {formatCount(audit.distribution.median_views)}
                  </div>
                </div>
                <div>
                  <div className="text-[9px] font-mono uppercase text-gray-400">
                    IQR Spread
                  </div>
                  <div className="text-xs font-semibold tabular-nums text-gray-900 dark:text-white">
                    {formatCount(audit.distribution.iqr_views)}
                  </div>
                </div>
                <div>
                  <div className="text-[9px] font-mono uppercase text-gray-400">
                    Median Eng.
                  </div>
                  <div className="text-xs font-semibold tabular-nums text-gray-900 dark:text-white">
                    {formatRate(audit.distribution.median_engagement_rate)}
                  </div>
                </div>
              </div>

              {audit.patterns.map((pattern) => (
                <div
                  key={pattern.pattern_type}
                  className="rounded-lg border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-2 space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[10px] uppercase tracking-wider text-purple-700 dark:text-purple-300 font-semibold">
                      {pattern.pattern_type.replace("_", " ")}
                    </span>
                    <span className="text-[10px] font-mono text-gray-400">
                      n={pattern.sample_size}
                    </span>
                  </div>
                  <p className="text-[11px] text-gray-700 dark:text-white/80 leading-snug">
                    {pattern.summary}
                  </p>
                  {pattern.examples.length > 0 && (
                    <div className="space-y-1 pt-1 border-t border-gray-200/80 dark:border-white/8">
                      {pattern.examples.map((ex, idx) => (
                        <div
                          key={`${pattern.pattern_type}-${ex.video_id}-${idx}`}
                          className="flex items-center justify-between gap-1.5 text-[10px]"
                        >
                          <span className="text-gray-800 dark:text-white/85 truncate">
                            {ex.title}
                          </span>
                          <div className="flex items-center gap-1 shrink-0 font-mono">
                            <span className="text-gray-500 dark:text-white/55">
                              {formatExampleMetric(ex)}
                            </span>
                            {ex.citation_tag && (
                              <button
                                type="button"
                                onClick={() =>
                                  handleCitationJump(
                                    ex.video_id,
                                    ex.citation_tag as string
                                  )
                                }
                                title="Jump to timestamp example"
                                className="inline-flex items-center gap-0.5 rounded px-1 py-0.5 bg-purple-500/15 text-purple-700 dark:text-purple-300 hover:bg-purple-500/25 cursor-pointer"
                              >
                                <Play className="w-2.5 h-2.5" />
                                <span>{ex.citation_tag}</span>
                              </button>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))}

              {audit.missing_data.length > 0 && (
                <div className="space-y-1 border-t border-gray-200 dark:border-white/8 pt-2">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/45">
                    Missing Data
                  </div>
                  <ul className="space-y-0.5 text-[10px] text-gray-500 dark:text-white/50">
                    {audit.missing_data.map((gap, idx) => (
                      <li key={idx}>• {gap}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="flex items-start gap-1.5 rounded-lg border border-gray-200 dark:border-white/8 bg-gray-50 dark:bg-white/[0.02] p-2 text-[10px] text-gray-600 dark:text-white/60 leading-snug">
                <Info className="w-3 h-3 mt-0.5 shrink-0 text-gray-400" />
                <span>{audit.epistemic_note}</span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
