"use client";

import { useState, useRef } from "react";
import { Navbar } from "@/components/Navbar";
import { VideoInputCard } from "@/components/VideoInputCard";
import { AnalyzeButton } from "@/components/AnalyzeButton";
import { MetricsTable } from "@/components/MetricsTable";
import { ChatPanel, type PanelMessage } from "@/components/ChatPanel";
import { LoadingOverlay } from "@/components/LoadingOverlay";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBanner } from "@/components/ErrorBanner";
import { ApiError, ingestVideos, buildChatUrl } from "@/lib/api";
import { formatDuration } from "@/lib/format";
import { openChatStream } from "@/lib/sse";
import type { VideoMetadata } from "@/lib/types";

type VideoData = VideoMetadata;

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

  const closeStreamRef = useRef<(() => void) | null>(null);

  const handleIngest = async () => {
    if (!urlA.trim() || !urlB.trim()) return;
    setIngesting(true);
    setIngestError(null);
    setVideoA(null);
    setVideoB(null);
    setMessages([]);
    setThreadId(crypto.randomUUID());
    try {
      const res = await ingestVideos(urlA, urlB);
      setVideoA(res.video_a);
      setVideoB(res.video_b);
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

    let handled = false;
    const iframes = document.querySelectorAll("iframe");
    iframes.forEach((iframe) => {
      if (iframe.src.includes(targetVideo.video_id)) {
        iframe.contentWindow?.postMessage(
          JSON.stringify({ event: "command", func: "seekTo", args: [seconds, true] }),
          "*"
        );
        iframe.contentWindow?.postMessage(
          JSON.stringify({ event: "command", func: "playVideo", args: [] }),
          "*"
        );
        handled = true;
      }
    });

    if (!handled) {
      const ts = Math.max(0, Math.floor(seconds));
      window.open(
        `https://www.youtube.com/watch?v=${targetVideo.video_id}&t=${ts}s`,
        "_blank",
        "noopener,noreferrer"
      );
    }
  };

  const handleClear = () => {
    closeStreamRef.current?.();
    setMessages([]);
    setChatLoading(false);
    setThreadId(crypto.randomUUID());
  };

  const handleNewAnalysis = () => {
    closeStreamRef.current?.();
    setVideoA(null);
    setVideoB(null);
    setUrlA("");
    setUrlB("");
    setMessages([]);
    setChatLoading(false);
    setIngestError(null);
    setThreadId(crypto.randomUUID());
  };

  const mapVideoMetadata = (v: VideoData | null) => {
    if (!v) return undefined;
    return {
      title: v.title,
      channel: v.channel_name,
      verified: (v.follower_count ?? 0) > 100000,
      date: v.upload_date ?? "",
      duration: formatDuration(v.duration_seconds),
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
          onExport={() => alert("Report exported successfully!")}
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
                onSubmit={handleIngest}
                loading={ingesting}
                video={mapVideoMetadata(videoA)}
              />

              <VideoInputCard
                label="B"
                value={urlB}
                onChange={setUrlB}
                onSubmit={handleIngest}
                loading={ingesting}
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
            </div>

            <div className="pt-6">
              <AnalyzeButton
                disabled={!urlA.trim() || !urlB.trim()}
                loading={ingesting}
                onClick={handleIngest}
              />
            </div>
          </aside>

          <section className="flex-1 flex flex-col p-5 bg-white dark:bg-[#0A0A0F] h-auto md:h-[calc(100vh-3.5rem)] transition-colors duration-200">
            {!hasVideos ? (
              <div className="flex-1 flex flex-col items-center justify-center border border-gray-200 dark:border-white/5 border-dashed rounded-xl p-8 bg-white dark:bg-[#12121c]/30">
                <EmptyState />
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
