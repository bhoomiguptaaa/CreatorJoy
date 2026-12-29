"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  Loader2,
  Play,
  Trash2,
  TrendingDown,
  Upload,
} from "lucide-react";
import {
  AUTH_CHANGED_EVENT,
  ApiError,
  type ProjectAuthOptions,
  deleteRetentionCurve,
  getRetentionCurve,
  importRetentionCurve,
  resolveProjectAuth,
} from "@/lib/api";
import type {
  RetentionCurve,
  RetentionPoint,
  RetentionSource,
  VideoMetadata,
} from "@/lib/types";

function formatTimestampSec(totalSeconds: number): string {
  const clean = Math.max(0, Math.floor(totalSeconds));
  const hours = Math.floor(clean / 3600);
  const mins = Math.floor((clean % 3600) / 60);
  const secs = clean % 60;
  if (hours > 0) {
    return `${hours}:${mins.toString().padStart(2, "0")}:${secs
      .toString()
      .padStart(2, "0")}`;
  }
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

interface RetentionPanelProps {
  videoA: VideoMetadata | null;
  videoB: VideoMetadata | null;
  ingesting?: boolean;
  onSeek?: (videoLabel: "A" | "B", seconds: number) => void;
}

const SAMPLE_CSV = `t_sec,retention_pct
0,100
5,94.5
15,72.0
30,69.5
45,54.0`;

export function RetentionPanel({
  videoA,
  videoB,
  ingesting = false,
  onSeek,
}: RetentionPanelProps) {
  const [selectedLabel, setSelectedLabel] = useState<"A" | "B">("A");
  const [auth, setAuth] = useState<ProjectAuthOptions | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [status, setStatus] = useState<
    "signed_out" | "loading" | "authenticated"
  >("signed_out");
  const [curve, setCurve] = useState<RetentionCurve | null>(null);
  const [source, setSource] = useState<RetentionSource>("csv");
  const [rawInput, setRawInput] = useState(SAMPLE_CSV);
  const [showImport, setShowImport] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const activeVideo =
    selectedLabel === "A" ? videoA ?? videoB : videoB ?? videoA;
  const activeLabel: "A" | "B" =
    selectedLabel === "B" && videoB ? "B" : videoA ? "A" : "B";

  const fetchCurve = useCallback(
    async (creds: ProjectAuthOptions, videoId: string) => {
      setStatus("loading");
      setErrorMsg(null);
      try {
        const res = await getRetentionCurve(videoId, creds);
        setCurve(res);
        setShowImport(false);
        setStatus("authenticated");
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setCurve(null);
          setStatus("signed_out");
          return;
        }
        if (err instanceof ApiError && err.status === 404) {
          setCurve(null);
          setStatus("authenticated");
          return;
        }
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Could not load retention curve."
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
      setCurve(null);
      setStatus("signed_out");
      return;
    }
    if (!activeVideo?.video_id) {
      setCurve(null);
      setStatus("authenticated");
      return;
    }
    await fetchCurve(creds, activeVideo.video_id);
  }, [activeVideo?.video_id, fetchCurve]);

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

    const trimmed = rawInput.trim();
    if (!trimmed) {
      setErrorMsg("Paste CSV or JSON retention data first.");
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);

    try {
      let result: RetentionCurve;
      if (source === "csv") {
        result = await importRetentionCurve(
          {
            video_id: activeVideo.video_id,
            source: "csv",
            duration_seconds: activeVideo.duration_seconds ?? undefined,
            csv_text: trimmed,
          },
          auth
        );
      } else {
        let parsed: unknown;
        try {
          parsed = JSON.parse(trimmed);
        } catch {
          setErrorMsg("Invalid JSON format. Provide an array of {t_sec, retention_pct}.");
          setSubmitting(false);
          return;
        }
        if (!Array.isArray(parsed)) {
          setErrorMsg("JSON payload must be an array of {t_sec, retention_pct}.");
          setSubmitting(false);
          return;
        }
        result = await importRetentionCurve(
          {
            video_id: activeVideo.video_id,
            source,
            duration_seconds: activeVideo.duration_seconds ?? undefined,
            points: parsed as RetentionPoint[],
          },
          auth
        );
      }

      setCurve(result);
      setShowImport(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setCurve(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Failed to import retention data."
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async () => {
    if (!auth || !activeVideo || !curve || deleting) return;
    setDeleting(true);
    setErrorMsg(null);
    try {
      await deleteRetentionCurve(activeVideo.video_id, auth);
      setCurve(null);
      setShowImport(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setCurve(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Could not delete retention curve."
        );
      }
    } finally {
      setDeleting(false);
    }
  };

  const chartData = useMemo(() => {
    if (!curve || curve.points.length === 0) return null;
    const width = 280;
    const height = 92;
    const padX = 8;
    const padY = 8;
    const innerW = width - padX * 2;
    const innerH = height - padY * 2;

    const maxT = Math.max(
      1,
      curve.duration_seconds ?? 0,
      ...curve.points.map((p) => p.t_sec)
    );
    const toX = (t: number) => padX + (t / maxT) * innerW;
    const toY = (pct: number) =>
      padY + (1 - Math.max(0, Math.min(100, pct)) / 100) * innerH;

    const coords = curve.points.map((p) => ({
      x: Number(toX(p.t_sec).toFixed(1)),
      y: Number(toY(p.retention_pct).toFixed(1)),
      t_sec: p.t_sec,
      retention_pct: p.retention_pct,
    }));

    const linePath = coords
      .map((pt, idx) => `${idx === 0 ? "M" : "L"} ${pt.x} ${pt.y}`)
      .join(" ");
    const first = coords[0];
    const last = coords[coords.length - 1];
    const areaPath = `${linePath} L ${last.x} ${height - padY} L ${first.x} ${
      height - padY
    } Z`;

    const dropMarkers = curve.drop_offs.map((d) => ({
      x1: Number(toX(d.start_sec).toFixed(1)),
      y1: Number(toY(d.from_pct).toFixed(1)),
      x2: Number(toX(d.end_sec).toFixed(1)),
      y2: Number(toY(d.to_pct).toFixed(1)),
      drop: d,
    }));

    return { width, height, padX, padY, linePath, areaPath, dropMarkers };
  }, [curve]);

  if (!authChecked) {
    return null;
  }

  const accentStroke = activeLabel === "A" ? "#7C3AED" : "#06b6d4";
  const accentFill =
    activeLabel === "A" ? "rgba(124,58,237,0.16)" : "rgba(6,182,212,0.16)";

  return (
    <div className="pt-2 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-widest text-gray-500 dark:text-[#6B7280] font-mono">
          <Activity className="w-3 h-3" />
          <span>Retention Analysis</span>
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

            {curve && (
              <>
                <button
                  type="button"
                  onClick={() => setShowImport((v) => !v)}
                  title="Import new retention data"
                  className="p-1 rounded text-gray-400 hover:text-gray-700 dark:text-white/45 dark:hover:text-white/85 transition-colors cursor-pointer"
                >
                  <Upload className="w-3 h-3" />
                </button>
                <button
                  type="button"
                  onClick={() => void handleDelete()}
                  disabled={deleting}
                  title="Delete stored retention curve"
                  aria-label="Delete retention curve"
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
          Sign in to import retention curves and align drop-offs to transcript
          moments.
        </div>
      )}

      {status === "loading" && (
        <div className="flex items-center gap-2 rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          <Loader2 className="w-3 h-3 animate-spin" />
          <span>Loading retention curve...</span>
        </div>
      )}

      {errorMsg && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-200">
          {errorMsg}
        </div>
      )}

      {status === "authenticated" && activeVideo && (!curve || showImport) && (
        <form
          onSubmit={(e) => void handleImport(e)}
          className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-3 space-y-2"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-gray-700 dark:text-white/80 truncate">
              Video {activeLabel}: {activeVideo.title}
            </span>
            <select
              value={source}
              onChange={(e) => setSource(e.target.value as RetentionSource)}
              aria-label="Retention data source"
              className="rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-1.5 py-0.5 text-[10px] font-mono text-gray-700 dark:text-white/80"
            >
              <option value="csv">csv</option>
              <option value="json">json</option>
              <option value="youtube_analytics">youtube_analytics</option>
            </select>
          </div>

          <textarea
            value={rawInput}
            onChange={(e) => setRawInput(e.target.value)}
            rows={4}
            placeholder={
              source === "csv"
                ? "t_sec,retention_pct\n0,100\n15,74.5"
                : '[{"t_sec": 0, "retention_pct": 100}, {"t_sec": 15, "retention_pct": 74.5}]'
            }
            className="w-full rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1.5 text-[11px] font-mono text-gray-900 dark:text-white/90 focus:outline-none focus:ring-1 focus:ring-[#7C3AED]"
          />

          <div className="flex items-center gap-2">
            <button
              type="submit"
              disabled={submitting || ingesting}
              className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg bg-[#7C3AED] hover:bg-[#6D28D9] px-3 py-1.5 text-[11px] font-medium text-white transition-colors cursor-pointer disabled:opacity-50"
            >
              {submitting ? (
                <Loader2 className="w-3 h-3 animate-spin" />
              ) : (
                <Upload className="w-3 h-3" />
              )}
              <span>{submitting ? "Analyzing..." : "Import & detect drops"}</span>
            </button>

            {curve && (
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

      {status === "authenticated" && curve && chartData && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.03] p-3 space-y-2.5">
          <div className="flex items-center justify-between text-[10px] font-mono text-gray-500 dark:text-white/50">
            <span>
              Video {activeLabel} · {curve.points.length} pts ({curve.source})
            </span>
            <span>{curve.drop_offs.length} drop-offs</span>
          </div>

          <svg
            viewBox={`0 0 ${chartData.width} ${chartData.height}`}
            className="w-full h-24 rounded-lg bg-gray-50 dark:bg-[#09090f] border border-gray-200/80 dark:border-white/5"
            role="img"
            aria-label={`Audience retention curve for Video ${activeLabel}`}
          >
            <line
              x1={chartData.padX}
              y1={chartData.height / 2}
              x2={chartData.width - chartData.padX}
              y2={chartData.height / 2}
              stroke="currentColor"
              strokeOpacity="0.12"
              strokeDasharray="3 3"
            />
            <path d={chartData.areaPath} fill={accentFill} />
            <path
              d={chartData.linePath}
              fill="none"
              stroke={accentStroke}
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            {chartData.dropMarkers.map((m, idx) => (
              <g key={`${m.drop.start_sec}-${m.drop.end_sec}-${idx}`}>
                <line
                  x1={m.x1}
                  y1={m.y1}
                  x2={m.x2}
                  y2={m.y2}
                  stroke="#f43f5e"
                  strokeWidth="2.5"
                />
                <circle
                  cx={m.x2}
                  cy={m.y2}
                  r="3.5"
                  fill="#f43f5e"
                  className={onSeek ? "cursor-pointer" : undefined}
                  onClick={() =>
                    onSeek?.(
                      activeLabel,
                      Math.round((m.drop.start_sec + m.drop.end_sec) / 2)
                    )
                  }
                >
                  <title>
                    {`${formatTimestampSec(
                      m.drop.start_sec
                    )}→${formatTimestampSec(m.drop.end_sec)}: -${
                      m.drop.drop_pct
                    }%`}
                  </title>
                </circle>
              </g>
            ))}
          </svg>

          {curve.drop_offs.length === 0 ? (
            <div className="text-[11px] text-gray-500 dark:text-white/50">
              No steep drop-offs detected above threshold.
            </div>
          ) : (
            <div className="space-y-1.5">
              {curve.drop_offs.map((drop, idx) => {
                const seekSec = Math.round((drop.start_sec + drop.end_sec) / 2);
                return (
                  <div
                    key={`${drop.start_sec}-${drop.end_sec}-${idx}`}
                    className="rounded-lg border border-gray-200 dark:border-white/8 bg-white/80 dark:bg-white/[0.02] p-2 space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="inline-flex items-center gap-1 text-[11px] font-mono text-gray-800 dark:text-white/85">
                        <TrendingDown className="w-3 h-3 text-rose-500" />
                        <span>
                          {formatTimestampSec(drop.start_sec)} →{" "}
                          {formatTimestampSec(drop.end_sec)}
                        </span>
                      </div>
                      <span className="rounded px-1.5 py-0.5 text-[10px] font-mono font-semibold bg-rose-500/15 text-rose-700 dark:text-rose-300">
                        -{drop.drop_pct.toFixed(1)}% ({drop.from_pct}% →{" "}
                        {drop.to_pct}%)
                      </span>
                    </div>

                    {drop.transcript_excerpt ? (
                      <div className="text-[11px] text-gray-600 dark:text-white/65 leading-snug space-y-1">
                        <div className="flex items-center gap-1.5">
                          {drop.citation_tag && (
                            <button
                              type="button"
                              onClick={() => onSeek?.(activeLabel, seekSec)}
                              disabled={!onSeek}
                              title="Jump to aligned transcript moment"
                              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-mono font-semibold bg-purple-500/15 text-purple-700 dark:text-purple-300 hover:bg-purple-500/25 transition-colors cursor-pointer disabled:cursor-default"
                            >
                              <Play className="w-2.5 h-2.5" />
                              <span>{drop.citation_tag}</span>
                            </button>
                          )}
                          {drop.chunk_type && (
                            <span className="text-[10px] font-mono text-gray-400 dark:text-white/40">
                              {drop.chunk_type}
                            </span>
                          )}
                        </div>
                        <p className="line-clamp-2">{drop.transcript_excerpt}</p>
                      </div>
                    ) : (
                      <div className="text-[10px] text-gray-400 dark:text-white/40 italic">
                        No transcript excerpt matched at this timestamp yet.
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
