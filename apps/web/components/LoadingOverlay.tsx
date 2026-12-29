"use client";

import { CheckCircle2, Circle, Loader2, Zap } from "lucide-react";

export interface VideoIngestProgress {
  status: "pending" | "active" | "done";
  stage?: string;
  message: string;
  title?: string;
  cacheHit?: boolean;
  ingestMs?: number;
  chunkCount?: number;
}

export interface IngestProgressMap {
  A: VideoIngestProgress;
  B: VideoIngestProgress;
}

interface Props {
  visible: boolean;
  progress?: IngestProgressMap;
}

const DEFAULT_PROGRESS: IngestProgressMap = {
  A: { status: "active", message: "Preparing Video A…" },
  B: { status: "pending", message: "Waiting for Video A…" },
};

const STAGE_ORDER = [
  "cache_check",
  "metadata",
  "transcript",
  "chunking",
  "embedding",
  "saving",
];

function getStageProgressPct(item: VideoIngestProgress): number {
  if (item.status === "done" || item.stage === "cache_hit") return 100;
  if (item.status === "pending" || !item.stage) return 0;
  const idx = STAGE_ORDER.indexOf(item.stage);
  if (idx === -1) return 20;
  return Math.round(((idx + 1) / STAGE_ORDER.length) * 90);
}

export function LoadingOverlay({ visible, progress }: Props) {
  if (!visible) return null;

  const current = progress ?? DEFAULT_PROGRESS;

  const renderRow = (label: "A" | "B", item: VideoIngestProgress) => {
    const isA = label === "A";
    const pct = getStageProgressPct(item);

    return (
      <div
        key={label}
        className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/80 dark:bg-[#13131F]/90 p-3.5 space-y-2 shadow-sm dark:shadow-none"
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <span
              className={`w-2 h-2 rounded-full shrink-0 ${
                isA ? "bg-[#7C3AED]" : "bg-[#06b6d4]"
              }`}
            />
            <span className="font-mono text-[11px] uppercase tracking-wider font-semibold text-gray-800 dark:text-white/90 shrink-0">
              Video {label}
            </span>
            {item.title && (
              <span className="text-xs text-gray-500 dark:text-white/60 truncate">
                · {item.title}
              </span>
            )}
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            {item.cacheHit && (
              <span className="inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-wider px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/25">
                <Zap className="w-2.5 h-2.5" />
                Cache hit
                {typeof item.ingestMs === "number" ? ` · ${item.ingestMs}ms` : ""}
              </span>
            )}
            {!item.cacheHit && item.status === "done" && typeof item.ingestMs === "number" && (
              <span className="font-mono text-[10px] px-2 py-0.5 rounded-full bg-black/5 dark:bg-white/5 text-gray-600 dark:text-white/60 border border-black/10 dark:border-white/10">
                {(item.ingestMs / 1000).toFixed(1)}s
              </span>
            )}
            {item.status === "done" ? (
              <CheckCircle2 className="w-4 h-4 text-emerald-500" />
            ) : item.status === "active" ? (
              <Loader2 className="w-4 h-4 text-[#7C3AED] animate-spin" />
            ) : (
              <Circle className="w-4 h-4 text-gray-300 dark:text-white/20" />
            )}
          </div>
        </div>

        <div className="flex items-center justify-between gap-2 text-xs text-gray-600 dark:text-white/65">
          <span className="truncate">{item.message}</span>
          {typeof item.chunkCount === "number" && (
            <span className="font-mono text-[10px] text-gray-400 dark:text-white/40 shrink-0">
              {item.chunkCount} chunks
            </span>
          )}
        </div>

        <div className="h-1 w-full rounded-full bg-gray-100 dark:bg-white/[0.06] overflow-hidden">
          <div
            className={`h-full rounded-full transition-all duration-300 ${
              item.status === "done"
                ? "bg-emerald-500"
                : isA
                  ? "bg-[#7C3AED]"
                  : "bg-[#06b6d4]"
            }`}
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>
    );
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-white/95 dark:bg-[#0a0a0f]/95 backdrop-blur-xl transition-colors duration-200">
      <div className="flex flex-col items-center gap-6 px-6 max-w-md w-full">
        <div className="flex items-center gap-2.5 select-none">
          <Loader2 className="w-5 h-5 text-[#7C3AED] animate-spin" />
          <span className="text-xs font-semibold uppercase tracking-widest text-gray-900 dark:text-white font-mono">
            Ingesting Videos
          </span>
        </div>

        <div className="w-full space-y-3">
          {renderRow("A", current.A)}
          {renderRow("B", current.B)}
        </div>

        <div className="text-xs text-gray-600 dark:text-white/70 bg-white dark:bg-[#13131F]/90 border border-gray-200 dark:border-white/5 border-l-4 border-l-amber-500 rounded-xl px-4 py-3 w-full shadow-md dark:shadow-xl shadow-black/5 dark:shadow-black/40 flex items-start gap-3 transition-colors duration-200">
          <span className="text-sm select-none">💡</span>
          <div className="text-left">
            <span className="font-bold font-mono uppercase text-[9px] tracking-widest text-amber-500 block mb-0.5">
              Pro tip
            </span>
            <span className="leading-relaxed">
              Ask &ldquo;Compare hooks in first 5 seconds&rdquo; once ingestion finishes.
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
