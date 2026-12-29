import type { PanelMessage } from "@/components/ChatPanel";
import { formatDuration, formatRate } from "./format";
import type { VideoMetadata } from "./types";

interface ExportReportParams {
  videoA: VideoMetadata;
  videoB: VideoMetadata;
  messages: PanelMessage[];
}

function escapeCell(value: string): string {
  return value.replace(/\|/g, "\\|").replace(/\r?\n/g, " ");
}

function formatDelta(valA: number, valB: number): string {
  if (valA === 0) {
    return valB === 0 ? "0%" : "+∞%";
  }
  const pct = ((valB - valA) / valA) * 100;
  if (pct === 0) return "0%";
  const abs = Math.abs(pct);
  const formatted =
    abs >= 1000
      ? `${(abs / 1000).toFixed(1)}K`
      : abs >= 100
        ? Math.round(abs).toString()
        : abs.toFixed(1);
  return `${pct > 0 ? "+" : "-"}${formatted}%`;
}

function linkifyCitations(
  content: string,
  videoAId: string,
  videoBId: string
): string {
  return content.replace(
    /\[([AB]):(\d+):(\d{1,2})(?::(\d{1,2}))?\]/g,
    (_raw, label: "A" | "B", p1: string, p2: string, p3?: string) => {
      const totalSeconds =
        p3 !== undefined
          ? parseInt(p1, 10) * 3600 + parseInt(p2, 10) * 60 + parseInt(p3, 10)
          : parseInt(p1, 10) * 60 + parseInt(p2, 10);
      const videoId = label === "A" ? videoAId : videoBId;
      const display =
        p3 !== undefined
          ? `${label}:${p1}:${p2.padStart(2, "0")}:${p3.padStart(2, "0")}`
          : `${label}:${p1}:${p2.padStart(2, "0")}`;
      return `[${display}](https://www.youtube.com/watch?v=${videoId}&t=${totalSeconds}s)`;
    }
  );
}

/** Build a standalone GFM Markdown report for an analyzed video pair and chat log. */
export function buildMarkdownReport({
  videoA,
  videoB,
  messages,
}: ExportReportParams): string {
  const generatedAt = new Date().toISOString();
  const urlA = `https://www.youtube.com/watch?v=${videoA.video_id}`;
  const urlB = `https://www.youtube.com/watch?v=${videoB.video_id}`;

  const subA =
    videoA.follower_count != null ? videoA.follower_count.toLocaleString() : "—";
  const subB =
    videoB.follower_count != null ? videoB.follower_count.toLocaleString() : "—";
  const subDelta =
    videoA.follower_count != null && videoB.follower_count != null
      ? formatDelta(videoA.follower_count, videoB.follower_count)
      : "—";
  const durDelta =
    videoA.duration_seconds != null && videoB.duration_seconds != null
      ? formatDelta(videoA.duration_seconds, videoB.duration_seconds)
      : "—";

  const lines: string[] = [
    "# CreatorJoy Analysis Report",
    "",
    `Generated: ${generatedAt}`,
    "",
    `- **Video A:** [${escapeCell(videoA.title)}](${urlA}) (${escapeCell(videoA.channel_name)})`,
    `- **Video B:** [${escapeCell(videoB.title)}](${urlB}) (${escapeCell(videoB.channel_name)})`,
    "",
    "## Video Metadata & Metrics Comparison",
    "",
    "| Metric | Video A | Video B | Delta (B vs A) |",
    "| --- | --- | --- | --- |",
    `| Title | ${escapeCell(videoA.title)} | ${escapeCell(videoB.title)} | — |`,
    `| Channel | ${escapeCell(videoA.channel_name)} | ${escapeCell(videoB.channel_name)} | — |`,
    `| Views | ${videoA.view_count.toLocaleString()} | ${videoB.view_count.toLocaleString()} | ${formatDelta(videoA.view_count, videoB.view_count)} |`,
    `| Likes | ${videoA.like_count.toLocaleString()} | ${videoB.like_count.toLocaleString()} | ${formatDelta(videoA.like_count, videoB.like_count)} |`,
    `| Comments | ${videoA.comment_count.toLocaleString()} | ${videoB.comment_count.toLocaleString()} | ${formatDelta(videoA.comment_count, videoB.comment_count)} |`,
    `| Subscribers | ${subA} | ${subB} | ${subDelta} |`,
    `| Engagement Rate | ${formatRate(videoA.engagement_rate)} | ${formatRate(videoB.engagement_rate)} | ${formatDelta(videoA.engagement_rate, videoB.engagement_rate)} |`,
    `| Duration | ${formatDuration(videoA.duration_seconds)} | ${formatDuration(videoB.duration_seconds)} | ${durDelta} |`,
    "",
    "## AI Analysis Q&A",
    "",
  ];

  const completedMessages = messages.filter(
    (m) => m.content.trim().length > 0 && !m.isStreaming
  );

  if (completedMessages.length === 0) {
    lines.push("*No completed Q&A turns recorded for this session.*");
  } else {
    completedMessages.forEach((msg) => {
      if (msg.role === "user") {
        lines.push(`### Question (${msg.timestamp})`, "", msg.content.trim(), "");
      } else {
        const body = linkifyCitations(
          msg.content.trim(),
          videoA.video_id,
          videoB.video_id
        );
        lines.push(`### Analysis (${msg.timestamp})`, "", body, "");

        const metaParts: string[] = [];
        if (msg.query_class) {
          metaParts.push(`query_class: \`${msg.query_class}\``);
        }
        if (msg.retrieval_mode) {
          metaParts.push(`retrieval_mode: \`${msg.retrieval_mode}\``);
        }
        if (msg.grounding && msg.grounding.total_citations > 0) {
          metaParts.push(
            `grounding: ${msg.grounding.verified_citations}/${msg.grounding.total_citations} verified`
          );
        }
        if (metaParts.length > 0) {
          lines.push(`*${metaParts.join(" · ")}*`, "");
        }
      }
    });
  }

  return lines.join("\n");
}

/** Trigger a browser download of the Markdown report for the current video pair. */
export function downloadMarkdownReport(params: ExportReportParams): void {
  const markdown = buildMarkdownReport(params);
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `creatorjoy-report-${params.videoA.video_id}-vs-${params.videoB.video_id}.md`;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}
