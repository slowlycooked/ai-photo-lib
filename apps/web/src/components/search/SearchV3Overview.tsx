import { AlertTriangle, Info } from "lucide-react";
import type { SearchResponse, SearchV3Condition } from "@/api/types";

const KIND_LABELS: Record<string, string> = {
  metadata: "参数",
  entity: "实体",
  semantic: "画面",
  text: "文字",
  relation: "关系",
};

/**
 * UI copy for a condition that could not be bound to library data. The API
 * only sends a reason code; the sentence is written here.
 */
export function unboundMessage(code: string, reference: string, entityType: string): string {
  switch (code) {
    case "self_person_not_configured":
      return "尚未配置“我”对应的人物身份。";
    case "no_named_person":
      return `图库里没有名为“${reference}”的已命名人物。`;
    case "ambiguous_person_name":
      return `“${reference}”对应多个人物，无法确定是哪一位。`;
    case "no_library_location_evidence":
      return `图库里还没有标记为“${reference}”的地点。`;
    case "no_database":
      return "暂时无法核对图库数据。";
    default:
      return entityType === "place"
        ? `地点“${reference}”尚未核实。`
        : `“${reference}”未能对应到图库里的数据。`;
  }
}

function ConditionChip({ condition }: { condition: SearchV3Condition }) {
  const unbound =
    condition.grounding_status !== "resolved" &&
    condition.grounding_status !== "not_applicable" &&
    Boolean(condition.code);
  const excluded = condition.requirement === "excluded";
  const preference = condition.requirement === "preference";
  const classes = unbound
    ? "border-amber-400/70 bg-amber-50 text-amber-900 dark:bg-amber-950/30 dark:text-amber-200"
    : excluded
      ? "border-hairline bg-surface-soft text-mute line-through"
      : "border-hairline bg-surface-card text-ink";
  return (
    <span
      className={`inline-flex items-center h-7 px-2.5 rounded-sm border text-caption-md ${classes}`}
      title={condition.source_text || condition.text}
      data-testid="v3-condition-chip"
      data-requirement={condition.requirement}
      data-unbound={unbound ? "true" : "false"}
    >
      <span className="opacity-60 mr-1.5">{KIND_LABELS[condition.kind] ?? condition.kind}</span>
      {preference ? <span className="opacity-60 mr-1">最好</span> : null}
      {excluded ? <span className="opacity-60 mr-1">不含</span> : null}
      <span className="max-w-[240px] truncate">{condition.text}</span>
      {unbound ? <AlertTriangle className="w-3 h-3 ml-1.5" /> : null}
    </span>
  );
}

interface Props {
  /** First page of the search response; carries the V3 summary fields. */
  response: SearchResponse | undefined;
}

/** Query interpretation, binding problems, degradation warnings and group
 * counts of a V3 search. Renders nothing for V2 responses. */
export function SearchV3Overview({ response }: Props) {
  if (!response || response.search_version !== "v3") {
    return null;
  }
  const interpretation = response.interpretation;
  const matched = response.matched_count ?? 0;
  const partial = response.partial_match_count ?? 0;
  const warnings = response.warnings ?? [];
  const degraded = response.search_status === "degraded";

  return (
    <div className="space-y-3" data-testid="search-v3-overview">
      {interpretation && interpretation.conditions.length > 0 && (
        <div className="flex flex-wrap items-center gap-2" aria-label="查询理解">
          <span className="text-caption-md text-ash">理解：</span>
          {interpretation.conditions.map((condition) => (
            <ConditionChip key={condition.id} condition={condition} />
          ))}
        </div>
      )}

      {interpretation && interpretation.unbound.map((item) => (
        <p
          key={item.condition_id}
          className="flex items-center gap-1.5 text-caption-md text-amber-700 dark:text-amber-300"
          role="status"
        >
          <AlertTriangle className="w-3.5 h-3.5 flex-shrink-0" />
          {unboundMessage(item.code, item.reference, item.entity_type)}
        </p>
      ))}

      {degraded && (
        <p className="flex items-center gap-1.5 text-caption-md text-amber-700 dark:text-amber-300" role="status">
          <AlertTriangle className="w-3.5 h-3.5 flex-shrink-0" />
          查询未能完整理解，以下结果按关键词近似查找。
        </p>
      )}

      {matched === 0 && partial > 0 && (
        <p className="text-body-sm text-ink" role="status">
          未找到满足全部条件的照片，以下照片可能相关。
        </p>
      )}

      {matched + partial > 0 && response.counts_exact === false && (
        <p className="flex items-center gap-1.5 text-caption-md text-mute">
          <Info className="w-3.5 h-3.5 flex-shrink-0" />
          结果来自有限的候选范围，数量不是全库精确计数。
        </p>
      )}

      {warnings.length > 0 && (
        <details className="text-caption-md text-mute">
          <summary className="cursor-pointer">提示（{warnings.length}）</summary>
          <ul className="mt-1 list-disc pl-5 space-y-0.5">
            {warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
