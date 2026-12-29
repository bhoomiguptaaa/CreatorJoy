"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { History } from "lucide-react";
import { Navbar } from "@/components/Navbar";
import { VideoInputCard, type SeekRequest } from "@/components/VideoInputCard";
import { AnalyzeButton } from "@/components/AnalyzeButton";
import { MetricsTable } from "@/components/MetricsTable";
import { ChatPanel, type PanelMessage } from "@/components/ChatPanel";
import { LoadingOverlay } from "@/components/LoadingOverlay";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBanner } from "@/components/ErrorBanner";
import {
  ApiError,
  buildChatUrl,
  fetchThreadHistory,
  ingestVideos,
} from "@/lib/api";
import { downloadMarkdownReport } from "@/lib/exportReport";
import {
  formatDuration,
  getThreadIdForPair,
  resetThreadIdForPair,
} from "@/lib/format";
import { openChatStream } from "@/lib/sse";
import type { VideoMetadata } from "@/lib/types";

type VideoData = VideoMetadata;

interface RecentPair {
  urlA: string;
  urlB: string;
  titleA: string;
  titleB: string;
  videoAId: string;
  videoBId: string;
  savedAt: string;
}

const RECENT_PAIRS_KEY = "creatorjoy_recent_pairs";
const MAX_RECENT_PAIRS = 5;

export default function Home() {
  const [urlA, setUrlA] = useState("");
  const [urlB, setUrlB] = useState("");
  const [videoA, setVideoA] = useState<VideoData | null>(null);
  const [videoB, setVideoB] = useState<VideoData | null>(null);
  const [messages, setMessages] = useState<PanelMessage[]>([]);
  const [ingesting, setIngesting] = useState(false);
  const [chatLoading, setChatLoading] = useState(false);
  const [streamEnabled, setStreamEnabled] = useState(true);
  const [ingestError, setIngestError] = useState<string | null>(null);
  const [threadId, setThreadId] = useState(() => crypto.randomUUID());
  const [recentPairs, setRecentPairs] = useState<RecentPair[]>([]);
  const [inlinePlayer, setInlinePlayer] = useState<{ A: boolean; B: boolean }>({
    A: false,
    B: false,
  });
  const [inlineStart, setInlineStart] = useState<{ A: number; B: number }>({
    A: 0,
    B: 0,
  });
  const [seekState, setSeekState] = useState<{
    A: SeekRequest | null;
    B: SeekRequest | null;
  }>({
    A: null,
    B: null,
  });

  const closeStreamRef = useRef<(() => void) | null>(null);
  const seekNonceRef = useRef(0);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(RECENT_PAIRS_KEY);
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        setRecentPairs(parsed.slice(0, MAX_RECENT_PAIRS));
      }
    } catch {
      // Ignore malformed localStorage entries
    }
  }, []);

  const saveRecentPair = (pair: RecentPair) => {
    setRecentPairs((prev) => {
      const filtered = prev.filter(
        (p) => !(p.videoAId === pair.videoAId && p.videoBId === pair.videoBId)
      );
      const next = [pair, ...filtered].slice(0, MAX_RECENT_PAIRS);
      try {
        window.localStorage.setItem(RECENT_PAIRS_KEY, JSON.stringify(next));
      } catch {
        // Ignore storage quota errors
      }
      return next;
    });
  };

  const resetPlayerState = () => {
    setInlinePlayer({ A: false, B: false });
    setInlineStart({ A: 0, B: 0 });
    setSeekState({ A: null, B: null });
  };

  const handleIngest = async (overrideUrlA?: string, overrideUrlB?: string) => {
    const targetA = (overrideUrlA ?? urlA).trim();
    const targetB = (overrideUrlB ?? urlB).trim();
    if (!targetA || !targetB) return;

    if (overrideUrlA !== undefined) setUrlA(targetA);
    if (overrideUrlB !== undefined) setUrlB(targetB);

    closeStreamRef.current?.();
    resetPlayerState();
    setIngesting(true);
    setIngestError(null);
    setVideoA(null);
    setVideoB(null);
    setMessages([]);
    setChatLoading(false);

    try {
      const res = await ingestVideos(targetA, targetB);
      setVideoA(res.video_a);
      setVideoB(res.video_b);

      const pairThreadId = getThreadIdForPair(
        res.video_a.video_id,
        res.video_b.video_id
      );
      setThreadId(pairThreadId);

      saveRecentPair({
        urlA: targetA,
        urlB: targetB,
        titleA: res.video_a.title,
        titleB: res.video_b.title,
        videoAId: res.video_a.video_id,
        videoBId: res.video_b.video_id,
        savedAt: new Date().toISOString(),
      });

      try {
        const history = await fetchThreadHistory(pairThreadId);
        if (history.messages.length > 0) {
          setMessages(
            history.messages.map((m) => ({
              role: m.role,
              content: m.content,
              citations: m.citations,
              timestamp: new Date(m.created_at).toLocaleTimeString([], {
                hour: "2-digit",
                minute: "2-digit",
              }),
              isStreaming: false,
            }))
          );
        }
      } catch {
        // Non-fatal if history restore fails
      }
    } catch (e) {
      setIngestError(
        e instanceof ApiError
          ? `${e.status}: ${e.detail}`
          : (e as Error).message
      );
    } finally {
      setIngesting(false);
    }
  };

  const handleSend = (question: string) => {
    if (!videoA || !videoB || !question.trim() || chatLoading) return;

    const now = new Date().toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    });

    const userMsg: PanelMessage = {
      role: "user",
      content: question,
      timestamp: now,
    };

    const assistantMsg: PanelMessage = {
      role: "assistant",
      content: "",
      timestamp: now,
      isStreaming: true,
    };

    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    setChatLoading(true);

    const url = buildChatUrl({
      threadId,
      videoAId: videoA.video_id,
      videoBId: videoB.video_id,
      question,
    });

    const stream = openChatStream(url);
    closeStreamRef.current = () => stream.close();

    let buffer = "";

    stream.on("metadata", (meta) => {
      setMessages((prev) => {
        const next = [...prev];
        const last = next[next.length - 1];
        if (last && last.role === "assistant") {
          next[next.length - 1] = {
            ...last,
            query_class: meta.query_class,
            retrieval_mode: meta.retrieval_mode,
            retrieval_ms: meta.retrieval_ms,
            citations: meta.citations,
          };
        }
        return next;
      });
    });

    stream.on("token", (tok) => {
      if (streamEnabled) {
        setMessages((prev) => {
          const next = [...prev];
          const last = next[next.length - 1];
          if (last && last.role === "assistant") {
            next[next.length - 1] = {
              ...last,
              content: last.content + tok,
            };
          }
          return next;
        });
      } else {
        buffer += tok;
      }
    });

    stream.on("grounding", (telemetry) => {
      setMessages((prev) => {
        const next = [...prev];
        const last = next[next.length - 1];
        if (last && last.role === "assistant") {
          next[next.length - 1] = {
            ...last,
            grounding: telemetry,
          };
        }
        return next;
      });
    });

    stream.on("done", () => {
      setMessages((prev) => {
        const next = [...prev];
        const last = next[next.length - 1];
        if (last && last.role === "assistant") {
          next[next.length - 1] = {
            ...last,
            content: streamEnabled ? last.content : buffer,
            isStreaming: false,
          };
        }
        return next;
      });
      setChatLoading(false);
    });

    stream.on("fail", (err) => {
      setMessages((prev) => {
        const next = [...prev];
        const last = next[next.length - 1];
        if (last && last.role === "assistant") {
          next[next.length - 1] = {
            ...last,
            content: last.content || `[error] ${err.message}`,
            isStreaming: false,
          };
        }
        return next;
      });
      setChatLoading(false);
    });
  };

  const handleCitationClick = (videoLabel: "A" | "B", seconds: number) => {
    const targetVideo = videoLabel === "A" ? videoA : videoB;
    if (!targetVideo) return;

    const cleanSeconds = Math.max(0, Math.floor(seconds));
    const req: SeekRequest = {
      seconds: cleanSeconds,
      nonce: ++seekNonceRef.current,
    };

    if (!inlinePlayer[videoLabel]) {
      setInlineStart((prev) => ({ ...prev, [videoLabel]: cleanSeconds }));
      setInlinePlayer((prev) => ({ ...prev, [videoLabel]: true }));
    }
    setSeekState((prev) => ({ ...prev, [videoLabel]: req }));
  };

  const handleToggleInlinePlayer = (videoLabel: "A" | "B") => {
    setInlinePlayer((prev) => {
      const nextActive = !prev[videoLabel];
      if (nextActive) {
        const existingSeconds = Math.max(
          0,
          Math.floor(seekState[videoLabel]?.seconds ?? 0)
        );
        setInlineStart((s) => ({ ...s, [videoLabel]: existingSeconds }));
      }
      return { ...prev, [videoLabel]: nextActive };
    });
  };

  const handleClear = () => {
    closeStreamRef.current?.();
    setMessages([]);
    setChatLoading(false);
    setSeekState({ A: null, B: null });
    if (videoA && videoB) {
      setThreadId(resetThreadIdForPair(videoA.video_id, videoB.video_id));
    } else {
      setThreadId(crypto.randomUUID());
    }
  };

  const handleNewAnalysis = () => {
    closeStreamRef.current?.();
    resetPlayerState();
    setVideoA(null);
    setVideoB(null);
    setUrlA("");
    setUrlB("");
    setMessages([]);
    setChatLoading(false);
    setIngestError(null);
    setThreadId(crypto.randomUUID());
  };

  const { citationsA, citationsB } = useMemo(() => {
    const latestWithCitations = [...messages]
      .reverse()
      .find((m) => m.role === "assistant" && (m.citations?.length ?? 0) > 0);
    const list = latestWithCitations?.citations ?? [];
    return {
      citationsA: list.filter((c) => c.video_label === "A"),
      citationsB: list.filter((c) => c.video_label === "B"),
    };
  }, [messages]);

  const mapVideoMetadata = (v: VideoData | null) => {
    if (!v) return undefined;
    return {
      videoId: v.video_id,
      title: v.title,
      channel: v.channel_name,
      verified: (v.follower_count ?? 0) > 100000,
      date: v.upload_date ?? "",
      duration: formatDuration(v.duration_seconds),
      durationSeconds: v.duration_seconds,
      thumbnail: v.thumbnail_url ?? "",
      views: v.view_count,
      likes: v.like_count,
      comments: v.comment_count,
      subscribers: v.follower_count ?? 0,
      engagementRate: v.engagement_rate,
    };
  };

  const hasVideos = !!videoA && !!videoB;

  return (
    <>
      <LoadingOverlay visible={ingesting} />

      <div className="min-h-screen bg-[#F5F5F7] dark:bg-[#0a0a0f] text-gray-900 dark:text-[#F9FAFB] flex flex-col transition-colors duration-200">
        <Navbar
          onNewAnalysis={handleNewAnalysis}
          exportDisabled={!hasVideos}
          onExport={() => {
            if (videoA && videoB) {
              downloadMarkdownReport({ videoA, videoB, messages });
            }
          }}
        />

        <main className="flex-1 flex flex-col md:flex-row gap-0 overflow-hidden">
          <aside className="w-full md:w-[30%] md:min-w-[360px] md:max-w-[440px] flex-shrink-0 border-r border-gray-200 dark:border-white/8 flex flex-col p-5 gap-4 overflow-y-auto bg-[#EEEEEF] dark:bg-[#0D0D14] justify-between h-auto md:h-[calc(100vh-3.5rem)] transition-colors duration-200">
            <div className="space-y-4">
              <div>
                <div className="text-[10px] font-bold uppercase tracking-widest text-gray-500 dark:text-[#6B7280] font-mono">
                  VIDEO INPUTS
                </div>
              </div>

              {ingestError && (
                <ErrorBanner
                  message={ingestError}
                  onDismiss={() => setIngestError(null)}
                />
              )}

              <VideoInputCard
                label="A"
                value={urlA}
                onChange={setUrlA}
                onSubmit={() => void handleIngest()}
                loading={ingesting}
                videoId={videoA?.video_id}
                activeSeek={seekState.A}
                isPlayingInline={inlinePlayer.A}
                initialStartSeconds={inlineStart.A}
                onToggleInlinePlayer={() => handleToggleInlinePlayer("A")}
                citations={citationsA}
                onSeek={(seconds) => handleCitationClick("A", seconds)}
                video={mapVideoMetadata(videoA)}
              />

              <VideoInputCard
                label="B"
                value={urlB}
                onChange={setUrlB}
                onSubmit={() => void handleIngest()}
                loading={ingesting}
                videoId={videoB?.video_id}
                activeSeek={seekState.B}
                isPlayingInline={inlinePlayer.B}
                initialStartSeconds={inlineStart.B}
                onToggleInlinePlayer={() => handleToggleInlinePlayer("B")}
                citations={citationsB}
                onSeek={(seconds) => handleCitationClick("B", seconds)}
                video={mapVideoMetadata(videoB)}
              />

              {hasVideos && (
                <MetricsTable
                  videoA={{
                    views: videoA.view_count,
                    likes: videoA.like_count,
                    comments: videoA.comment_count,
                    engagementRate: videoA.engagement_rate,
                  }}
                  videoB={{
                    views: videoB.view_count,
                    likes: videoB.like_count,
                    comments: videoB.comment_count,
                    engagementRate: videoB.engagement_rate,
                  }}
                />
              )}

              {recentPairs.length > 0 && !ingesting && (
                <div className="pt-2 space-y-2">
                  <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-widest text-gray-500 dark:text-[#6B7280] font-mono">
                    <History className="w-3 h-3" />
                    <span>Recent Comparisons</span>
                  </div>
                  <div className="space-y-1.5">
                    {recentPairs.map((pair) => {
                      const isActive =
                        videoA?.video_id === pair.videoAId &&
                        videoB?.video_id === pair.videoBId;
                      return (
                        <button
                          key={`${pair.videoAId}-${pair.videoBId}`}
                          type="button"
                          onClick={() => void handleIngest(pair.urlA, pair.urlB)}
                          title={`${pair.titleA} vs ${pair.titleB}`}
                          className={`w-full text-left rounded-xl border px-3 py-2 transition-colors duration-150 cursor-pointer focus-visible:ring-2 focus-visible:ring-[#7C3AED]/50 focus-visible:outline-none ${
                            isActive
                              ? "border-purple-400/60 dark:border-purple-500/40 bg-purple-50/70 dark:bg-purple-500/10"
                              : "border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] hover:bg-white dark:hover:bg-white/[0.05]"
                          }`}
                        >
                          <div className="text-xs font-medium text-gray-900 dark:text-white/90 truncate">
                            {pair.titleA}
                          </div>
                          <div className="text-[11px] text-gray-500 dark:text-white/50 truncate">
                            vs {pair.titleB}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            <div className="pt-6">
              <AnalyzeButton
                disabled={!urlA.trim() || !urlB.trim()}
                loading={ingesting}
                onClick={() => void handleIngest()}
              />
            </div>
          </aside>

          <section className="flex-1 flex flex-col p-5 bg-white dark:bg-[#0A0A0F] h-auto md:h-[calc(100vh-3.5rem)] transition-colors duration-200">
            {!hasVideos ? (
              <div className="flex-1 flex flex-col items-center justify-center border border-gray-200 dark:border-white/5 border-dashed rounded-xl p-8 bg-white dark:bg-[#12121c]/30">
                <EmptyState
                  onSelectSample={(sampleA, sampleB) =>
                    void handleIngest(sampleA, sampleB)
                  }
                  loading={ingesting}
                />
              </div>
            ) : (
              <ChatPanel
                messages={messages}
                loading={chatLoading}
                streamEnabled={streamEnabled}
                onStreamToggle={setStreamEnabled}
                onSend={handleSend}
                onCitationClick={handleCitationClick}
                onClear={handleClear}
                disabled={chatLoading}
              />
            )}
          </section>
        </main>
      </div>
    </>
  );
}
