"use client";

import React from "react";
import { formatDuration } from "@/lib/format";
import type { Citation } from "@/lib/types";

interface ChunkTimelineProps {
  label: "A" | "B";
  durationSeconds?: number | null;
  citations?: Citation[];
  activeSeconds?: number | null;
  onSeek?: (seconds: number) => void;
}

function clamp(val: number, min: number, max: number): number {
  return Math.min(Math.max(val, min), max);
}

/**
 * Compact horizontal timeline showing intro windows (0-5s, 0-15s),
 * retrieved transcript chunk citations, and the active seek marker.
 */
export function ChunkTimeline({
  label,
  durationSeconds,
  citations = [],
  activeSeconds,
  onSeek,
}: ChunkTimelineProps) {
  if (!durationSeconds || durationSeconds <= 0) {
    return null;
  }

  const isA = label === "A";
  const intro15Pct = clamp((15 / durationSeconds) * 100, 0, 100);
  const intro5Pct = clamp((5 / durationSeconds) * 100, 0, 100);
  const tickPct =
    activeSeconds != null
      ? clamp((activeSeconds / durationSeconds) * 100, 0, 100)
      : null;

  const handleTrackClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!onSeek) return;
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = clamp((e.clientX - rect.left) / rect.width, 0, 1);
    onSeek(Math.floor(ratio * durationSeconds));
  };

  return (
    <div className="border-t border-gray-100 dark:border-white/5 pt-3 space-y-1.5 select-none">
      <div className="flex items-center justify-between text-[10px] font-mono text-gray-500 dark:text-[#6B7280]">
        <span className="uppercase tracking-wider">
          Timeline{" "}
          <span className="normal-case opacity-75">
            {citations.length > 0
              ? `(${citations.length} cited ${citations.length === 1 ? "span" : "spans"})`
              : "(0–15s intro)"}
          </span>
        </span>
        <span className="tabular-nums">
          {activeSeconds != null
            ? `${formatDuration(activeSeconds)} / ${formatDuration(durationSeconds)}`
            : formatDuration(durationSeconds)}
        </span>
      </div>

      <div
        onClick={handleTrackClick}
        role="group"
        aria-label={`Video ${label} chunk timeline`}
        className="relative h-3 w-full rounded-full bg-gray-100 dark:bg-white/[0.06] border border-gray-200/80 dark:border-white/10 overflow-hidden cursor-pointer"
      >
        {/* 0-15s extended intro window */}
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onSeek?.(0);
          }}
          title="Intro window (0:00–0:15)"
          style={{ width: `${intro15Pct}%` }}
          className="absolute inset-y-0 left-0 bg-gray-300/45 dark:bg-white/[0.09] hover:bg-gray-300/70 dark:hover:bg-white/[0.15] transition-colors cursor-pointer"
        />

        {/* 0-5s hook intro window */}
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onSeek?.(0);
          }}
          title="Hook window (0:00–0:05)"
          style={{ width: `${intro5Pct}%` }}
          className="absolute inset-y-0 left-0 bg-gray-400/40 dark:bg-white/[0.14] hover:bg-gray-400/65 dark:hover:bg-white/[0.22] transition-colors cursor-pointer"
        />

        {/* Retrieved citation spans */}
        {citations.map((cit, idx) => {
          const leftPct = clamp((cit.start_time / durationSeconds) * 100, 0, 100);
          const rawWidthPct = clamp(
            ((cit.end_time - cit.start_time) / durationSeconds) * 100,
            0,
            100 - leftPct
          );
          const widthPct = Math.max(rawWidthPct, 2.5);
          const preview =
            cit.text_preview.length > 72
              ? `${cit.text_preview.slice(0, 72)}…`
              : cit.text_preview;
          const tooltip = `[${cit.video_label}:${formatDuration(cit.start_time)}–${formatDuration(cit.end_time)}] ${cit.chunk_type} · ${preview}`;

          return (
            <button
              key={`${cit.video_id}-${cit.start_time}-${idx}`}
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onSeek?.(cit.start_time);
              }}
              title={tooltip}
              style={{
                left: `${leftPct}%`,
                width: `${Math.min(widthPct, 100 - leftPct)}%`,
              }}
              className={`absolute inset-y-0 z-10 transition-opacity cursor-pointer ${
                isA
                  ? "bg-[#7C3AED]/75 hover:bg-[#7C3AED]"
                  : "bg-[#06b6d4]/75 hover:bg-[#06b6d4]"
              }`}
            />
          );
        })}

        {/* Active seek marker tick */}
        {tickPct != null && (
          <div
            style={{ left: `calc(${tickPct}% - 1px)` }}
            title={`Active timestamp: ${formatDuration(activeSeconds)}`}
            className="absolute inset-y-0 w-0.5 bg-amber-500 dark:bg-amber-300 shadow-[0_0_6px_rgba(251,191,36,0.9)] z-20 pointer-events-none"
          />
        )}
      </div>
    </div>
  );
}
