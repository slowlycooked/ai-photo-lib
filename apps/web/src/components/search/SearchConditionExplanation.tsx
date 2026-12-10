import { useId } from "react";
import { ChevronDown, PencilLine } from "lucide-react";
import { Link } from "react-router-dom";
import type {
  ExplainedCondition,
  ExplanationNode,
  SearchExplanation,
} from "@/lib/searchViewModel";
import { CONDITION_STATE_LABELS } from "@/lib/searchViewModel";

export interface ConditionExplanationProps {
  explanation: SearchExplanation;
  projectId: number | null;
  /** Puts the cursor back in the search box. */
  onEditQuery: () => void;
}

const STATE_CLASS: Record<ExplainedCondition["state"], string> = {
  confirmed: "bg-success/10 text-success",
  pending: "bg-warning/10 text-warning",
  unknown: "bg-secondary-bg text-mute",
};

function ConditionChip({ condition }: { condition: ExplainedCondition }) {
  return (
    <span className="inline-flex max-w-full flex-wrap items-center gap-1.5 rounded-sm border border-hairline bg-canvas px-2 py-1 text-caption-md text-ink">
      {condition.kindLabel ? <span className="text-ash">{condition.kindLabel}</span> : null}
      <span className="min-w-0 [overflow-wrap:anywhere]">{condition.text}</span>
      <span className={`rounded-full px-1.5 py-px text-[11px] font-medium ${STATE_CLASS[condition.state]}`}>
        {CONDITION_STATE_LABELS[condition.state]}
      </span>
    </span>
  );
}

function NodeView({
  node,
  byId,
  depth,
}: {
  node: ExplanationNode;
  byId: Record<string, ExplainedCondition>;
  depth: number;
}) {
  if (node.type === "condition") {
    const condition = byId[node.id];
    return condition ? <ConditionChip condition={condition} /> : <span>{node.id}</span>;
  }

  if (node.type === "exclude") {
    return (
      <span className="inline-flex max-w-full flex-wrap items-center gap-1.5">
        <span className="text-caption-md font-medium text-ink">排除</span>
        <NodeView node={node.child} byId={byId} depth={depth} />
      </span>
    );
  }

  const label = node.type === "all" ? "同时满足" : "任一满足";
  return (
    <div
      className={[
        "flex min-w-0 flex-wrap items-start gap-x-2 gap-y-1.5",
        depth > 0 ? "rounded-sm border-l-2 border-stone pl-2" : "",
      ].join(" ")}
    >
      <span className="text-caption-md font-medium text-ink">{label}</span>
      <ul className="flex min-w-0 flex-wrap items-center gap-1.5">
        {node.children.map((child, index) => (
          <li key={index} className="min-w-0">
            <NodeView node={child} byId={byId} depth={depth + 1} />
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The "条件解释" switch of the status row. */
export function ConditionExplanationToggle({
  open,
  onToggle,
  panelId,
  problemCount,
}: {
  open: boolean;
  onToggle: () => void;
  panelId: string;
  problemCount: number;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      aria-controls={panelId}
      className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-sm border border-hairline px-2.5 text-caption-md font-medium text-ink transition-colors hover:bg-secondary-bg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
    >
      条件解释
      {problemCount > 0 ? (
        <span className="rounded-full bg-warning/10 px-1.5 text-[11px] font-semibold text-warning">
          {problemCount} 项待处理
        </span>
      ) : null}
      <ChevronDown
        className={`h-4 w-4 transition-transform motion-reduce:transition-none ${open ? "rotate-180" : ""}`}
        aria-hidden="true"
      />
    </button>
  );
}

/**
 * What the search understood, in words: the necessary conditions with
 * 同时满足 / 任一满足 / 排除 and their nesting, preferences apart, and the
 * problems that keep a condition from being checked.
 */
export function ConditionExplanationPanel({
  explanation,
  projectId,
  onEditQuery,
}: ConditionExplanationProps) {
  return (
    <div className="space-y-3 rounded-md border border-hairline bg-surface-soft/70 p-4">
      {explanation.unbound.length > 0 ? (
        <ul className="space-y-1.5">
          {explanation.unbound.map((item) => (
            <li
              key={`${item.conditionId}:${item.code}`}
              className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption-md text-warning"
            >
              <span className="min-w-0 [overflow-wrap:anywhere]">{item.message}</span>
              {item.needsIdentityBinding && projectId != null ? (
                <Link
                  to={`/projects/${projectId}/people`}
                  className="font-medium text-accent underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
                >
                  去人物页绑定身份
                </Link>
              ) : null}
              <button
                type="button"
                onClick={onEditQuery}
                className="inline-flex cursor-pointer items-center gap-1 font-medium text-accent underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
              >
                <PencilLine className="h-3 w-3" aria-hidden="true" />
                修改查询
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      {explanation.tree ? (
        <NodeView node={explanation.tree} byId={explanation.byId} depth={0} />
      ) : (
        <p className="text-caption-md text-mute">这次搜索没有必须全部满足的条件。</p>
      )}

      {explanation.preferences.length > 0 ? (
        <div className="flex flex-wrap items-start gap-x-2 gap-y-1.5">
          <span className="text-caption-md font-medium text-ink">偏好</span>
          <ul className="flex min-w-0 flex-wrap items-center gap-1.5">
            {explanation.preferences.map((condition) => (
              <li key={condition.id} className="min-w-0">
                <ConditionChip condition={condition} />
              </li>
            ))}
          </ul>
          <span className="text-caption-sm text-ash">只影响排序，不决定照片是否匹配</span>
        </div>
      ) : null}

      <p className="text-caption-sm text-ash">
        已确认、待确认、无法确认由服务端按图库里的数据返回。
      </p>
    </div>
  );
}
