"use client";

import React from "react";
import { Eye, ThumbsUp, MessageCircle, TrendingUp } from "lucide-react";
import { formatNumber, formatRate } from "@/lib/format";

interface MetricsTableProps {
  videoA: {
    views: number;
    likes: number;
    comments: number;
    engagementRate: number;
  };
  videoB: {
    views: number;
    likes: number;
    comments: number;
    engagementRate: number;
  };
}

export function MetricsTable({ videoA, videoB }: MetricsTableProps) {
  const calculateDelta = (valA: number, valB: number) => {
    if (valA === 0) {
      return valB === 0 ? "0%" : "↑ ∞%";
    }
    const pct = ((valB - valA) / valA) * 100;
    const abs = Math.abs(pct);
    const formatted =
      abs >= 1000
        ? `${(abs / 1000).toFixed(1)}K`
        : abs >= 100
          ? Math.round(abs).toString()
          : abs.toFixed(1);
    if (pct > 0) return `↑ ${formatted}%`;
    if (pct < 0) return `↓ ${formatted}%`;
    return "0%";
  };

  const getDeltaColor = (valA: number, valB: number) => {
    if (valB > valA) return "text-emerald-600 dark:text-emerald-400";
    if (valB < valA) return "text-rose-600 dark:text-rose-400";
    return "text-gray-400 dark:text-[#6B7280]";
  };

  const gridCols =
    "grid grid-cols-[minmax(88px,1.25fr)_minmax(56px,1fr)_minmax(56px,1fr)_minmax(62px,0.95fr)] gap-x-2 px-3 items-center";

  const renderRow = (
    label: string,
    title: string,
    icon: React.ReactNode,
    valA: number,
    valB: number,
    rowIndex: number,
    isRate: boolean = false
  ) => {
    const maxVal = Math.max(valA, valB);
    const widthA = maxVal > 0 ? `${(valA / maxVal) * 100}%` : "0%";
    const widthB = maxVal > 0 ? `${(valB / maxVal) * 100}%` : "0%";

    const formattedA = isRate ? formatRate(valA) : formatNumber(valA);
    const formattedB = isRate ? formatRate(valB) : formatNumber(valB);
    const delta = calculateDelta(valA, valB);
    const deltaColor = getDeltaColor(valA, valB);

    const rowBg =
      rowIndex % 2 !== 0 ? "bg-gray-50 dark:bg-white/[0.02]" : "bg-transparent";

    return (
      <div
        className={`${gridCols} py-2.5 border-b border-gray-100 dark:border-white/5 last:border-0 hover:bg-gray-100 dark:hover:bg-white/[0.04] transition-colors duration-150 ${rowBg}`}
      >
        <div
          title={title}
          className="flex items-center gap-1.5 min-w-0 text-xs text-gray-600 dark:text-white/70"
        >
          <span className="shrink-0">{icon}</span>
          <span className="truncate">{label}</span>
        </div>

        <div className="min-w-0">
          <div className="text-xs font-mono font-medium tabular-nums text-gray-900 dark:text-[#F9FAFB] truncate">
            {formattedA}
          </div>
          <div className="w-full bg-gray-100 dark:bg-white/[0.05] h-1 rounded-full mt-1 overflow-hidden">
            <div
              className="bg-[#7C3AED] h-full rounded-full transition-all duration-500"
              style={{ width: widthA }}
            />
          </div>
        </div>

        <div className="min-w-0">
          <div className="text-xs font-mono font-medium tabular-nums text-gray-900 dark:text-[#F9FAFB] truncate">
            {formattedB}
          </div>
          <div className="w-full bg-gray-100 dark:bg-white/[0.05] h-1 rounded-full mt-1 overflow-hidden">
            <div
              className="bg-[#06b6d4] h-full rounded-full transition-all duration-500"
              style={{ width: widthB }}
            />
          </div>
        </div>

        <div
          title={`Video B vs Video A: ${delta}`}
          className={`text-[11px] font-mono font-semibold tabular-nums text-right whitespace-nowrap ${deltaColor}`}
        >
          {delta}
        </div>
      </div>
    );
  };

  return (
    <div className="w-full bg-white dark:bg-[#12121c] border border-gray-200 dark:border-white/8 rounded-xl overflow-hidden select-none shadow-sm dark:shadow-none">
      <div
        className={`${gridCols} py-2.5 border-b border-gray-200 dark:border-white/8 text-[10px] font-mono uppercase tracking-wider text-gray-500 dark:text-[#6B7280]`}
      >
        <div className="truncate">Metric</div>
        <div className="flex items-center gap-1 min-w-0">
          <span className="w-1.5 h-1.5 rounded-full bg-[#7C3AED] shrink-0" />
          <span className="truncate">Vid A</span>
        </div>
        <div className="flex items-center gap-1 min-w-0">
          <span className="w-1.5 h-1.5 rounded-full bg-[#06b6d4] shrink-0" />
          <span className="truncate">Vid B</span>
        </div>
        <div className="text-right">Delta</div>
      </div>

      {renderRow(
        "Views",
        "Total Views",
        <Eye className="w-3.5 h-3.5 text-gray-400 dark:text-[#6B7280]" />,
        videoA.views,
        videoB.views,
        0
      )}
      {renderRow(
        "Likes",
        "Total Likes",
        <ThumbsUp className="w-3.5 h-3.5 text-gray-400 dark:text-[#6B7280]" />,
        videoA.likes,
        videoB.likes,
        1
      )}
      {renderRow(
        "Comments",
        "Total Comments",
        <MessageCircle className="w-3.5 h-3.5 text-gray-400 dark:text-[#6B7280]" />,
        videoA.comments,
        videoB.comments,
        2
      )}
      {renderRow(
        "Eng. Rate",
        "Engagement Rate",
        <TrendingUp className="w-3.5 h-3.5 text-gray-400 dark:text-[#6B7280]" />,
        videoA.engagementRate,
        videoB.engagementRate,
        3,
        true
      )}
    </div>
  );
}
