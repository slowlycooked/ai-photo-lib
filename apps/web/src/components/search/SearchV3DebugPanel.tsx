import { useState } from "react";
import type { ReactNode } from "react";
import type { SearchDebugPayload, SearchV3DebugTrace } from "@/api/types";

function asTrace(payload: SearchDebugPayload): SearchV3DebugTrace {
  return payload as unknown as SearchV3DebugTrace;
}

function show(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="rounded border border-amber-300/50 bg-white/60 dark:bg-black/20 px-2 py-1 text-[10px] space-y-0.5">
      <div className="font-semibold text-[11px]">{title}</div>
      {children}
    </div>
  );
}

function Line({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <span className="opacity-70">{label}:</span> {children}
    </div>
  );
}

function CountList({ data }: { data: Record<string, unknown> | undefined }) {
  const entries = Object.entries(data ?? {}).filter(([, value]) => value !== null && value !== undefined);
  if (entries.length === 0) return <>—</>;
  return <>{entries.map(([key, value]) => `${key}=${show(value)}`).join("  ")}</>;
}

function Latency({ latency }: { latency: Record<string, number> }) {
  const entries = Object.entries(latency ?? {}).sort((a, b) => b[1] - a[1]);
  const total = Math.max(1, latency?.total ?? 0);
  return (
    <div className="space-y-0.5">
      {entries.map(([stage, ms]) => (
        <div key={stage} className="flex items-center gap-2">
          <span className="w-28 truncate opacity-70">{stage}</span>
          <span className="w-14 tabular-nums text-right">{ms} ms</span>
          <span className="h-1.5 rounded-sm bg-amber-400/70" style={{ width: `${Math.max(2, (ms / total) * 100)}%` }} />
        </div>
      ))}
    </div>
  );
}

const STATUS_COLORS: Record<string, string> = {
  matched: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200",
  contradicted: "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-200",
  uncertain: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-200",
  unknown: "bg-stone-200 text-stone-700 dark:bg-stone-800 dark:text-stone-300",
};

function EvidenceSample({ sample }: { sample: NonNullable<SearchV3DebugTrace["evidence_sample"]> }) {
  return (
    <div className="space-y-1">
      <div className="opacity-70">前 {sample.length} 张候选的条件级证据</div>
      {sample.map((row) => (
        <div key={row.photo_id} className="flex flex-wrap items-center gap-1">
          <span className="font-medium">#{row.photo_id}</span>
          <span className="opacity-70">{row.group}</span>
          {Object.entries(row.evidence ?? {}).map(([conditionId, evidence]) => (
            <span
              key={conditionId}
              className={`rounded-sm px-1 ${STATUS_COLORS[evidence.status] ?? ""}`}
              title={`${conditionId}: ${evidence.status} (${evidence.score}) ${evidence.reason ?? ""}`}
            >
              {conditionId}:{evidence.status}
            </span>
          ))}
        </div>
      ))}
    </div>
  );
}

function Compare({ compare }: { compare: NonNullable<SearchV3DebugTrace["compare"]> }) {
  return (
    <div className="flex flex-wrap gap-x-6 gap-y-0.5">
      <span><span className="opacity-70">当前引擎:</span> {compare.selected}</span>
      <span><span className="opacity-70">前 10 重合:</span> {compare.overlap_at_10}</span>
      <span><span className="opacity-70">V2 总数:</span> {compare.v2.total}</span>
      <span><span className="opacity-70">V3 完整:</span> {show(compare.v3.matched_count)}</span>
      <span><span className="opacity-70">V3 部分:</span> {show(compare.v3.partial_match_count)}</span>
      <span className="w-full opacity-70">V2 top: {compare.v2.top_ids.join(", ") || "—"}</span>
      <span className="w-full opacity-70">V3 top: {compare.v3.top_ids.join(", ") || "—"}</span>
    </div>
  );
}

/** Debug trace of the compositional engine (plan → grounding → execution →
 * evaluation → latency). It never shows data beyond a bounded evidence sample. */
export function SearchV3DebugPanel({ payload }: { payload: SearchDebugPayload }) {
  const trace = asTrace(payload);
  const [copyStatus, setCopyStatus] = useState<"idle" | "copied" | "error">("idle");
  const retrieval = trace.retrieval ?? {};
  const evaluation = trace.evaluation ?? {};
  const execution = trace.execution_plan ?? {};
  const conditions = Array.isArray(trace.query_plan?.conditions) ? trace.query_plan.conditions : [];

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(trace, null, 2));
      setCopyStatus("copied");
    } catch {
      setCopyStatus("error");
    } finally {
      setTimeout(() => setCopyStatus("idle"), 1600);
    }
  }

  return (
    <div
      className="relative rounded-md border border-amber-400/50 bg-amber-50 dark:bg-amber-950/30 p-3 text-[11px] font-mono space-y-1.5 text-amber-900 dark:text-amber-200"
      data-testid="search-v3-debug"
    >
      <button
        type="button"
        className="absolute right-3 top-3 rounded border border-amber-400/70 bg-white/80 px-2 py-0.5 text-[10px] leading-none hover:bg-white dark:bg-black/20 dark:hover:bg-black/30"
        onClick={handleCopy}
      >
        {copyStatus === "copied" ? "已复制" : copyStatus === "error" ? "复制失败" : "复制全部"}
      </button>
      <div className="font-semibold text-xs mb-1.5 pr-20">🔍 Search Debug · V3</div>
      <div className="flex flex-wrap gap-x-4 gap-y-0.5">
        <span><span className="opacity-60">状态:</span> {trace.search_status}</span>
        <span><span className="opacity-60">trace:</span> {trace.trace_id}</span>
        <span><span className="opacity-60">总耗时:</span> {show(trace.latency_ms?.total)} ms</span>
        <span><span className="opacity-60">完整匹配计数精确:</span> {String(trace.counts_exact)}</span>
      </div>

      <Block title="🧭 Planner">
        <Line label="model">{show(trace.planner?.model)}</Line>
        <Line label="route">{show(trace.planner?.route_profile_name ?? trace.planner?.route_used)}</Line>
        <Line label="prompt">{show(trace.planner?.prompt_version)} / {show(trace.planner?.preset)}</Line>
        <Line label="调用 / 修复">{show(trace.planner?.invocation_count)} / {show(trace.planner?.repair_count)}</Line>
        <Line label="cache_hit">{show(trace.planner?.cache_hit)}</Line>
        <Line label="latency">{show(trace.planner?.latency_ms)} ms</Line>
        <Line label="tokens">{show(trace.planner?.prompt_tokens)} → {show(trace.planner?.completion_tokens)}</Line>
        <Line label="reason">{show(trace.planner?.reason)}</Line>
      </Block>

      <Block title="📋 查询计划">
        <Line label="逻辑">{show(trace.query_plan?.expression_text)}</Line>
        {conditions.map((item, index) => {
          const condition = (item ?? {}) as Record<string, unknown>;
          return (
            <div key={String(condition.id ?? index)}>
              <span className="opacity-70">{show(condition.id)}:</span> {show(condition.kind)}
              {condition.facet ? `/${String(condition.facet)}` : ""}
              {" "}
              {show(condition.concept ?? condition.reference ?? condition.text ?? condition.field ?? condition.predicate)}
            </div>
          );
        })}
      </Block>

      <Block title="🧷 绑定 (Grounding)">
        {(trace.grounding ?? []).map((item) => (
          <div key={String(item.condition_id)}>
            <span className="opacity-70">{String(item.condition_id)}:</span> {String(item.grounding_status)}
            {item.reason ? <span className="opacity-70"> ({String(item.reason)})</span> : null}
          </div>
        ))}
      </Block>

      <Block title="⚙ 执行计划">
        <Line label="SQL 硬约束范围">{(execution.strict_scope as string[] | undefined)?.join(", ") || "—"}</Line>
        <CountList data={execution.not_pushed as Record<string, unknown> | undefined} />
      </Block>

      <Block title="🔎 检索">
        <Line label="范围">{show(retrieval.scope_applied)}{retrieval.scope_size != null ? ` (${show(retrieval.scope_size)} 张)` : ""}</Line>
        <Line label="每条件语义候选"><CountList data={retrieval.semantic_candidates_by_condition as Record<string, unknown> | undefined} /></Line>
        <Line label="元数据 / 人物 / 文字候选">{show(retrieval.metadata_candidates)} / {show(retrieval.people_candidates)} / {show(retrieval.lexical_candidates)}</Line>
        <Line label="合并 / 求值">{show(retrieval.merged_candidates)} / {show(retrieval.rescored_candidates)}</Line>
        <Line label="预算">{show(retrieval.candidate_budget)}（top_k {show(retrieval.retriever_top_k)}）</Line>
        <Line label="截断 / 预算用尽">{show(retrieval.truncated)} / {show(retrieval.budget_exhausted)}</Line>
        <Line label="精确求值">{show(retrieval.exact_evaluation)}</Line>
        <Line label="嵌入">{show(retrieval.embedding_model)} ({show(retrieval.embedded_texts)} 条文本)</Line>
      </Block>

      <Block title="✅ 求值">
        <Line label="完整 / 部分 / 排除">{show(evaluation.matched)} / {show(evaluation.partial_match)} / {show(evaluation.excluded)}</Line>
        <Line label="未知条件"><CountList data={evaluation.unknown_conditions as Record<string, unknown> | undefined} /></Line>
        <Line label="排除原因"><CountList data={evaluation.excluded_reasons as Record<string, unknown> | undefined} /></Line>
      </Block>

      <Block title="⏱ 耗时">
        <Latency latency={trace.latency_ms ?? {}} />
      </Block>

      {trace.reranking ? (
        <Block title="🔁 复核 (Reranker)">
          <CountList data={trace.reranking} />
        </Block>
      ) : null}

      {trace.compare ? (
        <Block title="⚖ V2 / V3 对比">
          <Compare compare={trace.compare} />
        </Block>
      ) : null}

      {trace.evidence_sample ? (
        <Block title="🧾 证据样本">
          <EvidenceSample sample={trace.evidence_sample} />
        </Block>
      ) : null}

      {(trace.warnings ?? []).length > 0 && (
        <div className="text-red-600 dark:text-red-400 space-y-0.5">
          {trace.warnings.map((warning) => (
            <div key={warning}>⚠ {warning}</div>
          ))}
        </div>
      )}

      {(trace.settings_notes ?? []).length > 0 && (
        <div className="opacity-70 space-y-0.5">
          {trace.settings_notes?.map((note) => (
            <div key={note}>设置：{note}</div>
          ))}
        </div>
      )}
    </div>
  );
}
