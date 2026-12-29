"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { ChevronDown, ChevronRight, Send } from "lucide-react";
import type { ChatMessage, QueryClass, RetrievalMode } from "@/lib/types";

export interface PanelMessage extends ChatMessage {
  timestamp: string;
}

interface ChatPanelProps {
  messages: Array<PanelMessage>;
  loading?: boolean;
  streamEnabled?: boolean;
  onStreamToggle?: (v: boolean) => void;
  onSend?: (message: string) => void;
  onCitationClick?: (video: "A" | "B", seconds: number) => void;
  onClear?: () => void;
  disabled?: boolean;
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

const CITATION_RE = /\[([AB]):(\d+):(\d{1,2})\]/g;

function injectCitationLinks(markdown: string): string {
  return markdown.replace(CITATION_RE, (_raw, label: string, mm: string, ss: string) => {
    const totalSeconds = parseInt(mm, 10) * 60 + parseInt(ss, 10);
    const display = `${label}:${mm}:${ss.padStart(2, "0")}`;
    return `[${display}](#cite-${label}-${totalSeconds})`;
  });
}

function formatTs(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(s / 60);
  const secs = s % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function ChatPanel({
  messages,
  loading = false,
  streamEnabled = true,
  onStreamToggle,
  onSend,
  onCitationClick,
  onClear,
  disabled = false,
}: ChatPanelProps) {
  const [input, setInput] = useState("");
  const [openTraces, setOpenTraces] = useState<Record<number, boolean>>({});
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTo({
        top: scrollRef.current.scrollHeight,
        behavior: "smooth",
      });
    }
  }, [messages, loading]);

  useEffect(() => {
    document.title = loading
      ? "● CreatorJoy — Thinking…"
      : "CreatorJoy — AI Video Analyzer";
    return () => {
      document.title = "CreatorJoy — AI Video Analyzer";
    };
  }, [loading]);

  const handleSend = () => {
    if (!input.trim() || loading || disabled) return;
    onSend?.(input.trim());
    setInput("");
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const markdownComponents = useMemo<Components>(
    () => ({
      a: ({ href, children }) => {
        if (href && href.startsWith("#cite-")) {
          const match = /^#cite-([AB])-(\d+)$/.exec(href);
          if (match) {
            const video = match[1] as "A" | "B";
            const seconds = parseInt(match[2], 10);
            const pillClass =
              video === "A"
                ? "bg-purple-50 dark:bg-purple-950/50 text-purple-700 dark:text-purple-300 border-purple-200 dark:border-purple-700/40 hover:bg-purple-100 dark:hover:bg-purple-900/50"
                : "bg-cyan-50 dark:bg-cyan-950/50 text-cyan-700 dark:text-cyan-300 border-cyan-200 dark:border-cyan-700/40 hover:bg-cyan-100 dark:hover:bg-cyan-900/50";
            return (
              <button
                type="button"
                onClick={() => onCitationClick?.(video, seconds)}
                title={`Jump to Video ${video} at ${formatTs(seconds)}`}
                className={`inline-flex items-center px-1.5 py-0.5 mx-0.5 rounded-full text-[11px] font-mono border cursor-pointer transition-colors align-baseline ${pillClass}`}
              >
                {children}
              </button>
            );
          }
        }
        return (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-purple-600 dark:text-purple-400 underline underline-offset-2 hover:opacity-80"
          >
            {children}
          </a>
        );
      },
      p: ({ children }) => <p className="mb-2.5 last:mb-0 leading-relaxed">{children}</p>,
      ul: ({ children }) => <ul className="list-disc pl-5 mb-2.5 space-y-1 last:mb-0">{children}</ul>,
      ol: ({ children }) => <ol className="list-decimal pl-5 mb-2.5 space-y-1 last:mb-0">{children}</ol>,
      li: ({ children }) => <li className="leading-relaxed">{children}</li>,
      strong: ({ children }) => (
        <strong className="font-semibold text-gray-950 dark:text-white">{children}</strong>
      ),
      em: ({ children }) => <em className="italic text-gray-800 dark:text-white/90">{children}</em>,
      h1: ({ children }) => <h3 className="text-sm font-semibold text-gray-950 dark:text-white mt-3 mb-1.5 first:mt-0">{children}</h3>,
      h2: ({ children }) => <h3 className="text-sm font-semibold text-gray-950 dark:text-white mt-3 mb-1.5 first:mt-0">{children}</h3>,
      h3: ({ children }) => <h4 className="text-xs font-semibold uppercase tracking-wider text-gray-800 dark:text-white/85 mt-3 mb-1 first:mt-0">{children}</h4>,
      blockquote: ({ children }) => (
        <blockquote className="border-l-2 border-purple-500/60 pl-3 my-2 text-gray-600 dark:text-white/75 italic">
          {children}
        </blockquote>
      ),
      code: ({ children }) => (
        <code className="px-1 py-0.5 rounded bg-black/5 dark:bg-white/10 font-mono text-xs">
          {children}
        </code>
      ),
      hr: () => <hr className="my-3 border-gray-200 dark:border-white/10" />,
      table: ({ children }) => (
        <div className="my-3 overflow-x-auto rounded-lg border border-gray-200 dark:border-white/10">
          <table className="w-full text-xs border-collapse text-left">{children}</table>
        </div>
      ),
      thead: ({ children }) => (
        <thead className="bg-gray-50 dark:bg-white/[0.04] text-[11px] font-mono uppercase tracking-wider text-gray-600 dark:text-white/60">
          {children}
        </thead>
      ),
      th: ({ children }) => (
        <th className="px-3 py-2 font-semibold border-b border-gray-200 dark:border-white/10">
          {children}
        </th>
      ),
      td: ({ children }) => (
        <td className="px-3 py-2 border-b border-gray-100 dark:border-white/5 align-top">
          {children}
        </td>
      ),
    }),
    [onCitationClick]
  );

  const suggestedPrompts = [
    "Compare hooks in first 5 seconds",
    "What's the engagement rate of each?",
    "Suggest improvements for Video B",
  ];

  const lastMsg = messages[messages.length - 1];
  const showTypingDots =
    loading && (!lastMsg || lastMsg.role !== "assistant" || lastMsg.content.length === 0);

  return (
    <div className="flex flex-col h-full bg-white dark:bg-[#13131F]/40 backdrop-blur-md border border-gray-200 dark:border-white/5 rounded-2xl overflow-hidden shadow-sm dark:shadow-none transition-colors duration-200">
      {/* Header bar */}
      <div className="px-4 py-4 border-b border-gray-200 dark:border-white/5 flex items-center justify-between select-none">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium text-gray-900 dark:text-white/90">
            AI Analysis Chat
          </span>
          <span className="w-2 h-2 bg-green-500 rounded-full animate-pulse" />
        </div>
        <button
          onClick={() => {
            setOpenTraces({});
            onClear?.();
          }}
          disabled={messages.length === 0}
          className="text-xs text-gray-400 hover:text-gray-900 dark:text-white/40 dark:hover:text-white disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer transition-colors duration-150 rounded px-1.5 py-0.5 focus-visible:ring-2 focus-visible:ring-purple-500/50 focus-visible:outline-none"
        >
          Clear Chat
        </button>
      </div>

      {/* Messages area */}
      <div
        ref={scrollRef}
        className="flex-1 overflow-y-auto px-4 py-4 flex flex-col gap-4 scrollbar-thin scrollbar-thumb-gray-200 dark:scrollbar-thumb-white/10 scrollbar-track-transparent"
      >
        {messages.length === 0 && !loading && (
          <div className="flex-1 flex flex-col items-center justify-center text-center p-8 select-none gap-3">
            <span className="text-5xl bg-gradient-to-r from-purple-400 via-pink-400 to-indigo-400 bg-clip-text text-transparent animate-pulse select-none font-bold">
              ✦
            </span>
            <div>
              <p className="text-sm text-gray-900 dark:text-white font-medium mb-1">
                Start your analysis
              </p>
              <p className="text-xs text-gray-500 dark:text-white/50 max-w-[250px] leading-relaxed">
                Ask questions about views, retention hooks, or comparison metrics.
              </p>
            </div>
          </div>
        )}

        {messages.map((msg, index) => {
          const isUser = msg.role === "user";
          if (!isUser && !msg.content && msg.isStreaming) {
            return null;
          }

          const grounding = msg.grounding;
          const citations = msg.citations ?? [];
          const hasTrace =
            !isUser && !msg.isStreaming && (citations.length > 0 || Boolean(grounding));
          const traceOpen = Boolean(openTraces[index]);

          return (
            <div
              key={index}
              className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}
            >
              <div
                className={
                  isUser
                    ? "ml-auto max-w-[80%] bg-[#7C3AED] text-white rounded-2xl rounded-tr-sm px-4 py-2.5 text-sm shadow-lg shadow-purple-900/10"
                    : "mr-auto max-w-[92%] bg-gray-100 dark:bg-[#13131F] border border-gray-200 dark:border-white/8 rounded-2xl rounded-tl-sm px-4 py-3 text-sm text-gray-900 dark:text-white/90 leading-relaxed"
                }
              >
                {!isUser &&
                  (msg.query_class ||
                    msg.retrieval_mode ||
                    (grounding &&
                      (grounding.total_citations > 0 ||
                        (grounding.claim_total ?? 0) > 0 ||
                        (grounding.uncited_claims ?? 0) > 0 ||
                        (grounding.out_of_window_citations?.length ?? 0) > 0))) && (
                  <div className="flex flex-wrap items-center gap-1.5 mb-2.5 select-none">
                    {msg.query_class && (
                      <span className="inline-block font-mono text-[10px] uppercase tracking-wider text-purple-600 dark:text-purple-300 font-semibold bg-purple-500/10 px-2 py-0.5 rounded border border-purple-500/20">
                        {CLASS_LABEL[msg.query_class]}
                      </span>
                    )}
                    {msg.retrieval_mode && (
                      <span className="inline-block font-mono text-[10px] uppercase tracking-wider text-gray-600 dark:text-white/60 bg-black/5 dark:bg-white/5 px-2 py-0.5 rounded border border-black/10 dark:border-white/10">
                        {MODE_LABEL[msg.retrieval_mode]}
                      </span>
                    )}
                    {grounding && grounding.total_citations > 0 && (
                      <span
                        className={
                          grounding.unverified_citations === 0
                            ? "inline-block font-mono text-[10px] uppercase tracking-wider px-2 py-0.5 rounded border text-emerald-600 dark:text-emerald-400 bg-emerald-500/10 border-emerald-500/25"
                            : "inline-block font-mono text-[10px] uppercase tracking-wider px-2 py-0.5 rounded border text-amber-600 dark:text-amber-400 bg-amber-500/10 border-amber-500/25"
                        }
                      >
                        {grounding.verified_citations}/{grounding.total_citations} verified
                      </span>
                    )}
                    {grounding && (grounding.claim_total ?? 0) > 0 && (
                      <span
                        className={
                          (grounding.claim_unsupported ?? 0) === 0
                            ? "inline-block font-mono text-[10px] uppercase tracking-wider px-2 py-0.5 rounded border text-emerald-600 dark:text-emerald-400 bg-emerald-500/10 border-emerald-500/25"
                            : "inline-block font-mono text-[10px] uppercase tracking-wider px-2 py-0.5 rounded border text-rose-600 dark:text-rose-400 bg-rose-500/10 border-rose-500/25"
                        }
                      >
                        {grounding.claim_supported ?? 0}/{grounding.claim_total} claims supported
                      </span>
                    )}
                    {grounding && (grounding.uncited_claims ?? 0) > 0 && (
                      <span className="inline-block font-mono text-[10px] uppercase tracking-wider px-2 py-0.5 rounded border text-amber-600 dark:text-amber-400 bg-amber-500/10 border-amber-500/25">
                        {grounding.uncited_claims} uncited{" "}
                        {grounding.uncited_claims === 1 ? "claim" : "claims"}
                      </span>
                    )}
                    {grounding && (grounding.out_of_window_citations?.length ?? 0) > 0 && (
                      <span className="inline-block font-mono text-[10px] uppercase tracking-wider px-2 py-0.5 rounded border text-amber-600 dark:text-amber-400 bg-amber-500/10 border-amber-500/25">
                        {grounding.out_of_window_citations?.length} out-of-window
                      </span>
                    )}
                  </div>
                )}

                {isUser ? (
                  <span className="whitespace-pre-wrap">{msg.content}</span>
                ) : (
                  <div className="min-w-0 break-words">
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm]}
                      components={markdownComponents}
                    >
                      {injectCitationLinks(msg.content)}
                    </ReactMarkdown>
                    {msg.isStreaming && (
                      <span className="inline-block w-1.5 h-4 ml-1 bg-[#7C3AED] animate-pulse align-middle" />
                    )}
                  </div>
                )}

                {hasTrace && (
                  <div className="mt-3 pt-2.5 border-t border-gray-200/80 dark:border-white/8">
                    <button
                      type="button"
                      onClick={() =>
                        setOpenTraces((prev) => ({ ...prev, [index]: !prev[index] }))
                      }
                      className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-gray-500 dark:text-white/50 hover:text-purple-600 dark:hover:text-purple-300 transition-colors cursor-pointer"
                    >
                      {traceOpen ? (
                        <ChevronDown className="w-3.5 h-3.5 shrink-0" />
                      ) : (
                        <ChevronRight className="w-3.5 h-3.5 shrink-0" />
                      )}
                      <span>{traceOpen ? "Hide" : "Inspect"} retrieval trace</span>
                      <span className="opacity-75 normal-case">
                        ({citations.length} {citations.length === 1 ? "chunk" : "chunks"}
                        {typeof (grounding?.retrieval_ms ?? msg.retrieval_ms) === "number"
                          ? ` · ${Math.round(grounding?.retrieval_ms ?? msg.retrieval_ms ?? 0)}ms retrieval`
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
                        {grounding && grounding.window_seconds && (
                          <div
                            className={
                              (grounding.out_of_window_citations?.length ?? 0) > 0
                                ? "text-[11px] font-mono text-amber-600 dark:text-amber-400 bg-amber-500/10 border border-amber-500/20 rounded px-2 py-1"
                                : "text-[11px] font-mono text-emerald-600 dark:text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded px-2 py-1"
                            }
                          >
                            {(grounding.out_of_window_citations?.length ?? 0) > 0
                              ? `Out-of-window citations (requested ${formatTs(grounding.window_seconds[0])}–${formatTs(grounding.window_seconds[1])}): ${grounding.out_of_window_citations?.join(", ")}`
                              : `All citations stayed within requested window (${formatTs(grounding.window_seconds[0])}–${formatTs(grounding.window_seconds[1])}).`}
                          </div>
                        )}
                        {grounding && (grounding.uncited_claims ?? 0) > 0 && (
                          <div className="text-[11px] font-mono text-amber-600 dark:text-amber-400 bg-amber-500/10 border border-amber-500/20 rounded px-2 py-1">
                            {grounding.uncited_claims} substantive{" "}
                            {grounding.uncited_claims === 1 ? "claim" : "claims"} lacked an inline
                            [A/B:M:SS] citation.
                          </div>
                        )}
                        {grounding && (grounding.unsupported_claims?.length ?? 0) > 0 && (
                          <div className="rounded border border-rose-500/25 bg-rose-500/10 px-2.5 py-2 space-y-1.5">
                            <div className="font-mono text-[10px] uppercase tracking-wider font-semibold text-rose-600 dark:text-rose-400">
                              Unsupported / partial claims
                            </div>
                            {grounding.unsupported_claims?.map((item, idx) => (
                              <div
                                key={`${item.tag}-${idx}`}
                                className="text-[11px] text-gray-800 dark:text-white/85 space-y-0.5"
                              >
                                <div className="flex items-center gap-1.5 font-mono text-[10px]">
                                  <span className="font-semibold text-rose-600 dark:text-rose-300">
                                    {item.tag}
                                  </span>
                                  {item.verdict && (
                                    <span className="uppercase opacity-75">
                                      ({item.verdict})
                                    </span>
                                  )}
                                </div>
                                <p className="leading-snug">{item.claim}</p>
                                {item.reason && (
                                  <p className="text-[10px] text-gray-500 dark:text-white/55">
                                    {item.reason}
                                  </p>
                                )}
                              </div>
                            ))}
                          </div>
                        )}
                        {citations.length === 0 ? (
                          <div className="text-[11px] font-mono text-gray-500 dark:text-white/50 px-2 py-1">
                            Answered directly from structured video metadata (0 transcript chunks needed).
                          </div>
                        ) : (
                          citations.map((cit, idx) => (
                            <div
                              key={`${cit.video_id}-${cit.start_time}-${idx}`}
                              className="rounded border border-gray-200 dark:border-white/10 bg-white/60 dark:bg-white/[0.02] px-2.5 py-1.5 text-xs"
                            >
                              <div className="flex items-center justify-between gap-2 mb-0.5 font-mono text-[10px]">
                                <button
                                  type="button"
                                  onClick={() => onCitationClick?.(cit.video_label, cit.start_time)}
                                  className={
                                    cit.video_label === "A"
                                      ? "text-purple-600 dark:text-purple-300 hover:underline cursor-pointer font-semibold"
                                      : "text-cyan-600 dark:text-cyan-300 hover:underline cursor-pointer font-semibold"
                                  }
                                >
                                  [{cit.video_label}:{formatTs(cit.start_time)}–{formatTs(cit.end_time)}]
                                </button>
                                <span className="uppercase opacity-60">{cit.chunk_type}</span>
                              </div>
                              <p className="text-[11px] text-gray-600 dark:text-white/70 line-clamp-2">
                                {cit.text_preview}
                              </p>
                            </div>
                          ))
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>
              <span className="text-[10px] font-mono text-gray-400 dark:text-[#6B7280] mt-1 select-none px-1">
                {msg.timestamp}
              </span>
            </div>
          );
        })}

        {/* Typing indicator (only before first token arrives) */}
        {showTypingDots && (
          <div className="flex flex-col items-start">
            <div className="flex gap-1 items-center mr-auto max-w-[90%] bg-gray-100 dark:bg-[#181826] border border-gray-200 dark:border-white/5 rounded-2xl rounded-tl-sm px-4 py-3">
              <span
                className="w-1.5 h-1.5 rounded-full bg-gray-400 dark:bg-[#666677] animate-bounce"
                style={{ animationDelay: "0ms" }}
              />
              <span
                className="w-1.5 h-1.5 rounded-full bg-gray-400 dark:bg-[#666677] animate-bounce"
                style={{ animationDelay: "150ms" }}
              />
              <span
                className="w-1.5 h-1.5 rounded-full bg-gray-400 dark:bg-[#666677] animate-bounce"
                style={{ animationDelay: "300ms" }}
              />
            </div>
            <span className="text-[10px] font-mono text-gray-400 dark:text-[#6B7280] mt-1 select-none px-1">
              analyzing…
            </span>
          </div>
        )}
      </div>

      {/* Suggested prompts row */}
      <div className="px-4 py-2 border-t border-gray-200 dark:border-white/5 flex gap-2 overflow-x-auto scrollbar-none select-none bg-gray-50/50 dark:bg-white/[0.01]">
        {suggestedPrompts.map((prompt, index) => (
          <button
            key={index}
            onClick={() => !disabled && !loading && onSend?.(prompt)}
            disabled={disabled || loading}
            className="flex-shrink-0 border border-gray-300 dark:border-white/10 bg-transparent hover:bg-gray-100 dark:hover:bg-white/5 rounded-full px-3.5 py-1.5 text-xs text-gray-700 dark:text-white/60 hover:text-gray-900 dark:hover:text-white transition-all duration-200 whitespace-nowrap cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed focus-visible:ring-2 focus-visible:ring-purple-500/50 focus-visible:outline-none"
          >
            {prompt}
          </button>
        ))}
      </div>

      {/* Input row */}
      <div className="px-4 py-3 border-t border-gray-200 dark:border-white/5 flex flex-col gap-3">
        <div className="flex items-center gap-3">
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={disabled}
            placeholder={
              disabled
                ? "Analyzing…"
                : "Ask a question about your videos…"
            }
            rows={1}
            className="flex-1 bg-white dark:bg-white/5 border border-gray-200 dark:border-none rounded-2xl px-4 py-3 text-sm text-gray-900 dark:text-white placeholder:text-gray-400 dark:placeholder:text-white/30 transition-all duration-200 resize-none overflow-hidden focus-visible:ring-2 focus-visible:ring-purple-500/50 focus-visible:outline-none"
          />
          <button
            onClick={handleSend}
            disabled={disabled || !input.trim() || loading}
            className="w-10 h-10 flex-shrink-0 rounded-full bg-[#7C3AED] hover:bg-[#6D28D9] text-white flex items-center justify-center transition-all duration-200 active:scale-95 disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer focus-visible:ring-2 focus-visible:ring-purple-500/50 focus-visible:outline-none shadow-md shadow-purple-900/30"
          >
            <Send className="w-4 h-4" />
          </button>
        </div>

        <div className="flex justify-between items-center px-1 select-none">
          <button
            type="button"
            onClick={() => onStreamToggle?.(!streamEnabled)}
            disabled={disabled}
            className="flex items-center gap-2 text-[10px] uppercase font-mono text-gray-500 dark:text-white/40 hover:text-gray-800 dark:hover:text-white/60 transition-colors duration-150 cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed select-none rounded p-0.5 focus-visible:ring-2 focus-visible:ring-purple-500/50 focus-visible:outline-none"
          >
            <span>Stream Responses</span>
            <div
              className={`w-8 h-4 rounded-full flex items-center p-0.5 transition-colors duration-200 ${
                streamEnabled ? "bg-[#7C3AED]" : "bg-gray-200 dark:bg-white/10"
              }`}
            >
              <div
                className={`w-3 h-3 rounded-full bg-white transition-transform duration-200 ${
                  streamEnabled ? "translate-x-4" : "translate-x-0"
                }`}
              />
            </div>
          </button>

          <span className="text-[10px] font-mono text-gray-400 dark:text-white/40">
            Enter to send
          </span>
        </div>
      </div>
    </div>
  );
}
