"use client";

import { useCallback, useEffect, useState } from "react";
import {
  BookmarkPlus,
  FolderKanban,
  Loader2,
  LogOut,
  Trash2,
} from "lucide-react";
import {
  ApiError,
  type ProjectAuthOptions,
  createProject,
  deleteProject,
  isDevProjectAuthEnabled,
  listProjects,
} from "@/lib/api";
import { formatDate } from "@/lib/format";
import type { ProjectItem, VideoMetadata } from "@/lib/types";

const AUTH_TOKEN_KEY = "creatorjoy_auth_token";
const DEV_USER_ID_KEY = "creatorjoy_dev_user_id";

interface ClerkWindow extends Window {
  Clerk?: {
    session?: {
      getToken?: () => Promise<string | null>;
    } | null;
  };
}

interface SavedProjectsProps {
  activeVideoA: VideoMetadata | null;
  activeVideoB: VideoMetadata | null;
  activeUrlA: string;
  activeUrlB: string;
  activeThreadId: string;
  ingesting: boolean;
  onLoadProject: (project: ProjectItem) => void;
}

async function resolveProjectAuth(): Promise<ProjectAuthOptions | null> {
  if (typeof window === "undefined") return null;

  try {
    const clerkToken = await (window as ClerkWindow).Clerk?.session?.getToken?.();
    if (clerkToken && clerkToken.trim()) {
      return { bearerToken: clerkToken.trim() };
    }
  } catch {
    // Ignore Clerk lookup failures when Clerk is not mounted
  }

  try {
    const storedToken = window.localStorage.getItem(AUTH_TOKEN_KEY)?.trim();
    if (storedToken) {
      return { bearerToken: storedToken };
    }
  } catch {
    // Ignore storage read errors
  }

  if (isDevProjectAuthEnabled()) {
    try {
      const devId =
        window.localStorage.getItem(DEV_USER_ID_KEY)?.trim() ||
        process.env.NEXT_PUBLIC_DEV_USER_ID?.trim();
      if (devId) {
        return { devUserId: devId };
      }
    } catch {
      const envDevId = process.env.NEXT_PUBLIC_DEV_USER_ID?.trim();
      if (envDevId) {
        return { devUserId: envDevId };
      }
    }
  }

  return null;
}

export function SavedProjects({
  activeVideoA,
  activeVideoB,
  activeUrlA,
  activeUrlB,
  activeThreadId,
  ingesting,
  onLoadProject,
}: SavedProjectsProps) {
  const [auth, setAuth] = useState<ProjectAuthOptions | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [status, setStatus] = useState<
    "signed_out" | "loading" | "authenticated"
  >("signed_out");
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [saving, setSaving] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [devInputOpen, setDevInputOpen] = useState(false);
  const [devUserDraft, setDevUserDraft] = useState("dev-creator-1");

  const devAuthAllowed = isDevProjectAuthEnabled();

  const loadProjects = useCallback(async (creds: ProjectAuthOptions) => {
    setStatus("loading");
    setErrorMsg(null);
    try {
      const items = await listProjects(creds);
      setProjects(items);
      setStatus("authenticated");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setProjects([]);
        setStatus("signed_out");
        return;
      }
      setErrorMsg(
        err instanceof ApiError
          ? err.detail
          : "Could not load saved projects."
      );
      setStatus("authenticated");
    }
  }, []);

  useEffect(() => {
    let active = true;
    resolveProjectAuth().then((creds) => {
      if (!active) return;
      setAuth(creds);
      setAuthChecked(true);
      if (creds) {
        void loadProjects(creds);
      } else {
        setStatus("signed_out");
      }
    });
    return () => {
      active = false;
    };
  }, [loadProjects]);

  const handleSaveCurrent = async () => {
    if (!auth || !activeVideoA || !activeVideoB || saving || ingesting) return;
    setSaving(true);
    setErrorMsg(null);

    const rawTitle = `${activeVideoA.title} vs ${activeVideoB.title}`;
    const title =
      rawTitle.length > 180 ? `${rawTitle.slice(0, 177)}...` : rawTitle;

    try {
      const created = await createProject(
        {
          title,
          video_a_url: activeUrlA.trim() || activeVideoA.url,
          video_b_url: activeUrlB.trim() || activeVideoB.url,
          thread_id: activeThreadId,
        },
        auth
      );
      setProjects((prev) => [
        created,
        ...prev.filter((item) => item.id !== created.id),
      ]);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setProjects([]);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError ? err.detail : "Failed to save project."
        );
      }
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (projectId: string) => {
    if (!auth || deletingId) return;
    setDeletingId(projectId);
    setErrorMsg(null);
    try {
      await deleteProject(projectId, auth);
      setProjects((prev) => prev.filter((item) => item.id !== projectId));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setProjects([]);
        setStatus("signed_out");
      } else {
        setErrorMsg(
          err instanceof ApiError ? err.detail : "Failed to delete project."
        );
      }
    } finally {
      setDeletingId(null);
    }
  };

  const handleDevSignIn = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = devUserDraft.trim();
    if (!cleaned || !devAuthAllowed) return;
    try {
      window.localStorage.setItem(DEV_USER_ID_KEY, cleaned);
    } catch {
      // Ignore storage errors
    }
    const creds: ProjectAuthOptions = { devUserId: cleaned };
    setAuth(creds);
    setDevInputOpen(false);
    await loadProjects(creds);
  };

  const handleSignOut = () => {
    try {
      window.localStorage.removeItem(AUTH_TOKEN_KEY);
      window.localStorage.removeItem(DEV_USER_ID_KEY);
    } catch {
      // Ignore storage errors
    }
    setAuth(null);
    setProjects([]);
    setErrorMsg(null);
    setStatus("signed_out");
  };

  if (!authChecked) {
    return null;
  }

  const canSavePair = Boolean(activeVideoA && activeVideoB && !ingesting);
  const activeIdentity = auth?.devUserId || (auth?.bearerToken ? "Signed in" : "");

  return (
    <div className="pt-2 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-widest text-gray-500 dark:text-[#6B7280] font-mono">
          <FolderKanban className="w-3 h-3" />
          <span>Saved Projects</span>
        </div>

        {status === "authenticated" && (
          <div className="flex items-center gap-1.5">
            {canSavePair && (
              <button
                type="button"
                onClick={() => void handleSaveCurrent()}
                disabled={saving}
                title="Save current video comparison and chat thread"
                className="inline-flex items-center gap-1 rounded-md border border-purple-500/30 bg-purple-500/10 px-2 py-0.5 text-[10px] font-medium text-purple-700 dark:text-purple-300 hover:bg-purple-500/20 transition-colors cursor-pointer disabled:opacity-50"
              >
                {saving ? (
                  <Loader2 className="w-2.5 h-2.5 animate-spin" />
                ) : (
                  <BookmarkPlus className="w-2.5 h-2.5" />
                )}
                <span>{saving ? "Saving..." : "Save pair"}</span>
              </button>
            )}
            <button
              type="button"
              onClick={handleSignOut}
              title={`Sign out (${activeIdentity})`}
              aria-label="Sign out of saved projects"
              className="p-1 rounded text-gray-400 hover:text-gray-700 dark:text-white/40 dark:hover:text-white/80 transition-colors cursor-pointer"
            >
              <LogOut className="w-3 h-3" />
            </button>
          </div>
        )}
      </div>

      {status === "signed_out" && (
        <div className="rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2.5 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] text-gray-500 dark:text-white/50">
              Sign in to save &amp; reload cloud projects.
            </span>
            {devAuthAllowed && !devInputOpen && (
              <button
                type="button"
                onClick={() => setDevInputOpen(true)}
                className="text-[10px] font-medium text-purple-700 dark:text-purple-300 hover:underline shrink-0 cursor-pointer"
              >
                Dev user
              </button>
            )}
          </div>

          {devAuthAllowed && devInputOpen && (
            <form onSubmit={(e) => void handleDevSignIn(e)} className="flex gap-1.5">
              <input
                type="text"
                value={devUserDraft}
                onChange={(e) => setDevUserDraft(e.target.value)}
                placeholder="X-User-Id (local dev)"
                className="flex-1 min-w-0 rounded-md border border-gray-300 dark:border-white/10 bg-white dark:bg-[#14141f] px-2 py-1 text-[11px] text-gray-900 dark:text-white focus:outline-none focus:ring-1 focus:ring-[#7C3AED]"
              />
              <button
                type="submit"
                className="rounded-md bg-[#7C3AED] hover:bg-[#6D28D9] px-2.5 py-1 text-[10px] font-medium text-white cursor-pointer"
              >
                Connect
              </button>
            </form>
          )}
        </div>
      )}

      {status === "loading" && (
        <div className="flex items-center gap-2 rounded-xl border border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] px-3 py-2 text-[11px] text-gray-500 dark:text-white/50">
          <Loader2 className="w-3 h-3 animate-spin" />
          <span>Loading saved projects...</span>
        </div>
      )}

      {errorMsg && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-200">
          {errorMsg}
        </div>
      )}

      {status === "authenticated" && projects.length === 0 && !errorMsg && (
        <div className="rounded-xl border border-dashed border-gray-200 dark:border-white/10 px-3 py-2 text-[11px] text-gray-500 dark:text-white/45">
          {canSavePair
            ? "No saved projects yet. Click Save pair above."
            : "Analyze two videos to save your first project."}
        </div>
      )}

      {status === "authenticated" && projects.length > 0 && (
        <div className="space-y-1.5">
          {projects.map((project) => {
            const isActive =
              activeVideoA?.video_id === project.video_a_id &&
              activeVideoB?.video_id === project.video_b_id &&
              activeThreadId === project.thread_id;

            return (
              <div
                key={project.id}
                className={`flex items-center gap-2 rounded-xl border px-3 py-2 transition-colors duration-150 ${
                  isActive
                    ? "border-purple-400/60 dark:border-purple-500/40 bg-purple-50/70 dark:bg-purple-500/10"
                    : "border-gray-200 dark:border-white/8 bg-white/60 dark:bg-white/[0.02] hover:bg-white dark:hover:bg-white/[0.05]"
                }`}
              >
                <button
                  type="button"
                  onClick={() => onLoadProject(project)}
                  disabled={ingesting}
                  title={`Load ${project.title}`}
                  className="flex-1 min-w-0 text-left cursor-pointer disabled:opacity-60 focus-visible:outline-none"
                >
                  <div className="text-xs font-medium text-gray-900 dark:text-white/90 truncate">
                    {project.title}
                  </div>
                  <div className="text-[10px] text-gray-500 dark:text-white/45 truncate font-mono">
                    {project.video_a_id} vs {project.video_b_id} ·{" "}
                    {formatDate(project.created_at)}
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => void handleDelete(project.id)}
                  disabled={deletingId === project.id}
                  title="Delete saved project"
                  aria-label={`Delete ${project.title}`}
                  className="p-1 rounded text-gray-400 hover:text-rose-500 dark:text-white/35 dark:hover:text-rose-400 transition-colors shrink-0 cursor-pointer disabled:opacity-40"
                >
                  {deletingId === project.id ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Trash2 className="w-3.5 h-3.5" />
                  )}
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
