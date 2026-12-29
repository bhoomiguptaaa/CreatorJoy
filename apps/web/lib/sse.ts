// Typed wrappers around EventSource for /api/chat and /api/ingest/stream.

import type {
  ChatMetadataEvent,
  GroundingTelemetry,
  IngestProgressEvent,
  IngestResponse,
  IngestVideoDoneEvent,
} from "./types";

type Listeners = {
  metadata?: (data: ChatMetadataEvent) => void;
  token?: (data: string) => void;
  grounding?: (data: GroundingTelemetry) => void;
  done?: () => void;
  fail?: (error: { message: string }) => void;
};

export interface ChatStream {
  on<K extends keyof Listeners>(event: K, fn: NonNullable<Listeners[K]>): void;
  close(): void;
}

export function openChatStream(url: string): ChatStream {
  const es = new EventSource(url);
  const listeners: Listeners = {};

  es.addEventListener("metadata", (e: MessageEvent) => {
    try {
      const data = JSON.parse(e.data) as ChatMetadataEvent;
      listeners.metadata?.(data);
    } catch {
      /* ignore malformed event */
    }
  });

  es.addEventListener("token", (e: MessageEvent) => {
    listeners.token?.(e.data);
  });

  es.addEventListener("grounding", (e: MessageEvent) => {
    try {
      const data = JSON.parse(e.data) as GroundingTelemetry;
      listeners.grounding?.(data);
    } catch {
      /* ignore malformed event */
    }
  });

  es.addEventListener("done", () => {
    listeners.done?.();
    es.close();
  });

  es.addEventListener("error", (e: MessageEvent) => {
    if (e.data) {
      try {
        const parsed = JSON.parse(e.data);
        listeners.fail?.({ message: parsed.error ?? "unknown error" });
      } catch {
        listeners.fail?.({ message: "unparseable error event" });
      }
    } else if (es.readyState === EventSource.CLOSED) {
      listeners.fail?.({ message: "connection closed" });
    }
    es.close();
  });

  return {
    on(event, fn) {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      (listeners as any)[event] = fn;
    },
    close() {
      es.close();
    },
  };
}

type IngestListeners = {
  progress?: (data: IngestProgressEvent) => void;
  video_done?: (data: IngestVideoDoneEvent) => void;
  done?: (data: IngestResponse) => void;
  fail?: (error: { message: string; isConnectionError?: boolean }) => void;
};

export interface IngestStream {
  on<K extends keyof IngestListeners>(
    event: K,
    fn: NonNullable<IngestListeners[K]>,
  ): void;
  close(): void;
}

export function openIngestStream(url: string): IngestStream {
  const es = new EventSource(url);
  const listeners: IngestListeners = {};

  es.addEventListener("progress", (e: MessageEvent) => {
    try {
      const data = JSON.parse(e.data) as IngestProgressEvent;
      listeners.progress?.(data);
    } catch {
      /* ignore malformed event */
    }
  });

  es.addEventListener("video_done", (e: MessageEvent) => {
    try {
      const data = JSON.parse(e.data) as IngestVideoDoneEvent;
      listeners.video_done?.(data);
    } catch {
      /* ignore malformed event */
    }
  });

  es.addEventListener("done", (e: MessageEvent) => {
    try {
      const data = JSON.parse(e.data) as IngestResponse;
      listeners.done?.(data);
    } catch {
      listeners.fail?.({ message: "malformed completion payload" });
    }
    es.close();
  });

  es.addEventListener("error", (e: MessageEvent) => {
    if (e.data) {
      try {
        const parsed = JSON.parse(e.data);
        listeners.fail?.({
          message: parsed.error ?? "ingestion failed",
          isConnectionError: false,
        });
      } catch {
        listeners.fail?.({
          message: "unparseable ingestion error",
          isConnectionError: false,
        });
      }
    } else {
      listeners.fail?.({
        message: "ingestion stream connection failed",
        isConnectionError: true,
      });
    }
    es.close();
  });

  return {
    on(event, fn) {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      (listeners as any)[event] = fn;
    },
    close() {
      es.close();
    },
  };
}
