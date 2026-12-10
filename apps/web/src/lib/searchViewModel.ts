/**
 * View-model of the desktop search page.
 *
 * Everything here is pure: it turns a search response into the groups,
 * status sentences and the condition explanation the page shows. A V2
 * response carries none of the Search Engine V3 fields, so every function
 * degrades to the single-list presentation; the V3 fields and their meaning
 * follow the API contract (`search_version`, `match_group`, `interpretation`).
 */
import type {
  SearchResponse,
  SearchResultItem,
  SearchV3Condition,
  SearchV3Interpretation,
} from "@/api/types";

// ─── Result groups ───────────────────────────────────────────────────────────

export type ResultGroupKey = "matched" | "partial_match" | "candidates";

export interface ResultGroup {
  key: ResultGroupKey;
  title: string;
  /** One quiet line under the title. */
  hint?: string;
  items: SearchResultItem[];
  /** Count the server reports for this group, when it reports one. */
  count: number | null;
  /** Whether that count is a precise count of the whole library. */
  countExact: boolean;
}

/**
 * "完整匹配" first, then "可能相关"; each group holds only the photos the
 * server put in it. An empty list means a plain single list (V2, tag filter).
 */
export function buildResultGroups(
  response: SearchResponse | undefined,
  items: SearchResultItem[],
): ResultGroup[] {
  if (!response || response.search_version !== "v3") {
    return [];
  }
  // A degraded search cannot confirm a full match, so it only shows the
  // candidates the server returned and their state.
  if (response.search_status === "degraded") {
    return [
      {
        key: "candidates",
        title: "候选照片",
        hint: "简化搜索：只展示返回的候选及其状态，不给出完整匹配结论",
        items,
        count: null,
        countExact: false,
      },
    ];
  }
  const matched = items.filter((item) => item.match_group !== "partial_match");
  const partial = items.filter((item) => item.match_group === "partial_match");
  const groups: ResultGroup[] = [];
  if (matched.length > 0) {
    groups.push({
      key: "matched",
      title: "完整匹配",
      items: matched,
      count: response.matched_count ?? null,
      countExact: response.counts_exact !== false,
    });
  }
  if (partial.length > 0) {
    groups.push({
      key: "partial_match",
      title: "可能相关",
      hint: matched.length > 0 ? "部分条件无法确认" : undefined,
      items: partial,
      count: response.partial_match_count ?? null,
      countExact: response.partial_count_exact === true,
    });
  }
  return groups;
}

// ─── Status and counts ───────────────────────────────────────────────────────

export interface SearchStatusModel {
  tone: "neutral" | "notice";
  /** The main sentence: what the search found or why it is limited. */
  message: string;
  /** Count precision and loading progress. */
  detail?: string;
}

export const DEGRADED_NOTICE = "当前为简化搜索，部分条件无法验证";
export const NO_FULL_MATCH_NOTICE = "本次搜索未找到满足全部条件的照片";
export const TRUNCATED_EMPTY_NOTICE = "已检索范围内暂无结果";
export const PLAIN_EMPTY_NOTICE = "本次搜索没有找到匹配的照片";

function count(value: number): string {
  return value.toLocaleString();
}

/** Status sentence and count precision of a finished search. */
export function describeSearchStatus(
  response: SearchResponse | undefined,
  loadedCount: number,
): SearchStatusModel {
  if (!response) {
    return { tone: "neutral", message: "" };
  }

  if (response.search_version === "v3") {
    const matched = response.matched_count ?? 0;
    const partial = response.partial_match_count ?? 0;
    const inexact = response.counts_exact === false;
    const progress = `已加载 ${count(loadedCount)} 张`;

    if (response.search_status === "degraded") {
      return { tone: "notice", message: DEGRADED_NOTICE, detail: progress };
    }
    if (matched > 0) {
      const message =
        partial > 0
          ? `完整匹配 ${count(matched)} 张，可能相关 ${count(partial)} 张`
          : `完整匹配 ${count(matched)} 张`;
      return {
        tone: "neutral",
        message,
        detail: inexact
          ? `结果来自已检索的范围，不是全库精确计数；${progress}`
          : progress,
      };
    }
    if (partial > 0) {
      return {
        tone: "notice",
        message: `${NO_FULL_MATCH_NOTICE}，可能相关 ${count(partial)} 张`,
        detail: progress,
      };
    }
    return {
      tone: "notice",
      message: inexact ? TRUNCATED_EMPTY_NOTICE : PLAIN_EMPTY_NOTICE,
    };
  }

  const message = `共找到 ${count(response.total)} 张照片`;
  return {
    tone: "neutral",
    message,
    detail: loadedCount < response.total ? `已加载 ${count(loadedCount)} 张` : undefined,
  };
}

/** Sentence for the empty state; `null` when there is something to show. */
export function describeEmptyResult(response: SearchResponse | undefined): string | null {
  if (!response || response.search_version !== "v3") {
    return PLAIN_EMPTY_NOTICE;
  }
  if (response.search_status === "degraded") {
    return "简化搜索没有返回候选照片";
  }
  return response.counts_exact === false ? TRUNCATED_EMPTY_NOTICE : PLAIN_EMPTY_NOTICE;
}

// ─── Condition explanation ───────────────────────────────────────────────────

export type ConditionState = "confirmed" | "pending" | "unknown";

export const CONDITION_STATE_LABELS: Record<ConditionState, string> = {
  confirmed: "已确认",
  pending: "待确认",
  unknown: "无法确认",
};

const KIND_LABELS: Record<string, string> = {
  metadata: "参数",
  entity: "实体",
  semantic: "画面",
  text: "文字",
  relation: "关系",
};

/**
 * Plan expression node, in the shape the search engine evaluates:
 * `{ op: "and" | "or", children }`, `{ op: "not", child }`, `{ ref }`.
 */
export type SearchConditionNode =
  | { op: "ref"; ref: string }
  | { op: "not"; child: SearchConditionNode }
  | { op: "and" | "or"; children: SearchConditionNode[] };

export interface ExplainedCondition {
  id: string;
  text: string;
  kind: string;
  kindLabel: string;
  state: ConditionState;
}

export type ExplanationNode =
  | { type: "condition"; id: string }
  | { type: "all" | "any"; children: ExplanationNode[] }
  | { type: "exclude"; child: ExplanationNode };

export interface UnboundCondition {
  conditionId: string;
  entityType: string;
  reference: string;
  code: string;
  message: string;
  /** The fix is to bind an identity on the People page. */
  needsIdentityBinding: boolean;
}

export interface SearchExplanation {
  byId: Record<string, ExplainedCondition>;
  /** Necessary conditions, with "同时满足 / 任一满足 / 排除" and nesting kept. */
  tree: ExplanationNode | null;
  /** "最好…" conditions: they only affect ranking. */
  preferences: ExplainedCondition[];
  /** Conditions that could not be bound to library data. */
  unbound: UnboundCondition[];
}

/** UI copy for a condition the API could not bind; the API only sends a code. */
export function unboundMessage(code: string, reference: string, entityType: string): string {
  switch (code) {
    case "self_person_not_configured":
      return "还没有把「我」对应到人物身份。";
    case "no_named_person":
      return `图库里没有名为「${reference}」的已命名人物。`;
    case "ambiguous_person_name":
      return `「${reference}」对应多个人物，无法确定是哪一位。`;
    case "no_library_location_evidence":
      return `图库里还没有标记为「${reference}」的地点。`;
    case "no_database":
      return "暂时无法核对图库数据。";
    default:
      return entityType === "place"
        ? `地点「${reference}」尚未核实。`
        : `「${reference}」未能对应到图库里的数据。`;
  }
}

export function conditionState(status: string | undefined): ConditionState {
  switch (status) {
    case "resolved":
    case "not_applicable":
      return "confirmed";
    case "ambiguous":
    case "unverified":
    case "unresolved":
      return "pending";
    default:
      return "unknown";
  }
}

export function kindLabel(kind: string | undefined): string {
  return (kind && KIND_LABELS[kind]) || kind || "";
}

function nodeParts(node: unknown): { op: string; ref: string | null; child: unknown; children: unknown[] | null } {
  if (!node || typeof node !== "object") {
    return { op: "", ref: null, child: null, children: null };
  }
  const record = node as Record<string, unknown>;
  let op = String(record.op || "").toLowerCase();
  const ref = record.ref;
  if (!op && (typeof ref === "string" || typeof ref === "number")) {
    op = "ref";
  }
  const children = Array.isArray(record.children) ? record.children : null;
  return { op, ref: op === "ref" ? String(ref) : null, child: record.child, children };
}

/** Shape a structured plan expression into `SearchConditionNode`; `null` when it is not one. */
export function readConditionNode(value: unknown): SearchConditionNode | null {
  const { op, ref, child, children } = nodeParts(value);
  if (op === "ref" && ref != null) {
    return { op: "ref", ref };
  }
  if (op === "not") {
    const inner = readConditionNode(child);
    return inner ? { op: "not", child: inner } : null;
  }
  if (op === "and" || op === "or") {
    const nodes = (children ?? []).map(readConditionNode).filter((item): item is SearchConditionNode => item != null);
    return nodes.length > 0 ? { op, children: nodes } : null;
  }
  return null;
}

/**
 * Parse the engine's compact rendering of the plan (`(c1 AND c2) OR NOT (c3)`).
 * Returns `null` for anything that does not follow that grammar, so free text
 * from another server version falls back to the flat explanation.
 */
export function parseConditionExpression(text: string): SearchConditionNode | null {
  const tokens = text.match(/\(|\)|[^\s()]+/g) ?? [];
  if (tokens.length === 0) {
    return null;
  }
  let position = 0;

  function parseOr(): SearchConditionNode | null {
    let node = parseAnd();
    if (!node) {
      return null;
    }
    while (tokens[position] === "OR") {
      position += 1;
      const right = parseAnd();
      if (!right) {
        return null;
      }
      node = { op: "or", children: [node, right] };
    }
    return node;
  }

  // `and` binds tighter than `or`, as in the engine's own rendering.
  function parseAnd(): SearchConditionNode | null {
    let node = parseUnary();
    if (!node) {
      return null;
    }
    while (tokens[position] === "AND") {
      position += 1;
      const right = parseUnary();
      if (!right) {
        return null;
      }
      node = { op: "and", children: [node, right] };
    }
    return node;
  }

  function parseUnary(): SearchConditionNode | null {
    const token = tokens[position];
    if (token === undefined) {
      return null;
    }
    if (token === "NOT") {
      position += 1;
      const inner = parseParenthesized();
      return inner ? { op: "not", child: inner } : null;
    }
    if (token === "(") {
      return parseParenthesized();
    }
    position += 1;
    if (token === "AND" || token === "OR") {
      return null;
    }
    return { op: "ref", ref: token };
  }

  function parseParenthesized(): SearchConditionNode | null {
    if (tokens[position] !== "(") {
      return null;
    }
    position += 1;
    const inner = parseOr();
    if (!inner || tokens[position] !== ")") {
      return null;
    }
    position += 1;
    return inner;
  }

  // A group starts with "(", a negation with "NOT", a bare leaf with neither.
  const node = tokens[0] === "(" ? parseParenthesized() : parseUnary();
  return node && position === tokens.length ? node : null;
}

function flatTree(interpretation: SearchV3Interpretation): SearchConditionNode {
  const positive: SearchConditionNode[] = [];
  const negative: SearchConditionNode[] = [];
  for (const condition of interpretation.conditions) {
    if (condition.requirement === "excluded") {
      negative.push({ op: "not", child: { op: "ref", ref: condition.id } });
    } else if (condition.requirement === "required") {
      positive.push({ op: "ref", ref: condition.id });
    }
  }
  const parts = [...positive, ...negative];
  if (parts.length === 0) {
    return { op: "and", children: [] };
  }
  return parts.length === 1 ? parts[0] : { op: "and", children: parts };
}

function toExplanation(
  node: SearchConditionNode,
  flip: boolean,
): ExplanationNode {
  if (node.op === "ref") {
    return flip ? { type: "exclude", child: { type: "condition", id: node.ref } } : { type: "condition", id: node.ref };
  }
  if (node.op === "not") {
    return toExplanation(node.child, !flip);
  }
  const type: ExplanationNode["type"] =
    node.op === "and" ? (flip ? "any" : "all") : flip ? "all" : "any";
  const children: ExplanationNode[] = [];
  for (const child of node.children) {
    // A negated group negates each member (NOT (a AND b) = NOT a OR NOT b).
    const converted = toExplanation(child, flip);
    // A nested group of the same kind adds nothing: (a AND (b AND c)) is one list.
    if (converted.type === type) {
      children.push(...(converted as { children: ExplanationNode[] }).children);
    } else {
      children.push(converted);
    }
  }
  if (children.length === 1) {
    return children[0];
  }
  return { type, children };
}

/**
 * The explanation of one search: conditions with their state, the necessary
 * conditions as a tree, preferences apart, and what could not be bound.
 * `null` when the response carries no interpretation (V2).
 */
export function buildSearchExplanation(
  interpretation: SearchV3Interpretation | null | undefined,
): SearchExplanation | null {
  if (!interpretation || !Array.isArray(interpretation.conditions)) {
    return null;
  }

  const byId: Record<string, ExplainedCondition> = {};
  for (const condition of interpretation.conditions) {
    byId[condition.id] = {
      id: condition.id,
      text: condition.text || condition.source_text || condition.id,
      kind: condition.kind,
      kindLabel: kindLabel(condition.kind),
      state: conditionState(condition.grounding_status),
    };
  }

  const known = new Set(interpretation.conditions.map((condition) => condition.id));
  const references = (node: SearchConditionNode): string[] =>
    node.op === "ref" ? [node.ref] : node.op === "not" ? references(node.child) : node.children.flatMap(references);
  const isUsable = (node: SearchConditionNode | null): node is SearchConditionNode =>
    node != null && references(node).every((ref) => known.has(ref));

  const parsed =
    readConditionNode((interpretation as { expression?: unknown }).expression) ??
    parseConditionExpression(String(interpretation.logic ?? ""));
  const source = isUsable(parsed) ? parsed : flatTree(interpretation);
  const tree = toExplanation(source, false);

  return {
    byId,
    tree: hasCondition(tree) ? tree : null,
    preferences: interpretation.conditions
      .filter((condition) => condition.requirement === "preference")
      .map((condition) => byId[condition.id]),
    unbound: (interpretation.unbound ?? []).map((item) => ({
      conditionId: item.condition_id,
      entityType: item.entity_type,
      reference: item.reference,
      code: item.code,
      message: unboundMessage(item.code, item.reference, item.entity_type),
      needsIdentityBinding: [
        "self_person_not_configured",
        "no_named_person",
        "ambiguous_person_name",
      ].includes(item.code),
    })),
  };
}

function hasCondition(node: ExplanationNode): boolean {
  if (node.type === "condition") {
    return true;
  }
  if (node.type === "exclude") {
    return hasCondition(node.child);
  }
  return node.children.some(hasCondition);
}

// ─── Why one photo matches ───────────────────────────────────────────────────

export type EvidenceVerdict = "matched" | "pending" | "conflict";

export const EVIDENCE_VERDICT_LABELS: Record<EvidenceVerdict, string> = {
  matched: "已确认",
  pending: "待确认",
  conflict: "不满足",
};

const SOURCE_TYPE_LABELS: Record<string, string> = {
  scene_tags: "场景标签",
  activity_tags: "活动标签",
  object_tags: "物体标签",
  scenes: "画面识别 · 场景",
  objects: "画面识别 · 物体",
  activities: "画面识别 · 活动",
  "objects.attributes": "画面识别 · 外观",
  caption: "Caption",
  ocr_text: "画面文字",
  text_embedding: "语义相似",
  legacy_composite_embedding: "语义相似（旧向量）",
  object_person_binding: "人物与对象绑定",
  metadata: "照片信息",
  exif: "EXIF",
  face_detections: "人脸检测",
  person_assignment: "人物身份",
};

export interface EvidenceSourceView {
  label: string;
  value?: string;
}

export interface EvidenceRow {
  id: string;
  text: string;
  kindLabel: string;
  verdict: EvidenceVerdict;
  sources: EvidenceSourceView[];
}

function readEvidenceSources(item: SearchResultItem, conditionId: string): EvidenceSourceView[] {
  const evidence = item.evidence?.[conditionId];
  if (!evidence || typeof evidence !== "object") {
    return [];
  }
  const sources = (evidence as { sources?: unknown }).sources;
  if (!Array.isArray(sources)) {
    return [];
  }
  const views: EvidenceSourceView[] = [];
  for (const source of sources) {
    if (!source || typeof source !== "object") {
      continue;
    }
    const type = String((source as { type?: unknown }).type ?? "");
    const value = (source as { value?: unknown }).value;
    views.push({
      label: SOURCE_TYPE_LABELS[type] || type || "来源",
      value: value == null ? undefined : String(value),
    });
  }
  return views;
}

/**
 * Condition-level evidence of one photo: what was checked, the verdict and
 * where the evidence comes from. `null` when the response has no
 * condition-level data for this photo.
 */
export function buildPhotoEvidence(
  item: SearchResultItem,
  explanation: SearchExplanation | null,
): EvidenceRow[] | null {
  const conditions = item.conditions;
  const labels = new Map((item.matched_conditions ?? []).map((label) => [label.id, label]));
  const hasConditionData = Boolean(conditions) || labels.size > 0;
  if (!hasConditionData) {
    return null;
  }

  const textOf = (id: string): { text: string; kindLabel: string } => {
    const label = labels.get(id);
    const explained = explanation?.byId[id];
    return {
      text: label?.text ?? explained?.text ?? id,
      kindLabel: kindLabel(label?.kind ?? explained?.kind),
    };
  };

  const rows: EvidenceRow[] = [];
  const order = explanation ? Object.keys(explanation.byId) : [];
  const push = (id: string, verdict: EvidenceVerdict) => {
    const { text, kindLabel: kind } = textOf(id);
    rows.push({ id, text, kindLabel: kind, verdict, sources: readEvidenceSources(item, id) });
  };

  const rank = (id: string) => {
    const index = order.indexOf(id);
    return index === -1 ? Number.MAX_SAFE_INTEGER : index;
  };
  const matched = [...(conditions?.matched ?? [])].sort((a, b) => rank(a) - rank(b));
  const unknown = [...(conditions?.unknown ?? [])].sort((a, b) => rank(a) - rank(b));
  const conflict = [...(conditions?.conflict ?? [])].sort((a, b) => rank(a) - rank(b));
  // Matched first, then what is still unconfirmed, then what speaks against.
  for (const id of matched) push(id, "matched");
  for (const id of unknown) push(id, "pending");
  for (const id of conflict) push(id, "conflict");
  if (rows.length === 0) {
    for (const label of labels.values()) push(label.id, "matched");
  }
  return rows;
}
