import type { LucideIcon } from "lucide-react";

export interface SegmentedOption<TValue extends string> {
  value: TValue;
  label: string;
  icon?: LucideIcon;
}

interface SegmentedControlProps<TValue extends string> {
  options: SegmentedOption<TValue>[];
  value: TValue;
  onChange: (value: TValue) => void;
  ariaLabel: string;
  /** 紧凑模式只显示图标（仍保留 aria-label） */
  compact?: boolean;
}

export function SegmentedControl<TValue extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  compact = false,
}: SegmentedControlProps<TValue>) {
  return (
    <div className="flex items-center rounded-md border border-hairline p-0.5" role="radiogroup" aria-label={ariaLabel}>
      {options.map((option) => {
        const active = option.value === value;
        const Icon = option.icon;
        return (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={active}
            title={option.label}
            aria-label={option.label}
            onClick={() => onChange(option.value)}
            className={[
              "inline-flex items-center justify-center gap-1 rounded-sm font-medium transition-colors",
              compact ? "h-7 w-7" : "h-7 px-2.5 text-caption-sm",
              active ? "bg-secondary-bg text-ink" : "text-mute hover:text-ink hover:bg-secondary-bg/60",
            ].join(" ")}
          >
            {Icon && <Icon className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />}
            {!compact && option.label}
          </button>
        );
      })}
    </div>
  );
}
