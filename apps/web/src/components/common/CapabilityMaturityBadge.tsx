import type { CapabilityMaturityItem } from "@/lib/capabilityMaturity";

function badgeClass(level: CapabilityMaturityItem["level"]): string {
  if (level === "stable") {
    return "bg-success/10 border-success/30 text-success";
  }
  if (level === "experimental") {
    return "bg-warning/10 border-warning/30 text-warning";
  }
  return "bg-accent/10 border-accent/30 text-accent";
}

export function CapabilityMaturityBadge({
  item,
  compact = false,
}: {
  item: CapabilityMaturityItem;
  compact?: boolean;
}) {
  return (
    <span
      className={[
        "inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold",
        badgeClass(item.level),
      ].join(" ")}
      title={item.hint}
      aria-label={`${item.capability} 成熟度：${item.levelLabel}。${item.hint}`}
    >
      {compact ? item.levelLabel : `${item.capability} · ${item.levelLabel}`}
    </span>
  );
}
