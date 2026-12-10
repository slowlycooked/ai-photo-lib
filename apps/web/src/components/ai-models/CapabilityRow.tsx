import { useId } from "react";
import { AlertTriangle, ChevronDown } from "lucide-react";
import type { AICapabilitySnapshot, AIModelParameter } from "@/api";
import { aiModelSourceLabel, formatParameterValue, safeParameters } from "@/lib/aiModelCopy";
import { CopyButton } from "./CopyButton";
import { ReadStatusBadge, SourceBadge } from "./Badges";

interface CapabilityRowProps {
  capability: AICapabilitySnapshot;
  expanded: boolean;
  onToggle: () => void;
  /** Receives the row element, e.g. to scroll a deep-linked capability into view. */
  nodeRef?: (node: HTMLLIElement | null) => void;
}

function ParameterValue({ parameter }: { parameter: AIModelParameter }) {
  if (parameter.value === null) {
    return <span className="text-mute">{formatParameterValue(parameter)}</span>;
  }
  return (
    <>
      <span className="font-mono tabular-nums [overflow-wrap:anywhere]">
        {formatParameterValue(parameter)}
      </span>
      {parameter.unit ? <span className="ml-1 text-mute">{parameter.unit}</span> : null}
    </>
  );
}

/** Read-only parameter table of one capability. */
function ParameterTable({ capability }: { capability: AICapabilitySnapshot }) {
  const parameters = safeParameters(capability);
  return (
    <div className="overflow-x-auto rounded-md border border-hairline">
      <table className="w-full min-w-[520px] border-collapse text-left">
        <caption className="sr-only">{capability.label}的参数</caption>
        <thead className="bg-secondary-bg text-caption-sm font-medium text-mute">
          <tr>
            <th scope="col" className="px-3 py-2">参数</th>
            <th scope="col" className="px-3 py-2">值</th>
            <th scope="col" className="px-3 py-2">来源</th>
            <th scope="col" className="px-3 py-2">说明</th>
          </tr>
        </thead>
        <tbody className="text-body-sm">
          {parameters.map((parameter) => (
            <tr key={parameter.key} className="border-t border-hairline align-top">
              <th scope="row" className="whitespace-nowrap px-3 py-2 font-medium text-ink">
                {parameter.label}
              </th>
              <td className="min-w-[160px] px-3 py-2 text-ink">
                <ParameterValue parameter={parameter} />
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-mute">
                {parameter.source ? aiModelSourceLabel(parameter.source) : "—"}
              </td>
              <td className="min-w-[180px] px-3 py-2 text-caption-sm text-mute [overflow-wrap:anywhere]">
                {parameter.detail ?? parameter.missing_reason ?? ""}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * One capability of the overview: the model in effect, where it comes from,
 * and — on request — its parameters. Read-only by construction.
 */
export function CapabilityRow({ capability, expanded, onToggle, nodeRef }: CapabilityRowProps) {
  const titleId = useId();
  const panelId = useId();
  const hasParameters = safeParameters(capability).length > 0;

  return (
    <li ref={nodeRef} className="px-4 py-4 sm:px-5">
      <div className="flex flex-wrap items-start gap-x-5 gap-y-3">
        <div className="flex min-w-[132px] shrink-0 flex-wrap items-center gap-2">
          <h3 id={titleId} className="text-body-md font-semibold text-ink">
            {capability.label}
          </h3>
          <ReadStatusBadge status={capability.status} label={capability.status_label} />
        </div>

        <div className="min-w-0 flex-1 basis-[280px]">
          {capability.model_id ? (
            <div className="flex min-w-0 items-start gap-2">
              <code className="min-w-0 font-mono text-body-sm font-medium text-ink [overflow-wrap:anywhere]">
                {capability.model_id}
              </code>
              <CopyButton
                label={`复制${capability.label}的模型 ID`}
                text={capability.model_id}
              />
            </div>
          ) : (
            <p className="text-body-sm text-mute">
              {capability.status === "error" ? "未能读取模型" : "没有生效的模型"}
            </p>
          )}

          {capability.source ? (
            <p className="mt-1.5 flex flex-wrap items-center gap-1.5 text-caption-sm text-mute">
              <span>来源</span>
              <SourceBadge source={capability.source} label={capability.source_label} />
              {capability.source_detail ? (
                <span className="min-w-0 [overflow-wrap:anywhere]">{capability.source_detail}</span>
              ) : null}
            </p>
          ) : null}
        </div>

        {hasParameters ? (
          <button
            type="button"
            onClick={onToggle}
            aria-expanded={expanded}
            aria-controls={panelId}
            className={[
              "inline-flex h-9 shrink-0 cursor-pointer items-center gap-1.5 rounded-sm border border-hairline",
              "px-3 text-caption-md font-medium text-ink transition-colors hover:bg-secondary-bg",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer",
            ].join(" ")}
          >
            {expanded ? "收起参数" : "查看参数"}
            <ChevronDown
              className={`h-4 w-4 transition-transform motion-reduce:transition-none ${expanded ? "rotate-180" : ""}`}
              aria-hidden="true"
            />
          </button>
        ) : null}
      </div>

      {capability.issues.length > 0 ? (
        <ul className="mt-3 space-y-1">
          {capability.issues.map((issue) => (
            <li key={issue.code} className="flex items-start gap-1.5 text-caption-sm text-warning">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{issue.message}</span>
            </li>
          ))}
        </ul>
      ) : null}

      {capability.notes.length > 0 ? (
        <ul className="mt-2 space-y-0.5 text-caption-sm text-mute">
          {capability.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      ) : null}

      <div
        id={panelId}
        role="region"
        aria-labelledby={titleId}
        hidden={!expanded}
        className="mt-4"
      >
        <ParameterTable capability={capability} />
      </div>
    </li>
  );
}
