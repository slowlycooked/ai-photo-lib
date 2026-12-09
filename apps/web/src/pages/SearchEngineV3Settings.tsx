import { useEffect, useState } from "react";

interface Props {
  /** Current ``search_quality_settings`` of the project (locally edited copy). */
  quality: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
}

interface FieldSpec {
  key: string;
  label: string;
  hint?: string;
  step: number;
}

/** Basic settings every project manager may want to change. */
const ADVANCED_FIELDS: FieldSpec[] = [
  { key: "candidate_budget", label: "候选预算 candidate_budget", hint: "一次搜索最多逐条求值的照片数", step: 100 },
  { key: "retriever_top_k", label: "每条件召回量 retriever_top_k", step: 5 },
  { key: "match_similarity", label: "判定成立的相似度 match_similarity", step: 0.01 },
  { key: "uncertain_similarity", label: "不确定下限 uncertain_similarity", step: 0.01 },
  { key: "partial_min_leaf_coverage", label: "部分匹配最低覆盖 partial_min_leaf_coverage", hint: "已满足的必要条件占比", step: 0.05 },
  { key: "reranker_top_k", label: "复核候选数 reranker_top_k", step: 1 },
  { key: "result_cache_ttl_seconds", label: "结果缓存 (秒)", step: 60 },
  { key: "embedding_cache_ttl_seconds", label: "查询向量缓存 (秒)", step: 300 },
];

const RERANKER_OPTIONS: { value: string; label: string }[] = [
  { value: "none", label: "关闭" },
  { value: "llm_text_verifier", label: "文本模型复核关系条件（实验）" },
];

function NumberField({ spec, value, onCommit }: { spec: FieldSpec; value: unknown; onCommit: (value: number) => void }) {
  const [text, setText] = useState(value == null ? "" : String(value));
  useEffect(() => {
    setText(value == null ? "" : String(value));
  }, [value]);
  return (
    <label className="flex flex-col gap-1 text-xs">
      <span className="text-gray-600">{spec.label}</span>
      <input
        type="number"
        step={spec.step}
        className="border rounded px-2 py-1 text-xs"
        value={text}
        placeholder="默认"
        onChange={(e) => {
          setText(e.target.value);
          const parsed = parseFloat(e.target.value);
          if (Number.isFinite(parsed)) onCommit(parsed);
        }}
      />
      {spec.hint ? <span className="text-[11px] text-gray-400">{spec.hint}</span> : null}
    </label>
  );
}

/** Search engine selection and the advanced parameters of the V3 engine. The
 * values are stored in ``search_quality_settings`` next to each other. */
export function SearchEngineV3Settings({ quality, onChange }: Props) {
  const version = typeof quality.search_engine_version === "string" ? quality.search_engine_version : "v2";
  const raw = quality.search_v3;
  const v3 = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const reranker = typeof v3.reranker_mode === "string" ? v3.reranker_mode : "none";

  function setV3(key: string, value: unknown) {
    onChange({ ...quality, search_v3: { ...v3, [key]: value } });
  }

  return (
    <div className="space-y-3" data-testid="search-engine-settings">
      <label className="flex flex-col gap-1 text-xs">
        <span className="text-gray-600">搜索引擎 search_engine_version</span>
        <select
          className="border rounded px-2 py-1 text-xs"
          value={version}
          onChange={(e) => onChange({ ...quality, search_engine_version: e.target.value })}
        >
          <option value="v2">V2 — 规则增强的混合搜索（默认）</option>
          <option value="v3">V3 — LLM 组合式语义搜索（实验）</option>
        </select>
        <span className="text-[11px] text-gray-400">
          V3 由模型把查询拆成条件并逐条验证；未达发布门槛前只建议在小范围试用，随时可切回 V2。
        </span>
      </label>

      {version === "v3" && (
        <details className="rounded border border-hairline bg-surface-soft px-3 py-2">
          <summary className="cursor-pointer text-xs font-medium text-gray-700">高级参数</summary>
          <div className="mt-3 grid grid-cols-2 gap-4">
            <label className="flex flex-col gap-1 text-xs">
              <span className="text-gray-600">结果复核 reranker_mode</span>
              <select
                className="border rounded px-2 py-1 text-xs"
                value={reranker}
                onChange={(e) => setV3("reranker_mode", e.target.value)}
              >
                {RERANKER_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
              <span className="text-[11px] text-gray-400">只复核证据不足的关系条件，不覆盖已有的事实证据。</span>
            </label>
            {ADVANCED_FIELDS.map((spec) => (
              <NumberField key={spec.key} spec={spec} value={v3[spec.key]} onCommit={(value) => setV3(spec.key, value)} />
            ))}
          </div>
          <p className="mt-2 text-[11px] text-gray-400">留空使用默认值；超出合法范围的数值会自动收敛，并在搜索 Debug 里说明。</p>
        </details>
      )}
    </div>
  );
}
