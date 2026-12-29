"use client";

import React from "react";
import { Play } from "lucide-react";

interface SamplePair {
  title: string;
  subtitle: string;
  urlA: string;
  urlB: string;
}

const SAMPLE_PAIRS: SamplePair[] = [
  {
    title: "HTML vs Python (100s)",
    subtitle: "2 short videos · instant demo",
    urlA: "https://www.youtube.com/watch?v=ok-plXXHlWw",
    urlB: "https://www.youtube.com/watch?v=x7X9w_GIm1s",
  },
  {
    title: "JavaScript vs TypeScript",
    subtitle: "2 short videos · instant demo",
    urlA: "https://www.youtube.com/watch?v=DHjqpvDnNGE",
    urlB: "https://www.youtube.com/watch?v=zQnBQ4tB3ZA",
  },
  {
    title: "React vs CSS (100s)",
    subtitle: "2 short videos · instant demo",
    urlA: "https://www.youtube.com/watch?v=Tn6-PIqc4UM",
    urlB: "https://www.youtube.com/watch?v=OEV8gMkCHXQ",
  },
];

interface EmptyStateProps {
  onSelectSample?: (urlA: string, urlB: string) => void;
  loading?: boolean;
}

export function EmptyState({
  onSelectSample,
  loading = false,
}: EmptyStateProps) {
  return (
    <div className="flex flex-col items-center justify-center h-full gap-5 select-none text-center p-6">
      {/* Decorative Sparkle Character with text gradient */}
      <span className="text-6xl bg-gradient-to-r from-purple-400 via-pink-400 to-indigo-400 bg-clip-text text-transparent animate-pulse select-none font-bold">
        ✦
      </span>

      {/* Heading & Subtitle */}
      <div className="space-y-2">
        <h3 className="text-lg font-semibold text-gray-900 dark:text-white tracking-wide">
          Drop two videos. Ask anything.
        </h3>
        <p className="text-sm text-gray-600 dark:text-white/60 max-w-[280px] mx-auto leading-relaxed">
          Hooks, engagement, improvements — all in one chat.
        </p>
      </div>

      {/* Example Chips */}
      <div className="flex flex-wrap items-center justify-center gap-2 mt-1 max-w-md">
        <div className="border border-gray-200 dark:border-white/10 bg-gray-50 dark:bg-white/[0.02] rounded-full px-4 py-1.5 text-xs text-gray-500 dark:text-white/40 transition-colors duration-150">
          Why did Video A outperform?
        </div>
        <div className="border border-gray-200 dark:border-white/10 bg-gray-50 dark:bg-white/[0.02] rounded-full px-4 py-1.5 text-xs text-gray-500 dark:text-white/40 transition-colors duration-150">
          Compare the hooks
        </div>
        <div className="border border-gray-200 dark:border-white/10 bg-gray-50 dark:bg-white/[0.02] rounded-full px-4 py-1.5 text-xs text-gray-500 dark:text-white/40 transition-colors duration-150">
          What should I fix?
        </div>
      </div>

      {/* One-Click Sample Pairs */}
      {onSelectSample && (
        <div className="w-full max-w-xl mt-3 pt-4 border-t border-gray-200/80 dark:border-white/5 space-y-2.5">
          <div className="text-[10px] font-mono uppercase tracking-widest text-gray-500 dark:text-[#6B7280]">
            Try a sample pair
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            {SAMPLE_PAIRS.map((sample) => (
              <button
                key={sample.title}
                type="button"
                disabled={loading}
                onClick={() => onSelectSample(sample.urlA, sample.urlB)}
                className="group text-left rounded-xl border border-gray-200 dark:border-white/10 bg-gray-50/70 dark:bg-white/[0.02] hover:border-purple-400/60 dark:hover:border-purple-500/40 hover:bg-purple-50/50 dark:hover:bg-purple-500/5 px-3 py-2.5 transition-all duration-150 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed focus-visible:ring-2 focus-visible:ring-[#7C3AED]/50 focus-visible:outline-none"
              >
                <div className="flex items-center gap-1.5 text-xs font-medium text-gray-900 dark:text-white/90 group-hover:text-purple-600 dark:group-hover:text-purple-300 transition-colors">
                  <Play className="w-3 h-3 shrink-0 text-[#7C3AED]" />
                  <span className="truncate">{sample.title}</span>
                </div>
                <div className="text-[10px] font-mono text-gray-500 dark:text-white/40 mt-1 truncate">
                  {sample.subtitle}
                </div>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
