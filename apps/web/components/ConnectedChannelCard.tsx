"use client";

import { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Unlink,
  Youtube,
} from "lucide-react";
import {
  AUTH_CHANGED_EVENT,
  ApiError,
  type ProjectAuthOptions,
  completeYouTubeCallback,
  disconnectChannel,
  getYouTubeAuthorizeUrl,
  listConnectedChannels,
  resolveProjectAuth,
  syncChannel,
} from "@/lib/api";
import { formatDate } from "@/lib/format";
import type { ChannelConnection } from "@/lib/types";

interface ConnectedChannelCardProps {
  disabled?: boolean;
}

export function ConnectedChannelCard({
  disabled = false,
}: ConnectedChannelCardProps) {
  const [auth, setAuth] = useState<ProjectAuthOptions | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [status, setStatus] = useState<
    "signed_out" | "loading" | "authenticated"
  >("signed_out");
  const [channel, setChannel] = useState<ChannelConnection | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [pendingAuthUrl, setPendingAuthUrl] = useState<string | null>(null);
  const [pendingState, setPendingState] = useState("");
  const [oauthCode, setOauthCode] = useState("");
  const [completingCallback, setCompletingCallback] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [lastSyncedCount, setLastSyncedCount] = useState<number | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadChannels = useCallback(async (creds: ProjectAuthOptions) => {
    setStatus("loading");
    setErrorMsg(null);
    try {
      const items = await listConnectedChannels(creds);
      setChannel(items[0] ?? null);
      setStatus("authenticated");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setChannel(null);
        setStatus("signed_out");
        return;
      }
      setErrorMsg(
        err instanceof ApiError
          ? err.detail
          : "Could not load YouTube channel connection."
      );
      setStatus("authenticated");
    }
  }, []);

  const refreshAuthAndChannels = useCallback(async () => {
    const creds = await resolveProjectAuth();
    setAuth(creds);
    setAuthChecked(true);
    if (!creds) {
      setChannel(null);
      setStatus("signed_out");
      setPendingAuthUrl(null);
      setPendingState("");
      setLastSyncedCount(null);
      return;
    }

    // Complete OAuth callback automatically if Google redirected back with code & state
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      const codeParam = params.get("code")?.trim();
      const stateParam = params.get("state")?.trim();
      if (codeParam && stateParam) {
        try {
          const connected = await completeYouTubeCallback(
            codeParam,
            stateParam,
            creds
          );
          setChannel(connected);
          setStatus("authenticated");
          params.delete("code");
          params.delete("state");
          params.delete("scope");
          const remaining = params.toString();
          const cleanUrl = `${window.location.pathname}${
            remaining ? `?${remaining}` : ""
          }${window.location.hash}`;
          window.history.replaceState({}, "", cleanUrl);
          return;
        } catch (err) {
          if (err instanceof ApiError && err.status === 401) {
            setChannel(null);
            setStatus("signed_out");
            return;
          }
          setErrorMsg(
            err instanceof ApiError
              ? err.detail
              : "Failed to complete YouTube OAuth callback."
          );
        }
      }
    }

    await loadChannels(creds);
  }, [loadChannels]);

  useEffect(() => {
    void refreshAuthAndChannels();
    const onAuthChanged = () => {
      void refreshAuthAndChannels();
    };
    window.addEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    };
  }, [refreshAuthAndChannels]);

  const handleStartOAuth = async () => {
    if (!auth || connecting || disabled) return;
    setConnecting(true);
    setErrorMsg(null);
    try {
      const { authorize_url, state } = await getYouTubeAuthorizeUrl(auth);
      setPendingAuthUrl(authorize_url);
      setPendingState(state);
      window.open(authorize_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setChannel(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "Could not start YouTube OAuth."
        );
      }
    } finally {
      setConnecting(false);
    }
  };

  const handleCompleteCallback = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!auth || !oauthCode.trim() || !pendingState.trim() || completingCallback) {
      return;
    }
    setCompletingCallback(true);
    setErrorMsg(null);
    try {
      const connected = await completeYouTubeCallback(
        oauthCode.trim(),
        pendingState.trim(),
        auth
      );
      setChannel(connected);
      setPendingAuthUrl(null);
      setPendingState("");
      setOauthCode("");
      setLastSyncedCount(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setChannel(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError
            ? err.detail
            : "OAuth callback verification failed."
        );
      }
    } finally {
      setCompletingCallback(false);
    }
  };

  const handleSync = async () => {
    if (!auth || !channel || syncing || disabled) return;
    setSyncing(true);
    setErrorMsg(null);
    try {
      const res = await syncChannel(channel.id, auth);
      setChannel(res.connection);
      setLastSyncedCount(res.synced_count);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setChannel(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError ? err.detail : "Channel sync failed."
        );
      }
    } finally {
      setSyncing(false);
    }
  };

  const handleDisconnect = async () => {
    if (!auth || !channel || disconnecting || disabled) return;
    setDisconnecting(true);
    setErrorMsg(null);
    try {
      await disconnectChannel(channel.id, auth);
      setChannel(null);
      setLastSyncedCount(null);
      setPendingAuthUrl(null);
      setPendingState("");
      setOauthCode("");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setChannel(null);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError ? err.detail : "Could not disconnect channel."
        );
      }
    } finally {
      setDisconnecting(false);
    }
  };

  if (!authChecked) {
    return null;
  }

  return (
    <div className="pt-2 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-widest text-gray-500 dark:text-[#6B7280] font-mono">
          <Youtube className="w-3 h-3 text-rose-500" />
          <span>Your YouTube Channel</span>
        </div>
        {status === "authenticated" && channel && (
          <span className="inline-flex items-center gap-1 text-[10px] font-medium text-emerald-700 dark:text-emerald-400">
            <ShieldCheck className="w-3 h-3" />
            <span>Connected</span>
          </span>
        )}
      </div>

      {status === "signed_out" && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          Sign in to connect your own YouTube channel via read-only OAuth.
        </div>
      )}

      {status === "loading" && (
        <div className="flex items-center gap-2 rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          <Loader2 className="w-3 h-3 animate-spin" />
          <span>Checking channel connection...</span>
        </div>
      )}

      {errorMsg && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-200">
          {errorMsg}
        </div>
      )}

      {status === "authenticated" && !channel && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] p-3 space-y-2.5">
          <div className="text-[11px] text-gray-600 dark:text-white/60 leading-relaxed">
            Connect your YouTube channel (`youtube.readonly`) to sync your recent
            videos. Synced stats expire after 30 days and are hard-deleted on
            disconnect.
          </div>

          <button
            type="button"
            onClick={() => void handleStartOAuth()}
            disabled={connecting || disabled}
            className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-purple-500/30 bg-purple-500/10 hover:bg-purple-500/20 px-3 py-1.5 text-xs font-medium text-purple-700 dark:text-purple-300 transition-colors cursor-pointer disabled:opacity-50"
          >
            {connecting ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Youtube className="w-3.5 h-3.5" />
            )}
            <span>
              {connecting ? "Starting OAuth..." : "Connect YouTube channel"}
            </span>
          </button>

          {pendingAuthUrl && (
            <form
              onSubmit={(e) => void handleCompleteCallback(e)}
              className="pt-1 border-t border-gray-200 dark:border-white/8 space-y-1.5"
            >
              <div className="flex items-center justify-between text-[10px] text-gray-500 dark:text-white/50">
                <span>Paste returned OAuth code:</span>
                <a
                  href={pendingAuthUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-0.5 text-purple-600 dark:text-purple-300 hover:underline"
                >
                  <span>Reopen consent</span>
                  <ExternalLink className="w-2.5 h-2.5" />
                </a>
              </div>
              <input
                type="text"
                value={oauthCode}
                onChange={(e) => setOauthCode(e.target.value)}
                placeholder="Authorization code"
                className="w-full rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1 text-[11px] text-gray-900 dark:text-white focus:outline-none focus:ring-1 focus:ring-[#7C3AED]"
              />
              <button
                type="submit"
                disabled={completingCallback || !oauthCode.trim()}
                className="w-full rounded-md bg-[#7C3AED] hover:bg-[#6D28D9] px-2.5 py-1 text-[11px] font-medium text-white cursor-pointer disabled:opacity-50"
              >
                {completingCallback ? "Connecting..." : "Complete OAuth"}
              </button>
            </form>
          )}
        </div>
      )}

      {status === "authenticated" && channel && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/70 dark:bg-white/[0.03] p-3 space-y-2.5">
          <div className="min-w-0">
            <div className="text-xs font-semibold text-gray-900 dark:text-white/90 truncate">
              {channel.channel_title}
            </div>
            <div className="text-[10px] text-gray-500 dark:text-white/45 font-mono truncate">
              {channel.channel_id} ·{" "}
              {channel.stats_fetched_at
                ? `Synced ${formatDate(channel.stats_fetched_at)}`
                : "Not synced yet"}
            </div>
            <div className="text-[10px] text-gray-500 dark:text-white/45 mt-0.5">
              30-day stats retention · hard-deleted on disconnect
            </div>
          </div>

          {lastSyncedCount !== null && (
            <div className="flex items-center gap-1.5 text-[11px] text-emerald-700 dark:text-emerald-400">
              <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
              <span>
                Synced {lastSyncedCount} recent{" "}
                {lastSyncedCount === 1 ? "video" : "videos"}.
              </span>
            </div>
          )}

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void handleSync()}
              disabled={syncing || disconnecting || disabled}
              className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg border border-gray-300 dark:border-white/10 bg-white dark:bg-white/[0.04] hover:bg-gray-50 dark:hover:bg-white/[0.08] px-2.5 py-1.5 text-[11px] font-medium text-gray-800 dark:text-white/90 transition-colors cursor-pointer disabled:opacity-50"
            >
              <RefreshCw
                className={`w-3 h-3 ${syncing ? "animate-spin" : ""}`}
              />
              <span>{syncing ? "Syncing..." : "Sync videos"}</span>
            </button>

            <button
              type="button"
              onClick={() => void handleDisconnect()}
              disabled={disconnecting || syncing || disabled}
              title="Revoke OAuth token and hard-delete stored channel data"
              className="inline-flex items-center justify-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/10 hover:bg-rose-500/20 px-2.5 py-1.5 text-[11px] font-medium text-rose-700 dark:text-rose-300 transition-colors cursor-pointer disabled:opacity-50"
            >
              {disconnecting ? (
                <Loader2 className="w-3 h-3 animate-spin" />
              ) : (
                <Unlink className="w-3 h-3" />
              )}
              <span>{disconnecting ? "Removing..." : "Disconnect"}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
