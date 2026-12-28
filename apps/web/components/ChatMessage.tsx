"use client";

import { useState } from "react";
import { parseCitations } from "@/lib/citations";
import type {
  ChatMessage as ChatMessageType,
  QueryClass,
  RetrievalMode,
} from "@/lib/types";
import { CitationToken } from "./CitationToken";
import { cn } from "@/lib/utils";

interface Props {
  message: ChatMessageType;
  onSeek: (label: "A" | "B", seconds: number) => void;
}

const CLASS_LABEL: Record<QueryClass, string> = {
  engagement_stats: "Engagement stats",
  hook: "Hook analysis",
  comparison: "Comparison",
  single_video: "Single video",
};

const MODE_LABEL: Record<RetrievalMode, string> = {
  structured_stats: "Structured SQL",
  metadata_filter: "Intro Filter",
  hybrid_rrf_parallel: "Hybrid RRF (A+B)",
  hybrid_rrf_scoped: "Hybrid RRF",
};

function formatTs(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(s / 60);
  const secs = s % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function ChatMessage({ message, onSeek }: Props) {
  const [traceOpen, setTraceOpen] = useState(false);
  const isUser = message.role === "user";
  const tokens = isUser ? null : parseCitations(message.content);
  const grounding = message.grounding;
  const citations = message.citations ?? [];
  const hasTrace = !isUser && !message.isStreaming && (citations.length > 0 || Boolean(grounding));

  return (
    <div
      className={cn(
        "flex mb-4 w-full",
        isUser ? "justify-end" : "justify-start"
      )}
    >
      <div
        className={cn(
          "max-w-[85%] rounded-lg px-4 py-3 text-sm leading-relaxed transition-all",
          isUser
            ? "bg-[var(--accent)] text-white shadow-md font-medium"
            : "bg-[var(--surface-raised)] border border-[var(--border)] text-[var(--text-primary)]"
        )}
      >
        {!isUser && message.query_class && (
          <div className="flex flex-wrap items-center gap-1.5 mb-2.5">
            <span className="inline-block font-mono text-[9px] uppercase tracking-widest text-[var(--accent)] font-bold bg-[var(--accent)]/10 px-2 py-0.5 rounded border border-[var(--accent)]/20">
              {CLASS_LABEL[message.query_class]}
            </span>
            {message.retrieval_mode && (
              <span className="inline-block font-mono text-[9px] uppercase tracking-wider text-gray-500 dark:text-white/50 bg-black/5 dark:bg-white/5 px-2 py-0.5 rounded border border-black/10 dark:border-white/10">
                {MODE_LABEL[message.retrieval_mode]}
              </span>
            )}
            {grounding && grounding.total_citations > 0 && (
              <span
                className={cn(
                  "inline-block font-mono text-[9px] uppercase tracking-wider px-2 py-0.5 rounded border",
                  grounding.unverified_citations === 0
                    ? "text-emerald-600 dark:text-emerald-400 bg-emerald-500/10 border-emerald-500/20"
                    : "text-amber-600 dark:text-amber-400 bg-amber-500/10 border-amber-500/20"
                )}
              >
                {grounding.verified_citations}/{grounding.total_citations} verified
              </span>
            )}
          </div>
        )}

        {isUser ? (
          <div className="whitespace-pre-wrap">{message.content}</div>
        ) : (
          <div className="whitespace-pre-wrap text-[var(--text-primary)]">
            {tokens?.map((t, i) =>
              t.kind === "text" ? (
                <span key={i} className="text-[var(--text-primary)]">{t.value}</span>
              ) : (
                <CitationToken
                  key={i}
                  label={t.label}
                  seconds={t.seconds}
                  raw={t.raw}
                  onSeek={onSeek}
                />
              ),
            )}
            {message.isStreaming && (
              <span className="inline-block w-1.5 h-4 ml-1 bg-[var(--accent)] animate-pulse align-middle" />
            )}
          </div>
        )}

        {hasTrace && (
          <div className="mt-3 pt-2 border-t border-[var(--border)]/60">
            <button
              type="button"
              onClick={() => setTraceOpen((prev) => !prev)}
              className="flex items-center gap-2 font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/50 hover:text-[var(--accent)] transition-colors cursor-pointer"
            >
              <span>{traceOpen ? "Hide" : "Inspect"} retrieval trace</span>
              <span className="opacity-70">
                ({citations.length} {citations.length === 1 ? "chunk" : "chunks"}
                {typeof (grounding?.retrieval_ms ?? message.retrieval_ms) === "number"
                  ? ` · ${Math.round(grounding?.retrieval_ms ?? message.retrieval_ms ?? 0)}ms retrieval`
                  : ""}
                {typeof grounding?.ttft_ms === "number"
                  ? ` · ${Math.round(grounding.ttft_ms)}ms TTFT`
                  : ""}
                )
              </span>
            </button>

            {traceOpen && (
              <div className="mt-2 space-y-1.5">
                {grounding && grounding.invalid_tags.length > 0 && (
                  <div className="text-[11px] font-mono text-amber-600 dark:text-amber-400 bg-amber-500/10 border border-amber-500/20 rounded px-2 py-1">
                    Unverified timestamps flagged: {grounding.invalid_tags.join(", ")}
                  </div>
                )}
                {citations.map((cit, idx) => (
                  <div
                    key={`${cit.video_id}-${cit.start_time}-${idx}`}
                    className="rounded border border-[var(--border)]/70 bg-black/[0.02] dark:bg-white/[0.02] px-2.5 py-1.5 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2 mb-0.5 font-mono text-[10px]">
                      <button
                        type="button"
                        onClick={() => onSeek(cit.video_label, cit.start_time)}
                        className="text-[var(--accent)] hover:underline cursor-pointer font-semibold"
                      >
                        [{cit.video_label}:{formatTs(cit.start_time)}–{formatTs(cit.end_time)}]
                      </button>
                      <span className="uppercase opacity-60">{cit.chunk_type}</span>
                    </div>
                    <p className="text-[11px] text-gray-600 dark:text-white/70 line-clamp-2">
                      {cit.text_preview}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
