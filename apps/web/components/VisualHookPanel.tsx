"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  Film,
  Info,
  Loader2,
  Play,
  Scissors,
  Trash2,
  TrendingDown,
  Upload,
} from "lucide-react";
import {
  AUTH_CHANGED_EVENT,
  ApiError,
  type ProjectAuthOptions,
  analyzeVisualHooks,
  deleteVisualHookAnalysis,
  getVisualHookAnalysis,
  resolveProjectAuth,
} from "@/lib/api";
import type {
  VideoMetadata,
  VisualHookAnalysis,
  VisualHookFrameInput,
  VisualHookSource,
} from "@/lib/types";

interface VisualHookPanelProps {
  videoA: VideoMetadata | null;
  videoB: VideoMetadata | null;
  ingesting?: boolean;
  onSeek?: (videoLabel: "A" | "B", seconds: number) => void;
}

const SAMPLE_FRAMES_JSON = JSON.stringify(
  [
    {
      t_sec: 0.0,
      scene_cut_score: 0.68,
      ocr_summary: "Why did this lens test win?",
      framing_note: "Tight close-up",
    },
    {
      t_sec: 4.5,
      scene_cut_score: 0.42,
      ocr_summary: "Before vs After 3x",
      framing_note: "Split screen comparison",
    },
    {
      t_sec: 11.0,
      scene_cut_score: 0.15,
      framing_note: "Studio B-roll",
    },
  ],
  null,
  2
);

const SAMPLE_TIMESTAMPS = "0, 3.5, 8, 15";

export function VisualHookPanel({
  videoA,
  videoB,
  ingesting = false,
  onSeek,
}: VisualHookPanelProps) {
  const [selectedLabel, setSelectedLabel] = useState<"A" | "B">("A");
  const [auth, setAuth] = useState<ProjectAuthOptions | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [status, setStatus] = useState<
    "signed_out" | "loading" | "authenticated"
  >("signed_out");
  const [expanded, setExpanded] = useState(true);
  const [analysis, setAnalysis] = useState<VisualHookAnalysis | null>(null);
  const [source, setSource] = useState<VisualHookSource>("frames_json");
  const [windowSeconds, setWindowSeconds] = useState<number>(30);
  const [rawInput, setRawInput] = useState(SAMPLE_FRAMES_JSON);
  const [showForm, setShowForm] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const activeVideo =
    selectedLabel === "A" ? videoA ?? videoB : videoB ?? videoA;
  const activeLabel: "A" | "B" =
    selectedLabel === "B" && videoB ? "B" : videoA ? "A" : "B";

  const loadExisting = useCallback(
    async (creds: ProjectAuthOptions, videoId: string) => {
      setStatus("loading");
      setErrorMsg(null);
      try {
        const res = await getVisualHookAnalysis(videoId, creds);
        setAnalysis(res);
        setShowForm(false);
        setStatus("authenticated");
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setAnalysis(null);
          setStatus("signed_out");
          return;
        }
        if (err instanceof ApiError && err.status === 404) {
          setAnalysis(null);
          setStatus("authenticated");
          return;
        }
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Could not load visual hook analysis."
        );
        setStatus("authenticated");
      }
    },
    []
  );

  const syncAuth = useCallback(async () => {
    const creds = await resolveProjectAuth();
    setAuth(creds);
    setAuthChecked(true);
    if (!creds) {
      setAnalysis(null);
      setStatus("signed_out");
      return;
    }
    if (!activeVideo?.video_id) {
      setAnalysis(null);
      setStatus("authenticated");
      return;
    }
    await loadExisting(creds, activeVideo.video_id);
  }, [activeVideo?.video_id, loadExisting]);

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

  const handleSourceChange = (nextSource: VisualHookSource) => {
    setSource(nextSource);
    setErrorMsg(null);
    if (nextSource === "frames_json" && rawInput.trim() === SAMPLE_TIMESTAMPS) {
      setRawInput(SAMPLE_FRAMES_JSON);
    } else if (
      nextSource !== "frames_json" &&
      rawInput.trim() === SAMPLE_FRAMES_JSON
    ) {
      setRawInput(SAMPLE_TIMESTAMPS);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!auth || !activeVideo || submitting || ingesting) return;

    const trimmed = rawInput.trim();
    if (!trimmed) {
      setErrorMsg("Enter frame JSON descriptors or comma-separated timestamps.");
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);

    try {
      let result: VisualHookAnalysis;
      if (source === "frames_json") {
        let parsed: unknown;
        try {
          parsed = JSON.parse(trimmed);
        } catch {
          setErrorMsg("Invalid JSON array of frame descriptors.");
          setSubmitting(false);
          return;
        }
        if (!Array.isArray(parsed)) {
          setErrorMsg("Frames JSON must be an array of {t_sec, ...} objects.");
          setSubmitting(false);
          return;
        }
        result = await analyzeVisualHooks(
          {
            video_id: activeVideo.video_id,
            source,
            window_seconds: windowSeconds,
            frames: parsed as VisualHookFrameInput[],
          },
          auth
        );
      } else {
        const timestamps = trimmed
          .split(/[\s,]+/)
          .map((tok) => Number(tok.trim()))
          .filter((n) => !Number.isNaN(n));
        if (timestamps.length === 0) {
          setErrorMsg("Provide comma-separated timestamps in seconds (e.g. 0, 3.5, 8).");
          setSubmitting(false);
          return;
        }
        result = await analyzeVisualHooks(
          {
            video_id: activeVideo.video_id,
            source,
            window_seconds: windowSeconds,
            timestamps_sec: timestamps,
          },
          auth
        );
      }

      setAnalysis(result);
      setShowForm(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAnalysis(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Visual hook analysis failed."
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async () => {
    if (!auth || !activeVideo || !analysis || deleting) return;
    setDeleting(true);
    setErrorMsg(null);
    try {
      await deleteVisualHookAnalysis(activeVideo.video_id, auth);
      setAnalysis(null);
      setShowForm(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAnalysis(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Could not delete visual hook analysis."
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
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          className="inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-widest text-gray-500 dark:text-[#6B7280] font-mono cursor-pointer hover:text-gray-800 dark:hover:text-white/80 transition-colors"
        >
          <Film className="w-3 h-3" />
          <span>Visual Hook Analysis</span>
          {expanded ? (
            <ChevronUp className="w-3.5 h-3.5" />
          ) : (
            <ChevronDown className="w-3.5 h-3.5" />
          )}
        </button>

        {expanded && (videoA || videoB) && status === "authenticated" && (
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

            {analysis && (
              <>
                <button
                  type="button"
                  onClick={() => setShowForm((v) => !v)}
                  title="Update frame descriptors"
                  className="p-1 rounded text-gray-400 hover:text-gray-700 dark:text-white/45 dark:hover:text-white/85 transition-colors cursor-pointer"
                >
                  <Upload className="w-3 h-3" />
                </button>
                <button
                  type="button"
                  onClick={() => void handleDelete()}
                  disabled={deleting}
                  title="Delete stored visual hook analysis"
                  aria-label="Delete visual hook analysis"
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

      {expanded && status === "signed_out" && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          Sign in to analyze opening-window scene cuts and visual hook overlays.
        </div>
      )}

      {expanded && status === "loading" && (
        <div className="flex items-center gap-2 rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          <Loader2 className="w-3 h-3 animate-spin" />
          <span>Loading visual hook analysis...</span>
        </div>
      )}

      {expanded && errorMsg && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-200">
          {errorMsg}
        </div>
      )}

      {expanded &&
        status === "authenticated" &&
        !activeVideo && (
          <div className="rounded-xl border border-dashed border-gray-200 dark:border-white/10 px-3 py-2 text-[11px] text-gray-500 dark:text-white/45">
            Ingest two videos to analyze visual hook cuts &amp; overlays.
          </div>
        )}

      {expanded &&
        status === "authenticated" &&
        activeVideo &&
        (!analysis || showForm) && (
          <form
            onSubmit={(e) => void handleSubmit(e)}
            className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-3 space-y-2"
          >
            <div className="text-[11px] font-medium text-gray-700 dark:text-white/80 truncate">
              Video {activeLabel}: {activeVideo.title}
            </div>

            <div className="flex items-center gap-1.5">
              <select
                value={source}
                onChange={(e) =>
                  handleSourceChange(e.target.value as VisualHookSource)
                }
                aria-label="Visual hook source format"
                className="flex-1 rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1 text-[10px] font-mono text-gray-800 dark:text-white/85"
              >
                <option value="frames_json">frames_json</option>
                <option value="manifest">manifest</option>
                <option value="youtube_thumbs">youtube_thumbs</option>
              </select>

              <select
                value={windowSeconds}
                onChange={(e) => setWindowSeconds(Number(e.target.value))}
                aria-label="Opening window duration"
                className="rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1 text-[10px] font-mono text-gray-800 dark:text-white/85"
              >
                <option value={15}>15s window</option>
                <option value={30}>30s window</option>
                <option value={60}>60s window</option>
                <option value={120}>120s window</option>
              </select>
            </div>

            <textarea
              value={rawInput}
              onChange={(e) => setRawInput(e.target.value)}
              rows={4}
              placeholder={
                source === "frames_json"
                  ? '[{"t_sec": 0, "scene_cut_score": 0.7, "ocr_summary": "..."}]'
                  : "Comma-separated timestamps_sec: 0, 3.5, 8, 15"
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
                  <Scissors className="w-3 h-3" />
                )}
                <span>
                  {submitting ? "Analyzing..." : "Analyze visual hook"}
                </span>
              </button>

              {analysis && (
                <button
                  type="button"
                  onClick={() => setShowForm(false)}
                  className="rounded-lg border border-gray-300 dark:border-white/10 px-2.5 py-1.5 text-[11px] text-gray-600 dark:text-white/60 hover:text-gray-900 dark:hover:text-white cursor-pointer"
                >
                  Cancel
                </button>
              )}
            </div>
          </form>
        )}

      {expanded && status === "authenticated" && analysis && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.03] p-3 space-y-2.5 text-[11px]">
          <div className="flex items-center justify-between text-[10px] font-mono text-gray-500 dark:text-white/50">
            <span>
              Video {activeLabel} · {analysis.window_seconds}s window
            </span>
            <span>{analysis.retention_days}d cap</span>
          </div>

          <div className="grid grid-cols-3 gap-1.5 rounded-lg border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.02] p-2 text-center">
            <div>
              <div className="text-[9px] font-mono uppercase text-gray-400">
                Pacing
              </div>
              <div className="text-[11px] font-semibold text-purple-700 dark:text-purple-300 truncate">
                {analysis.summary.dominant_pacing_tag}
              </div>
            </div>
            <div>
              <div className="text-[9px] font-mono uppercase text-gray-400">
                Scene Cuts
              </div>
              <div className="text-xs font-semibold tabular-nums text-gray-900 dark:text-white">
                {analysis.summary.scene_cut_count} (
                {analysis.summary.cut_density_per_10s.toFixed(1)}/10s)
              </div>
            </div>
            <div>
              <div className="text-[9px] font-mono uppercase text-gray-400">
                First Payoff
              </div>
              <div className="text-xs font-semibold tabular-nums text-gray-900 dark:text-white">
                {analysis.summary.earliest_payoff_sec != null
                  ? `${analysis.summary.earliest_payoff_sec.toFixed(1)}s`
                  : "—"}
              </div>
            </div>
          </div>

          {analysis.frames.length > 0 && (
            <div className="space-y-1">
              <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/50">
                Sampled Frames ({analysis.frames.length})
              </div>
              <div className="space-y-1">
                {analysis.frames.map((frame, idx) => (
                  <div
                    key={`${frame.t_sec}-${idx}`}
                    className="rounded-lg border border-gray-200 dark:border-white/8 bg-white/80 dark:bg-white/[0.02] px-2 py-1.5 space-y-0.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() =>
                            onSeek?.(activeLabel, Math.floor(frame.t_sec))
                          }
                          disabled={!onSeek}
                          title={`Jump to ${frame.t_sec}s`}
                          className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[10px] font-mono font-semibold bg-purple-500/15 text-purple-700 dark:text-purple-300 hover:bg-purple-500/25 cursor-pointer disabled:cursor-default"
                        >
                          <Play className="w-2.5 h-2.5" />
                          <span>{frame.citation_tag}</span>
                        </button>
                        <span className="text-[10px] font-mono text-gray-500 dark:text-white/55">
                          {frame.hook_pattern_tag}
                        </span>
                      </div>
                      {frame.is_scene_cut && (
                        <span className="rounded px-1 py-0.5 text-[9px] font-mono bg-amber-500/15 text-amber-700 dark:text-amber-300">
                          cut {frame.scene_cut_score.toFixed(2)}
                        </span>
                      )}
                    </div>
                    {(frame.ocr_summary || frame.framing_note) && (
                      <div className="text-[10px] text-gray-700 dark:text-white/75 leading-snug">
                        {frame.ocr_summary && (
                          <span className="font-medium">
                            “{frame.ocr_summary}”
                          </span>
                        )}
                        {frame.ocr_summary && frame.framing_note && " · "}
                        {frame.framing_note && (
                          <span className="text-gray-500 dark:text-white/55">
                            {frame.framing_note}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {analysis.summary.aligned_drop_offs.length > 0 && (
            <div className="space-y-1">
              <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/50">
                Aligned Early Drop-Offs
              </div>
              {analysis.summary.aligned_drop_offs.map((drop, idx) => (
                <div
                  key={`${drop.start_sec}-${drop.end_sec}-${idx}`}
                  className="rounded-lg border border-rose-500/20 bg-rose-500/5 p-2 space-y-1"
                >
                  <div className="flex items-center justify-between gap-2 text-[10px] font-mono">
                    <span className="inline-flex items-center gap-1 text-rose-700 dark:text-rose-300">
                      <TrendingDown className="w-3 h-3" />
                      {drop.start_sec}s → {drop.end_sec}s (-
                      {drop.drop_pct.toFixed(1)}%)
                    </span>
                    {drop.citation_tag && (
                      <button
                        type="button"
                        onClick={() =>
                          onSeek?.(
                            activeLabel,
                            Math.round((drop.start_sec + drop.end_sec) / 2)
                          )
                        }
                        disabled={!onSeek}
                        className="rounded px-1.5 py-0.5 bg-purple-500/15 text-purple-700 dark:text-purple-300 hover:bg-purple-500/25 cursor-pointer"
                      >
                        {drop.citation_tag}
                      </button>
                    )}
                  </div>
                  {drop.transcript_excerpt && (
                    <p className="text-[10px] text-gray-600 dark:text-white/65 line-clamp-2">
                      {drop.transcript_excerpt}
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}

          {analysis.missing_data.length > 0 && (
            <div className="space-y-1 border-t border-gray-200 dark:border-white/8 pt-2">
              <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/45">
                Missing Data
              </div>
              <ul className="space-y-0.5 text-[10px] text-gray-500 dark:text-white/50">
                {analysis.missing_data.map((gap, idx) => (
                  <li key={idx}>• {gap}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="flex items-start gap-1.5 rounded-lg border border-gray-200 dark:border-white/8 bg-gray-50 dark:bg-white/[0.02] p-2 text-[10px] text-gray-600 dark:text-white/60 leading-snug">
            <Info className="w-3 h-3 mt-0.5 shrink-0 text-gray-400" />
            <span>{analysis.epistemic_note}</span>
          </div>
        </div>
      )}
    </div>
  );
}
