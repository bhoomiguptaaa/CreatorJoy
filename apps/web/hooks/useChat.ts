"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { buildChatUrl, fetchThreadHistory } from "@/lib/api";
import { getThreadIdForPair, resetThreadIdForPair } from "@/lib/format";
import { openChatStream } from "@/lib/sse";
import type { ChatMessage, QueryClass } from "@/lib/types";

interface UseChatArgs {
  videoAId: string | null;
  videoBId: string | null;
}

interface UseChatReturn {
  messages: ChatMessage[];
  threadId: string;
  isStreaming: boolean;
  send(question: string): void;
  newThread(): void;
}

export function useChat({ videoAId, videoBId }: UseChatArgs): UseChatReturn {
  const [threadId, setThreadId] = useState<string>("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const closeStreamRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    closeStreamRef.current?.();
    setIsStreaming(false);

    if (!videoAId || !videoBId) {
      setThreadId("");
      setMessages([]);
      return;
    }

    const id = getThreadIdForPair(videoAId, videoBId);
    setThreadId(id);

    let cancelled = false;
    fetchThreadHistory(id)
      .then((res) => {
        if (cancelled) return;
        setMessages(
          res.messages.map((m) => ({
            role: m.role,
            content: m.content,
            citations: m.citations,
          })),
        );
      })
      .catch(() => {
        if (cancelled) return;
        setMessages([]);
      });

    return () => {
      cancelled = true;
    };
  }, [videoAId, videoBId]);

  const send = useCallback(
    (question: string) => {
      if (!videoAId || !videoBId || !threadId || !question.trim()) return;
      if (isStreaming) return;

      setMessages((prev) => [
        ...prev,
        { role: "user", content: question },
        { role: "assistant", content: "", isStreaming: true },
      ]);
      setIsStreaming(true);

      const url = buildChatUrl({
        threadId,
        videoAId,
        videoBId,
        question,
      });
      const stream = openChatStream(url);
      closeStreamRef.current = () => stream.close();

      stream.on("metadata", (meta) => {
        setMessages((prev) => {
          const next = [...prev];
          const last = next[next.length - 1];
          if (last && last.role === "assistant") {
            next[next.length - 1] = {
              ...last,
              query_class: meta.query_class as QueryClass,
              retrieval_mode: meta.retrieval_mode,
              retrieval_ms: meta.retrieval_ms,
              citations: meta.citations,
            };
          }
          return next;
        });
      });

      stream.on("token", (tok) => {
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
            next[next.length - 1] = { ...last, isStreaming: false };
          }
          return next;
        });
        setIsStreaming(false);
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
        setIsStreaming(false);
      });
    },
    [videoAId, videoBId, threadId, isStreaming],
  );

  const newThread = useCallback(() => {
    closeStreamRef.current?.();
    if (!videoAId || !videoBId) return;
    const id = resetThreadIdForPair(videoAId, videoBId);
    setThreadId(id);
    setMessages([]);
    setIsStreaming(false);
  }, [videoAId, videoBId]);

  useEffect(() => {
    return () => closeStreamRef.current?.();
  }, []);

  return { messages, threadId, isStreaming, send, newThread };
}
