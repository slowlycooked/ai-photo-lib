import { useId, useState } from "react";
import { ChevronDown } from "lucide-react";
import type { EvidenceRow } from "@/lib/searchViewModel";
import { EVIDENCE_VERDICT_LABELS } from "@/lib/searchViewModel";

const VERDICT_CLASS: Record<EvidenceRow["verdict"], string> = {
  matched: "bg-success/10 text-success",
  pending: "bg-warning/10 text-warning",
  conflict: "bg-danger/10 text-danger",
};

/**
 * "匹配依据" of one photo: the conditions of the current query, the verdict
 * the server gave for each, and where the evidence comes from. Shown only
 * with what the server returned — no condition-level data means the section
 * says so.
 */
export function SearchMatchEvidence({
  rows,
  matchedTags,
}: {
  rows: EvidenceRow[] | null;
  matchedTags: string[];
}) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const titleId = useId();

  return (
    <section aria-labelledby={titleId}>
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        aria-controls={panelId}
        className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-sm text-body-sm font-semibold text-ink transition-colors hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
      >
        <span id={titleId}>匹配依据</span>
        <ChevronDown
          className={`h-4 w-4 transition-transform motion-reduce:transition-none ${open ? "rotate-180" : ""}`}
          aria-hidden="true"
        />
      </button>

      {open ? (
        <div id={panelId} className="mt-2 space-y-2">
          {rows ? (
            <ul className="space-y-2">
              {rows.map((row) => (
                <li key={row.id} className="min-w-0">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    {row.kindLabel ? <span className="text-caption-md text-ash">{row.kindLabel}</span> : null}
                    <span className="min-w-0 text-body-sm text-ink [overflow-wrap:anywhere]">{row.text}</span>
                    <span
                      className={`rounded-full px-2 py-px text-[11px] font-medium ${VERDICT_CLASS[row.verdict]}`}
                    >
                      {EVIDENCE_VERDICT_LABELS[row.verdict]}
                    </span>
                  </div>
                  {row.sources.length > 0 ? (
                    <p className="mt-0.5 text-caption-sm text-mute [overflow-wrap:anywhere]">
                      来源：
                      {row.sources
                        .map((source) => (source.value ? `${source.label}「${source.value}」` : source.label))
                        .join("、")}
                    </p>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <div className="space-y-2">
              <p className="text-body-sm text-mute">暂无匹配依据</p>
              {matchedTags.length > 0 ? (
                <p className="text-caption-sm text-mute [overflow-wrap:anywhere]">
                  相关线索（未按条件核对）：{matchedTags.join("、")}
                </p>
              ) : null}
            </div>
          )}
        </div>
      ) : null}
    </section>
  );
}
