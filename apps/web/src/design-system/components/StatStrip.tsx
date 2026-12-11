import type { StatusTone } from "./StatusBadge";

const VALUE_CLASS: Record<StatusTone, string> = {
  success: "text-success",
  warning: "text-warning",
  danger: "text-danger",
  info: "text-info",
  neutral: "text-ink",
};

interface StatStripItem {
  label: string;
  value: string | number;
  tone?: StatusTone;
}

interface StatStripProps {
  items: StatStripItem[];
  ariaLabel?: string;
}

export function StatStrip({ items, ariaLabel }: StatStripProps) {
  if (items.length === 0) return null;
  return (
    <div
      className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-hairline bg-canvas px-3 py-2"
      role="group"
      aria-label={ariaLabel}
    >
      {items.map((item) => (
        <span key={item.label} className="flex items-baseline gap-1.5 text-caption-md text-mute">
          {item.label}
          <strong className={["text-body-sm font-semibold tabular-nums", VALUE_CLASS[item.tone ?? "neutral"]].join(" ")}>
            {typeof item.value === "number" ? item.value.toLocaleString() : item.value}
          </strong>
        </span>
      ))}
    </div>
  );
}
