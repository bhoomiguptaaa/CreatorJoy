"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Info,
  Loader2,
  Plus,
  Radar,
  RefreshCw,
  Trash2,
} from "lucide-react";
import {
  AUTH_CHANGED_EVENT,
  ApiError,
  type ProjectAuthOptions,
  createWatchTarget,
  deleteWatchTarget,
  getWatchDigest,
  listWatchTargets,
  resolveProjectAuth,
} from "@/lib/api";
import { formatDate } from "@/lib/format";
import type {
  WatchDigestResult,
  WatchTarget,
  WatchTargetKind,
} from "@/lib/types";

interface WatchDigestPanelProps {
  disabled?: boolean;
}

export function WatchDigestPanel({ disabled = false }: WatchDigestPanelProps) {
  const [auth, setAuth] = useState<ProjectAuthOptions | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [status, setStatus] = useState<
    "signed_out" | "loading" | "authenticated"
  >("signed_out");
  const [expanded, setExpanded] = useState(true);
  const [targets, setTargets] = useState<WatchTarget[]>([]);
  const [digest, setDigest] = useState<WatchDigestResult | null>(null);
  const [kind, setKind] = useState<WatchTargetKind>("channel");
  const [targetValue, setTargetValue] = useState("");
  const [label, setLabel] = useState("");
  const [adding, setAdding] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadWatchData = useCallback(async (creds: ProjectAuthOptions) => {
    setStatus("loading");
    setErrorMsg(null);
    try {
      const [targetList, digestRes] = await Promise.all([
        listWatchTargets(creds),
        getWatchDigest(creds),
      ]);
      setTargets(targetList);
      setDigest(digestRes);
      setStatus("authenticated");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setTargets([]);
        setDigest(null);
        setStatus("signed_out");
        return;
      }
      if (err instanceof ApiError && err.status === 404) {
        setTargets([]);
        setDigest(null);
        setStatus("authenticated");
        return;
      }
      setErrorMsg(
        err instanceof ApiError
          ? err.detail
          : "Could not load watch targets and digest."
      );
      setStatus("authenticated");
    }
  }, []);

  const syncAuth = useCallback(async () => {
    const creds = await resolveProjectAuth();
    setAuth(creds);
    setAuthChecked(true);
    if (!creds) {
      setTargets([]);
      setDigest(null);
      setStatus("signed_out");
      return;
    }
    await loadWatchData(creds);
  }, [loadWatchData]);

  useEffect(() => {
    void syncAuth();
    const onAuthChanged = () => {
      void syncAuth();
    };
    window.addEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    };
  }, [syncAuth]);

  const handleAddTarget = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!auth || disabled || adding || !targetValue.trim()) return;

    setAdding(true);
    setErrorMsg(null);
    try {
      await createWatchTarget(
        {
          kind,
          target_value: targetValue.trim(),
          label: label.trim() || undefined,
          cadence: "weekly",
        },
        auth
      );
      setTargetValue("");
      setLabel("");
      const [targetList, digestRes] = await Promise.all([
        listWatchTargets(auth),
        getWatchDigest(auth),
      ]);
      setTargets(targetList);
      setDigest(digestRes);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setTargets([]);
        setDigest(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError ? err.detail : "Could not add watch target."
        );
      }
    } finally {
      setAdding(false);
    }
  };

  const handleDeleteTarget = async (targetId: string) => {
    if (!auth || deletingId || disabled) return;
    setDeletingId(targetId);
    setErrorMsg(null);
    try {
      await deleteWatchTarget(targetId, auth);
      const [targetList, digestRes] = await Promise.all([
        listWatchTargets(auth),
        getWatchDigest(auth),
      ]);
      setTargets(targetList);
      setDigest(digestRes);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setTargets([]);
        setDigest(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Could not delete watch target."
        );
      }
    } finally {
      setDeletingId(null);
    }
  };

  const handleRefreshDigest = async () => {
    if (!auth || refreshing || disabled) return;
    setRefreshing(true);
    setErrorMsg(null);
    try {
      const digestRes = await getWatchDigest(auth);
      setDigest(digestRes);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setTargets([]);
        setDigest(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError ? err.detail : "Could not refresh digest."
        );
      }
    } finally {
      setRefreshing(false);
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
          <Radar className="w-3 h-3" />
          <span>Competitor &amp; Topic Watch</span>
        </span>
        {expanded ? (
          <ChevronUp className="w-3.5 h-3.5" />
        ) : (
          <ChevronDown className="w-3.5 h-3.5" />
        )}
      </button>

      {expanded && status === "signed_out" && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          Sign in to track competitor channels and topics in a weekly digest.
        </div>
      )}

      {expanded && status === "loading" && (
        <div className="flex items-center gap-2 rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          <Loader2 className="w-3 h-3 animate-spin" />
          <span>Loading weekly watch digest...</span>
        </div>
      )}

      {expanded && errorMsg && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-200">
          {errorMsg}
        </div>
      )}

      {expanded && status === "authenticated" && (
        <div className="space-y-2.5">
          <form
            onSubmit={(e) => void handleAddTarget(e)}
            className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-3 space-y-2"
          >
            <div className="flex items-center gap-1.5">
              <select
                value={kind}
                onChange={(e) => setKind(e.target.value as WatchTargetKind)}
                aria-label="Watch target kind"
                className="rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1.5 text-[11px] font-mono text-gray-800 dark:text-white/85"
              >
                <option value="channel">channel</option>
                <option value="topic">topic</option>
              </select>
              <input
                type="text"
                value={targetValue}
                onChange={(e) => setTargetValue(e.target.value)}
                placeholder={
                  kind === "channel"
                    ? "@handle or YouTube channel URL"
                    : "Topic query (e.g. camera hooks)"
                }
                className="flex-1 min-w-0 rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1.5 text-[11px] text-gray-900 dark:text-white placeholder:text-gray-400 focus:outline-none focus:ring-1 focus:ring-[#7C3AED]"
              />
            </div>

            <div className="flex items-center gap-1.5">
              <input
                type="text"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="Optional display label"
                className="flex-1 min-w-0 rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1 text-[11px] text-gray-900 dark:text-white placeholder:text-gray-400 focus:outline-none focus:ring-1 focus:ring-[#7C3AED]"
              />
              <button
                type="submit"
                disabled={adding || disabled || !targetValue.trim()}
                className="inline-flex items-center gap-1 rounded-md bg-[#7C3AED] hover:bg-[#6D28D9] px-2.5 py-1 text-[11px] font-medium text-white cursor-pointer disabled:opacity-50"
              >
                {adding ? (
                  <Loader2 className="w-3 h-3 animate-spin" />
                ) : (
                  <Plus className="w-3 h-3" />
                )}
                <span>Watch</span>
              </button>
            </div>
          </form>

          {targets.length > 0 && (
            <div className="space-y-1">
              {targets.map((target) => (
                <div
                  key={target.id}
                  className="flex items-center justify-between gap-2 rounded-lg border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-2.5 py-1.5"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="rounded px-1 py-0.5 text-[9px] font-mono uppercase bg-purple-500/15 text-purple-700 dark:text-purple-300">
                        {target.kind}
                      </span>
                      <span className="text-[11px] font-medium text-gray-900 dark:text-white/90 truncate">
                        {target.label}
                      </span>
                    </div>
                    <div className="text-[10px] font-mono text-gray-400 dark:text-white/45 truncate">
                      {target.target_value} · {target.cadence}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleDeleteTarget(target.id)}
                    disabled={deletingId === target.id}
                    title="Remove watch target"
                    aria-label={`Delete ${target.label}`}
                    className="p-1 rounded text-gray-400 hover:text-rose-500 dark:text-white/35 dark:hover:text-rose-400 transition-colors cursor-pointer disabled:opacity-40"
                  >
                    {deletingId === target.id ? (
                      <Loader2 className="w-3 h-3 animate-spin" />
                    ) : (
                      <Trash2 className="w-3 h-3" />
                    )}
                  </button>
                </div>
              ))}
            </div>
          )}

          {digest && (
            <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/80 dark:bg-white/[0.03] p-3 space-y-2.5 text-[11px]">
              <div className="flex items-center justify-between gap-2 text-[10px] font-mono text-gray-500 dark:text-white/50">
                <span>
                  Weekly digest · {digest.total_snapshots} items ·{" "}
                  {digest.retention_days}d cap
                </span>
                <button
                  type="button"
                  onClick={() => void handleRefreshDigest()}
                  disabled={refreshing || disabled}
                  title={`Refresh digest (last generated ${formatDate(
                    digest.generated_at
                  )})`}
                  className="inline-flex items-center gap-1 text-purple-700 dark:text-purple-300 hover:underline cursor-pointer disabled:opacity-50"
                >
                  <RefreshCw
                    className={`w-2.5 h-2.5 ${refreshing ? "animate-spin" : ""}`}
                  />
                  <span>Refresh</span>
                </button>
              </div>

              {digest.groups.map((group) => (
                <div
                  key={group.target.id}
                  className="rounded-lg border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-2 space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium text-gray-900 dark:text-white/90 truncate">
                      {group.target.label}
                    </span>
                    <span className="rounded px-1.5 py-0.5 text-[10px] font-mono bg-gray-500/15 text-gray-700 dark:text-white/70 shrink-0">
                      {group.snapshot_count}
                    </span>
                  </div>
                  <p className="text-[10px] text-gray-600 dark:text-white/65 leading-snug">
                    {group.summary}
                  </p>
                  {group.items.length > 0 && (
                    <div className="space-y-1 border-t border-gray-200/80 dark:border-white/8 pt-1">
                      {group.items.map((item) => (
                        <div
                          key={item.id}
                          className="flex items-center justify-between gap-2 text-[10px]"
                        >
                          <a
                            href={`https://www.youtube.com/watch?v=${encodeURIComponent(
                              item.video_id
                            )}`}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 text-purple-700 dark:text-purple-300 hover:underline min-w-0"
                          >
                            <span className="truncate">{item.title}</span>
                            <ExternalLink className="w-2.5 h-2.5 shrink-0" />
                          </a>
                          {item.metric_note && (
                            <span className="font-mono text-gray-400 dark:text-white/45 shrink-0">
                              {item.metric_note}
                            </span>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))}

              {digest.missing_data.length > 0 && (
                <div className="space-y-1 border-t border-gray-200 dark:border-white/8 pt-2">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/45">
                    Missing Data
                  </div>
                  <ul className="space-y-0.5 text-[10px] text-gray-500 dark:text-white/50">
                    {digest.missing_data.map((gap, idx) => (
                      <li key={idx}>• {gap}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="flex items-start gap-1.5 rounded-lg border border-gray-200 dark:border-white/8 bg-gray-50 dark:bg-white/[0.02] p-2 text-[10px] text-gray-600 dark:text-white/60 leading-snug">
                <Info className="w-3 h-3 mt-0.5 shrink-0 text-gray-400" />
                <span>{digest.epistemic_note}</span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
