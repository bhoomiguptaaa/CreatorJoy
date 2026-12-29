"use client";

import React, { useEffect, useRef } from "react";
import {
  BadgeCheck,
  Eye,
  ThumbsUp,
  MessageSquare,
  Users,
  Youtube,
  Instagram,
  Play,
  ExternalLink,
  X,
} from "lucide-react";
import { formatNumber, formatDate, formatRate } from "@/lib/format";
import { ChunkTimeline } from "@/components/ChunkTimeline";
import type { Citation } from "@/lib/types";

export interface SeekRequest {
  seconds: number;
  nonce: number;
}

interface VideoInputCardProps {
  label: "A" | "B";
  value: string;
  onChange: (url: string) => void;
  onSubmit: () => void;
  loading?: boolean;
  videoId?: string;
  activeSeek?: SeekRequest | null;
  isPlayingInline?: boolean;
  initialStartSeconds?: number;
  onToggleInlinePlayer?: () => void;
  citations?: Citation[];
  onSeek?: (seconds: number) => void;
  video?: {
    videoId?: string;
    title: string;
    channel: string;
    verified: boolean;
    date: string;
    duration: string;
    durationSeconds?: number | null;
    thumbnail: string;
    views: number;
    likes: number;
    comments: number;
    subscribers: number;
    engagementRate: number;
    cacheHit?: boolean | null;
    ingestMs?: number | null;
    chunkCount?: number | null;
    transcriptSource?: "native_captions" | "whisper_fallback" | null;
  };
}

export function VideoInputCard({
  label,
  value,
  onChange,
  onSubmit,
  loading = false,
  videoId,
  activeSeek = null,
  isPlayingInline = false,
  initialStartSeconds = 0,
  onToggleInlinePlayer,
  citations = [],
  onSeek,
  video,
}: VideoInputCardProps) {
  const isA = label === "A";
  const resolvedVideoId = videoId ?? video?.videoId;
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const lastHandledNonceRef = useRef<number | null>(null);

  useEffect(() => {
    if (!isPlayingInline) {
      lastHandledNonceRef.current = null;
      return;
    }
    if (!activeSeek || lastHandledNonceRef.current === activeSeek.nonce) return;

    const win = iframeRef.current?.contentWindow;
    if (!win) return;

    lastHandledNonceRef.current = activeSeek.nonce;
    win.postMessage(
      JSON.stringify({
        event: "command",
        func: "seekTo",
        args: [activeSeek.seconds, true],
      }),
      "*"
    );
    win.postMessage(
      JSON.stringify({
        event: "command",
        func: "playVideo",
        args: [],
      }),
      "*"
    );
  }, [activeSeek, isPlayingInline]);

  // Loading state
  if (loading) {
    return (
      <div className="bg-white/4 dark:bg-white/4 border border-white/8 dark:border-white/8 rounded-2xl p-4 shadow-sm dark:shadow-none transition-all duration-200">
        {/* Label above input */}
        <div className="flex items-center gap-1.5 mb-2 font-mono text-xs text-gray-500 dark:text-[#6B7280] uppercase tracking-widest select-none">
          <span
            className={`w-2 h-2 rounded-full ${
              isA ? "bg-[#7C3AED]" : "bg-[#06b6d4]"
            }`}
          />
          Video {label}
        </div>

        {/* Skeleton Shimmer */}
        <div className="space-y-4">
          <div className="aspect-video w-full rounded-lg shimmer bg-gray-100 dark:bg-[#181826]" />
          <div className="space-y-2">
            <div className="h-4 w-4/5 rounded shimmer bg-gray-100 dark:bg-[#181826]" />
            <div className="h-3 w-1/3 rounded shimmer bg-gray-100 dark:bg-[#181826]" />
          </div>
          <div className="flex gap-2 flex-wrap pt-2">
            {[...Array(4)].map((_, i) => (
              <div key={i} className="h-7 w-20 rounded-full shimmer bg-gray-100 dark:bg-[#181826]" />
            ))}
          </div>
        </div>
      </div>
    );
  }

  // Loaded state
  if (video) {
    const fallbackSeconds = Math.max(0, Math.floor(activeSeek?.seconds ?? 0));
    const youtubeWatchUrl = resolvedVideoId
      ? `https://www.youtube.com/watch?v=${resolvedVideoId}${fallbackSeconds > 0 ? `&t=${fallbackSeconds}s` : ""}`
      : null;

    return (
      <div className="bg-white/4 dark:bg-white/4 border border-white/8 dark:border-white/8 rounded-2xl overflow-hidden shadow-sm dark:shadow-none transition-all duration-200">
        {/* Media Top: Inline YouTube Player or Static Thumbnail */}
        <div className="relative aspect-video w-full overflow-hidden bg-[#000]">
          {isPlayingInline && resolvedVideoId ? (
            <iframe
              ref={iframeRef}
              src={`https://www.youtube.com/embed/${resolvedVideoId}?enablejsapi=1&playsinline=1&rel=0&autoplay=1&start=${Math.max(0, Math.floor(initialStartSeconds))}`}
              title={`YouTube player for ${video.title}`}
              allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
              allowFullScreen
              className="w-full h-full border-0"
            />
          ) : (
            <>
              <img
                src={video.thumbnail}
                alt={video.title}
                className="w-full h-full object-cover"
              />
              {resolvedVideoId && onToggleInlinePlayer && (
                <button
                  type="button"
                  onClick={onToggleInlinePlayer}
                  className="absolute bottom-2 left-2 inline-flex items-center gap-1.5 bg-black/80 hover:bg-[#7C3AED] text-white text-[11px] font-medium px-2.5 py-1 rounded-full transition-colors cursor-pointer backdrop-blur-sm"
                >
                  <Play className="w-3 h-3 fill-current" />
                  <span>Play inline</span>
                </button>
              )}
              <span className="absolute bottom-2 right-2 bg-black/85 text-white text-[10px] font-mono px-1.5 py-0.5 rounded select-none">
                {video.duration}
              </span>
            </>
          )}
        </div>

        {/* Inline player action strip (provides YouTube fallback if embedding is disabled) */}
        {isPlayingInline && resolvedVideoId && (
          <div className="flex items-center justify-between px-3 py-1.5 bg-gray-100/90 dark:bg-white/[0.04] border-b border-gray-200/70 dark:border-white/5 text-[11px]">
            {youtubeWatchUrl && (
              <a
                href={youtubeWatchUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-mono text-gray-600 dark:text-white/60 hover:text-purple-600 dark:hover:text-purple-300 transition-colors"
              >
                <ExternalLink className="w-3 h-3" />
                <span>Open on YouTube</span>
              </a>
            )}
            {onToggleInlinePlayer && (
              <button
                type="button"
                onClick={onToggleInlinePlayer}
                className="inline-flex items-center gap-1 font-mono text-gray-500 dark:text-white/50 hover:text-gray-900 dark:hover:text-white cursor-pointer transition-colors"
              >
                <X className="w-3 h-3" />
                <span>Close player</span>
              </button>
            )}
          </div>
        )}

        {/* Info & Stats Section */}
        <div className="p-4 space-y-3">
          {/* Label under thumbnail */}
          <div className="flex items-center gap-1.5 font-mono text-[10px] text-gray-500 dark:text-[#6B7280] uppercase tracking-widest select-none">
            <span
              className={`w-2 h-2 rounded-full ${
                isA ? "bg-[#7C3AED]" : "bg-[#06b6d4]"
              }`}
            />
            Video {label}
          </div>

          {/* Title and Channel */}
          <div className="space-y-1">
            <h3 className="text-sm font-medium text-gray-900 dark:text-[#F9FAFB] line-clamp-1 leading-snug">
              {video.title}
            </h3>
            <div className="flex items-center gap-1 text-xs text-gray-600 dark:text-white/60">
              <span>{video.channel}</span>
              {video.verified && (
                <BadgeCheck className="w-3.5 h-3.5 text-[#7C3AED] fill-[#7C3AED]/10" />
              )}
            </div>
            <div className="text-[10px] font-mono text-gray-400 dark:text-white/30 mt-0.5">
              Uploaded {formatDate(video.date)}
            </div>
          </div>

          {/* Stats row - Icons + numbers in a tight horizontal pill row */}
          <div className="pt-1 flex flex-wrap items-center gap-x-3.5 gap-y-1.5 text-xs font-mono text-gray-600 dark:text-white/60 select-none">
            <div className="flex items-center gap-1">
              <Eye className="w-3.5 h-3.5 text-gray-400 dark:text-[#6B7280]" />
              <span>{formatNumber(video.views)}</span>
            </div>
            <div className="flex items-center gap-1">
              <ThumbsUp className="w-3.5 h-3.5 text-gray-400 dark:text-[#6B7280]" />
              <span>{formatNumber(video.likes)}</span>
            </div>
            <div className="flex items-center gap-1">
              <MessageSquare className="w-3.5 h-3.5 text-gray-400 dark:text-[#6B7280]" />
              <span>{formatNumber(video.comments)}</span>
            </div>
            <div className="flex items-center gap-1">
              <Users className="w-3.5 h-3.5 text-gray-400 dark:text-[#6B7280]" />
              <span>{formatNumber(video.subscribers)}</span>
            </div>
          </div>

          {/* Engagement Rate */}
          <div className="flex items-center justify-between border-t border-gray-100 dark:border-white/5 pt-3 select-none">
            <span className="text-[10px] uppercase font-mono text-gray-500 dark:text-[#6B7280] font-semibold tracking-wider">
              Engagement Rate
            </span>
            <div className="border border-purple-200 dark:border-[#7C3AED] text-purple-600 dark:text-purple-300 font-mono text-[11px] font-semibold px-2.5 py-0.5 rounded-full bg-purple-50/50 dark:bg-[#7C3AED]/5">
              {formatRate(video.engagementRate)}
            </div>
          </div>

          {/* Cache-hit / Fresh ingestion telemetry badge */}
          {typeof video.cacheHit === "boolean" && (
            <div className="flex items-center justify-between gap-2 select-none">
              <span
                title={
                  video.chunkCount != null
                    ? `${video.chunkCount} chunks indexed`
                    : undefined
                }
                className={
                  video.cacheHit
                    ? "inline-flex items-center gap-1 font-mono text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/25"
                    : isA
                      ? "inline-flex items-center gap-1 font-mono text-[10px] px-2 py-0.5 rounded-full bg-purple-500/10 text-purple-700 dark:text-purple-300 border border-purple-500/20"
                      : "inline-flex items-center gap-1 font-mono text-[10px] px-2 py-0.5 rounded-full bg-cyan-500/10 text-cyan-700 dark:text-cyan-300 border border-cyan-500/20"
                }
              >
                {video.cacheHit ? (
                  <>
                    Cache hit
                    {video.ingestMs != null ? ` · ${video.ingestMs}ms` : ""}
                  </>
                ) : (
                  <>
                    Fresh
                    {video.transcriptSource ? ` · ${video.transcriptSource}` : ""}
                    {video.ingestMs != null
                      ? ` · ${(video.ingestMs / 1000).toFixed(1)}s`
                      : ""}
                  </>
                )}
              </span>
              {video.chunkCount != null && (
                <span className="font-mono text-[10px] text-gray-400 dark:text-[#6B7280]">
                  {video.chunkCount} chunks
                </span>
              )}
            </div>
          )}

          {/* Visual Chunk & Citation Timeline */}
          <ChunkTimeline
            label={label}
            durationSeconds={video.durationSeconds}
            citations={citations}
            activeSeconds={activeSeek?.seconds ?? null}
            onSeek={onSeek}
          />
        </div>
      </div>
    );
  }

  // Empty state
  return (
    <div className="bg-white/4 dark:bg-white/4 border border-white/8 dark:border-white/8 rounded-2xl p-4 shadow-sm dark:shadow-none transition-all duration-200">
      {/* Label above input */}
      <div className="flex items-center gap-1.5 mb-2 font-mono text-xs text-gray-500 dark:text-[#6B7280] uppercase tracking-widest select-none">
        <span
          className={`w-2 h-2 rounded-full ${
            isA ? "bg-[#7C3AED]" : "bg-[#06b6d4]"
          }`}
        />
        Video {label}
      </div>

      {/* Input Group */}
      <div className="flex gap-2">
        <input
          type="text"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && onSubmit()}
          placeholder="Paste YouTube or Instagram Reel URL…"
          className="flex-1 bg-white dark:bg-[#13131F] border border-gray-200 dark:border-transparent rounded-lg px-3 py-2 text-sm text-gray-900 dark:text-white placeholder:text-gray-400 dark:placeholder:text-white/30 transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-[#7C3AED]/50 focus-visible:outline-none focus:border-[#7C3AED]/50"
        />
        <button
          onClick={onSubmit}
          disabled={!value.trim()}
          className="bg-[#7C3AED] hover:bg-[#6D28D9] text-white rounded-lg px-3.5 py-2 text-xs font-medium transition-colors duration-150 disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap focus-visible:ring-2 focus-visible:ring-[#7C3AED]/50 focus-visible:outline-none"
        >
          Analyze
        </button>
      </div>

      {/* Supported Platforms */}
      <div className="flex items-center gap-2 mt-2.5 text-gray-400 dark:text-[#6B7280] text-xs">
        <span className="font-mono text-[10px] uppercase tracking-wider select-none">Supported:</span>
        <Youtube className="w-4 h-4 text-gray-400 dark:text-[#6B7280]" />
        <Instagram className="w-4 h-4 text-gray-400 dark:text-[#6B7280]" />
      </div>
    </div>
  );
}
