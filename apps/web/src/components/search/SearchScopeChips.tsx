import { X } from "lucide-react";

export interface ScopeChip {
  key: string;
  label: string;
  /** When set, the chip can be removed from the search. */
  onRemove?: () => void;
}

/**
 * The scope of a search in one line: the current project and every user
 * filter that is applied, each removable by pointer or keyboard.
 */
export function SearchScopeChips({ chips }: { chips: ScopeChip[] }) {
  if (chips.length === 0) return null;
  return (
    <ul className="flex min-w-0 flex-wrap items-center gap-1.5" aria-label="搜索范围">
      {chips.map((chip) => (
        <li
          key={chip.key}
          className="inline-flex max-w-full items-center gap-1 rounded-full bg-secondary-bg py-0.5 pl-2.5 text-caption-md font-medium text-ink"
        >
          <span className="min-w-0 truncate">{chip.label}</span>
          {chip.onRemove ? (
            <button
              type="button"
              onClick={chip.onRemove}
              aria-label={`移除筛选：${chip.label}`}
              className="inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded-full text-mute transition-colors hover:bg-secondary-pressed hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
            >
              <X className="h-3 w-3" aria-hidden="true" />
            </button>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
