"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  FileCheck2,
  Info,
  Loader2,
  Sparkles,
} from "lucide-react";
import {
  AUTH_CHANGED_EVENT,
  ApiError,
  type ProjectAuthOptions,
  listConnectedChannels,
  resolveProjectAuth,
  runPrepublishCheck,
} from "@/lib/api";
import type { PrepublishCheckResult, PrepublishGoal } from "@/lib/types";

interface PrepublishPanelProps {
  disabled?: boolean;
}

export function PrepublishPanel({ disabled = false }: PrepublishPanelProps) {
  const [auth, setAuth] = useState<ProjectAuthOptions | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [status, setStatus] = useState<"signed_out" | "authenticated">(
    "signed_out"
  );
  const [expanded, setExpanded] = useState(true);
  const [title, setTitle] = useState("");
  const [script, setScript] = useState("");
  const [goal, setGoal] = useState<PrepublishGoal>("retention");
  const [channelId, setChannelId] = useState("");
  const [connectedChannelId, setConnectedChannelId] = useState<string | null>(
    null
  );
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [result, setResult] = useState<PrepublishCheckResult | null>(null);

  const syncAuthState = useCallback(async () => {
    const creds = await resolveProjectAuth();
    setAuth(creds);
    setAuthChecked(true);
    if (!creds) {
      setStatus("signed_out");
      setConnectedChannelId(null);
      setResult(null);
      return;
    }

    setStatus("authenticated");
    try {
      const channels = await listConnectedChannels(creds);
      const firstId = channels[0]?.channel_id ?? null;
      setConnectedChannelId(firstId);
      setChannelId((prev) => prev || firstId || "");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setStatus("signed_out");
        setConnectedChannelId(null);
        setResult(null);
      }
    }
  }, []);

  useEffect(() => {
    void syncAuthState();
    const onAuthChanged = () => {
      void syncAuthState();
    };
    window.addEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    };
  }, [syncAuthState]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!auth || disabled || submitting) return;

    const cleanTitle = title.trim();
    const cleanScript = script.trim();
    if (!cleanTitle || !cleanScript) {
      setErrorMsg("Enter both a draft title and script to run the check.");
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    try {
      const checked = await runPrepublishCheck(
        {
          title: cleanTitle,
          script: cleanScript,
          goal,
          channel_id: channelId.trim() || undefined,
        },
        auth
      );
      setResult(checked);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setStatus("signed_out");
        setResult(null);
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Pre-publish check failed."
        );
      }
    } finally {
      setSubmitting(false);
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
          <FileCheck2 className="w-3 h-3" />
          <span>Pre-Publish Checker</span>
        </span>
        {expanded ? (
          <ChevronUp className="w-3.5 h-3.5" />
        ) : (
          <ChevronDown className="w-3.5 h-3.5" />
        )}
      </button>

      {expanded && status === "signed_out" && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          Sign in to check draft titles and scripts against your earlier
          videos and retention curves.
        </div>
      )}

      {expanded && status === "authenticated" && (
        <div className="space-y-2.5">
          {errorMsg && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-200">
              {errorMsg}
            </div>
          )}

          <form
            onSubmit={(e) => void handleSubmit(e)}
            className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-3 space-y-2"
          >
            <div className="flex items-center gap-2">
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Draft YouTube title..."
                maxLength={300}
                className="flex-1 min-w-0 rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2.5 py-1.5 text-xs text-gray-900 dark:text-white placeholder:text-gray-400 focus:outline-none focus:ring-1 focus:ring-[#7C3AED]"
              />
              <select
                value={goal}
                onChange={(e) => setGoal(e.target.value as PrepublishGoal)}
                aria-label="Pre-publish goal"
                className="rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1.5 text-[11px] font-mono text-gray-800 dark:text-white/85"
              >
                <option value="retention">retention</option>
                <option value="hook">hook</option>
                <option value="clarity">clarity</option>
              </select>
            </div>

            {connectedChannelId !== null && (
              <div className="flex items-center gap-1.5">
                <input
                  type="text"
                  value={channelId}
                  onChange={(e) => setChannelId(e.target.value)}
                  placeholder="Optional channel ID"
                  className="flex-1 min-w-0 rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1 text-[11px] font-mono text-gray-800 dark:text-white/85 focus:outline-none focus:ring-1 focus:ring-[#7C3AED]"
                />
                {channelId !== connectedChannelId && (
                  <button
                    type="button"
                    onClick={() => setChannelId(connectedChannelId)}
                    className="rounded border border-purple-500/30 bg-purple-500/10 px-2 py-1 text-[10px] text-purple-700 dark:text-purple-300 cursor-pointer"
                  >
                    Use synced
                  </button>
                )}
              </div>
            )}

            <textarea
              value={script}
              onChange={(e) => setScript(e.target.value)}
              rows={4}
              placeholder="Paste your opening lines or full script..."
              className="w-full rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2.5 py-1.5 text-xs text-gray-900 dark:text-white placeholder:text-gray-400 focus:outline-none focus:ring-1 focus:ring-[#7C3AED]"
            />

            <button
              type="submit"
              disabled={
                submitting || disabled || !title.trim() || !script.trim()
              }
              className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg bg-[#7C3AED] hover:bg-[#6D28D9] px-3 py-1.5 text-xs font-medium text-white transition-colors cursor-pointer disabled:opacity-50"
            >
              {submitting ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Sparkles className="w-3.5 h-3.5" />
              )}
              <span>
                {submitting ? "Checking draft..." : "Run pre-publish check"}
              </span>
            </button>
          </form>

          {result && (
            <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/80 dark:bg-white/[0.03] p-3 space-y-3 text-[11px]">
              {result.title_notes.length > 0 && (
                <div className="space-y-1">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/50">
                    Title Notes
                  </div>
                  <ul className="space-y-1 text-gray-700 dark:text-white/80">
                    {result.title_notes.map((note, idx) => (
                      <li key={idx} className="flex items-start gap-1.5">
                        <CheckCircle2 className="w-3 h-3 text-purple-500 mt-0.5 shrink-0" />
                        <span>{note}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {result.hook_feedback.length > 0 && (
                <div className="space-y-1">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/50">
                    Hook Feedback ({result.goal})
                  </div>
                  <ul className="space-y-1 text-gray-700 dark:text-white/80">
                    {result.hook_feedback.map((item, idx) => (
                      <li key={idx} className="leading-snug">
                        • {item}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {result.risk_flags.length > 0 && (
                <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-2 space-y-1">
                  <div className="inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-wider text-amber-800 dark:text-amber-300">
                    <AlertTriangle className="w-3 h-3" />
                    <span>Risk Flags</span>
                  </div>
                  <ul className="space-y-1 text-amber-900 dark:text-amber-100">
                    {result.risk_flags.map((flag, idx) => (
                      <li key={idx}>• {flag}</li>
                    ))}
                  </ul>
                </div>
              )}

              {result.matched_prior_videos.length > 0 && (
                <div className="space-y-1.5">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/50">
                    Matched Prior Videos
                  </div>
                  <div className="space-y-1.5">
                    {result.matched_prior_videos.map((vid) => (
                      <div
                        key={vid.video_id}
                        className="rounded-lg border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-2 space-y-0.5"
                      >
                        <div className="flex items-center justify-between gap-1.5">
                          <span className="font-medium text-gray-900 dark:text-white/90 truncate">
                            {vid.title}
                          </span>
                          {vid.citation_tag && (
                            <span className="rounded px-1.5 py-0.5 text-[10px] font-mono bg-purple-500/15 text-purple-700 dark:text-purple-300 shrink-0">
                              {vid.citation_tag}
                            </span>
                          )}
                        </div>
                        <div className="text-[10px] text-gray-600 dark:text-white/60 leading-snug">
                          {vid.reason}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {result.missing_data.length > 0 && (
                <div className="space-y-1 border-t border-gray-200 dark:border-white/8 pt-2">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/45">
                    Missing Data
                  </div>
                  <ul className="space-y-0.5 text-[10px] text-gray-500 dark:text-white/50">
                    {result.missing_data.map((gap, idx) => (
                      <li key={idx}>• {gap}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="flex items-start gap-1.5 rounded-lg border border-gray-200 dark:border-white/8 bg-gray-50 dark:bg-white/[0.02] p-2 text-[10px] text-gray-600 dark:text-white/60 leading-snug">
                <Info className="w-3 h-3 mt-0.5 shrink-0 text-gray-400" />
                <span>{result.epistemic_note}</span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
