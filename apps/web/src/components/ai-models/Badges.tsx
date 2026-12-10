import type { ReactNode } from "react";
import { aiModelSourceLabel } from "@/lib/aiModelCopy";

type Tone = "ok" | "muted" | "accent" | "warn" | "danger";

const TONE_CLASSES: Record<Tone, string> = {
  ok: "bg-success/10 text-success",
  muted: "bg-secondary-bg text-mute",
  accent: "bg-accent-tint text-accent",
  warn: "bg-warning/10 text-warning",
  danger: "bg-danger/10 text-danger",
};

function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span
      className={[
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-caption-sm font-medium",
        TONE_CLASSES[tone],
      ].join(" ")}
    >
      {children}
    </span>
  );
}

/** 配置已读取 / 未配置 / 暂无数据 / 读取失败 */
export function ReadStatusBadge({ status, label }: { status: string; label: string }) {
  const tone: Tone = status === "configured" ? "ok" : status === "error" ? "danger" : "muted";
  return <Badge tone={tone}>{label || status}</Badge>;
}

/**
 * 项目覆盖 / 系统默认 / 回退配置. The plain default stays quiet; a value the
 * project set itself is the data highlight; a fallback in effect is a notice.
 */
export function SourceBadge({ source, label }: { source?: string | null; label?: string | null }) {
  const tone: Tone =
    source === "fallback" ? "warn" : source === "project_override" ? "accent" : "muted";
  return <Badge tone={tone}>{aiModelSourceLabel(source, label)}</Badge>;
}
