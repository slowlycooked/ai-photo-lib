import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Check, Loader2, Play, RotateCcw, Save, Sparkles } from "lucide-react";
import {
  api,
  type QueryPlannerTestResponse,
  type ProjectQueryPlannerSettings,
  type ProjectQueryPlannerSettingsUpdate,
} from "@/api";
import { ConfigTestResult } from "@/components/settings/ConfigTestResult";

interface Props {
  projectId: number;
}

export default function ProjectQueryPlannerSettingsPanel({ projectId }: Props) {
  const queryClient = useQueryClient();

  const { data: settings, isLoading, error } = useQuery({
    queryKey: ["project-query-planner-settings", projectId],
    queryFn: () => api.projectSettings.getQueryPlanner(projectId),
  });
  const { data: aiProfiles } = useQuery({
    queryKey: ["ai-service-profiles"],
    queryFn: api.admin.listAIProfiles,
    staleTime: 30_000,
  });
  const { data: effectiveSettings } = useQuery({
    queryKey: ["project-effective-settings", projectId],
    queryFn: () => api.projectSettings.effective(projectId),
  });
  const plannerProfiles = (aiProfiles?.items ?? []).filter((profile) => profile.capability === "query_planner");

  const [form, setForm] = useState<Partial<ProjectQueryPlannerSettingsUpdate>>({});
  const [saved, setSaved] = useState(false);
  const [testQuery, setTestQuery] = useState("动物");
  const [testResult, setTestResult] = useState<QueryPlannerTestResponse | null>(null);

  const effective = { ...(settings ?? {}), ...form } as ProjectQueryPlannerSettings;

  // What a search will actually use. It differs from the row above when the
  // project follows the system planner route or is bound to an AI service.
  const plannerEffective = effectiveSettings?.ai?.query_planner ?? {};
  const routeValue = (key: string) => {
    const setting = plannerEffective[key];
    return setting ? String(setting.value ?? "") : "";
  };
  const routeProfileName = routeValue("profile_name");
  const routeSource = routeValue("route_source");
  const usesOwnConfig = settings?.ai_service_profile_id == null && routeSource === "project_custom";
  const effectiveModelName = routeValue("model_name") || (effective.model_name ?? "");
  const effectiveEndpointUrl = routeValue("endpoint_url") || (effective.endpoint_url ?? "");
  const effectiveProvider = routeValue("provider") || (effective.provider ?? "");
  const routeExplanation = (() => {
    if (!effectiveSettings) return "";
    switch (routeSource) {
      case "system_route":
        return `跟随系统路由「${routeProfileName || "未命名"}」。在 系统设置 → AI 服务 切换路由会立即影响本项目。`;
      case "project_profile":
        return `使用本项目指定的 AI 服务「${routeProfileName || "未命名"}」，不跟随系统路由。`;
      case "project_custom":
        return "本项目使用自己配置的 Planner，不跟随系统路由。点「重置」可回到系统路由。";
      default:
        return "未设置系统路由，使用全局默认 Planner。";
    }
  })();

  const updateMutation = useMutation({
    mutationFn: (body: ProjectQueryPlannerSettingsUpdate) =>
      api.projectSettings.updateQueryPlanner(projectId, body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project-query-planner-settings", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project-effective-settings", projectId] });
      setForm({});
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    },
  });

  const resetMutation = useMutation({
    mutationFn: () => api.projectSettings.resetQueryPlanner(projectId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project-query-planner-settings", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project-effective-settings", projectId] });
      setForm({});
    },
  });

  const testMutation = useMutation({
    mutationFn: (query: string) => api.projectSettings.testQueryPlanner(projectId, query),
    onSuccess: (result) => {
      setTestResult(result);
    },
  });

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 text-gray-500 p-4">
        <Loader2 className="animate-spin w-4 h-4" />
        <span>加载 Query Planner 设置...</span>
      </div>
    );
  }

  if (error || !settings) {
    return (
      <div className="flex items-center gap-2 text-red-500 p-4">
        <AlertCircle className="w-4 h-4" />
        <span>加载 Query Planner 设置失败</span>
      </div>
    );
  }

  function setField<K extends keyof ProjectQueryPlannerSettingsUpdate>(
    key: K,
    value: ProjectQueryPlannerSettingsUpdate[K],
  ) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  function handleSave() {
    if (Object.keys(form).length > 0) {
      updateMutation.mutate(form);
    }
  }

  const plannerDebug = (testResult?.planner_debug ?? {}) as Record<string, unknown>;
  const usedFallback = Boolean(plannerDebug.used_fallback);
  const fallbackReason =
    typeof plannerDebug.fallback_reason === "string" ? plannerDebug.fallback_reason : "";
  const plannerError =
    typeof plannerDebug.error === "string" ? plannerDebug.error : null;
  const latencyMs =
    typeof plannerDebug.latency_ms === "number" ? plannerDebug.latency_ms : null;
  const modelName =
    typeof plannerDebug.model === "string" ? plannerDebug.model : null;
  const rawOutput = plannerDebug.raw_output ?? plannerDebug.raw_output_preview ?? null;

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-gray-600" />
          <h3 className="font-medium text-gray-800">Query Planner 设置</h3>
        </div>
        <div className="flex gap-2">
          <button
            className="flex items-center gap-1 text-xs text-gray-500 border rounded px-2 py-1 hover:bg-gray-50"
            onClick={() => resetMutation.mutate()}
            disabled={resetMutation.isPending}
          >
            {resetMutation.isPending ? (
              <Loader2 className="w-3 h-3 animate-spin" />
            ) : (
              <RotateCcw className="w-3 h-3" />
            )}
            重置
          </button>
          <button
            className="flex items-center gap-1 text-xs text-white bg-blue-600 rounded px-2 py-1 hover:bg-blue-700 disabled:opacity-50"
            onClick={handleSave}
            disabled={updateMutation.isPending || Object.keys(form).length === 0}
          >
            {updateMutation.isPending ? (
              <Loader2 className="w-3 h-3 animate-spin" />
            ) : saved ? (
              <Check className="w-3 h-3" />
            ) : (
              <Save className="w-3 h-3" />
            )}
            {saved ? "已保存" : "保存"}
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-4 gap-2">
        <div className="md:col-span-4 rounded border border-hairline bg-surface-soft px-3 py-2">
          <p className="text-caption-sm text-mute mb-1">Planner 路由</p>
          <select
            value={effective.ai_service_profile_id ?? ""}
            onChange={(e) =>
              setField("ai_service_profile_id", e.target.value ? Number(e.target.value) : null)
            }
            className="w-full rounded-md border border-hairline bg-surface-card px-3 py-1.5 text-body-sm"
          >
            <option value="">
              {usesOwnConfig
                ? "使用项目内 Planner 配置（不跟随系统路由）"
                : `跟随系统路由（当前：${routeProfileName || "未设置"}）`}
            </option>
            {plannerProfiles.map((profile) => (
              <option key={profile.id} value={profile.id}>
                固定使用 {profile.name} · {profile.model_name}
              </option>
            ))}
          </select>
          {routeExplanation && <p className="mt-1.5 text-caption-sm text-mute">{routeExplanation}</p>}
        </div>
        <div className="rounded border border-hairline bg-surface-soft px-3 py-2">
          <p className="text-caption-sm text-mute">Enabled</p>
          <p className="text-body-sm text-ink">{effective.enabled ? "Yes" : "No"}</p>
        </div>
        <div className="rounded border border-hairline bg-surface-soft px-3 py-2">
          <p className="text-caption-sm text-mute">Provider</p>
          <p className="text-body-sm text-ink break-all">{effectiveProvider || "-"}</p>
        </div>
        <div className="rounded border border-hairline bg-surface-soft px-3 py-2">
          <p className="text-caption-sm text-mute">Model</p>
          <p className="text-body-sm text-ink break-all">{effectiveModelName || "-"}</p>
        </div>
        <div className="rounded border border-hairline bg-surface-soft px-3 py-2">
          <p className="text-caption-sm text-mute">Fallback Mode</p>
          <p className="text-body-sm text-ink break-all">{effective.fallback_mode ?? "-"}</p>
        </div>
      </div>

      <section className="space-y-3">
        <label className="flex items-center gap-2 text-sm cursor-pointer">
          <input
            type="checkbox"
            checked={effective.enabled ?? false}
            onChange={(e) => setField("enabled", e.target.checked)}
          />
          <span className="text-gray-700">启用 LLM Query Planner（LLM-first）</span>
        </label>
      </section>

      {effective.enabled && <section className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {!usesOwnConfig && (
          <p className="md:col-span-2 rounded border border-hairline bg-surface-soft px-3 py-2 text-caption-sm text-mute">
            下面的连接字段（Provider / Model / Endpoint）只在本项目使用自己的 Planner 配置时生效；修改并保存后，本项目不再跟随系统路由。
          </p>
        )}
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-gray-600">Provider</span>
          <input
            className="border rounded px-2 py-1"
            value={effective.provider ?? ""}
            onChange={(e) => setField("provider", e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-gray-600">Model Name</span>
          <input
            className="border rounded px-2 py-1"
            value={effective.model_name ?? ""}
            onChange={(e) => setField("model_name", e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs md:col-span-2">
          <span className="text-gray-600">Endpoint URL</span>
          <input
            className="border rounded px-2 py-1"
            value={effective.endpoint_url ?? ""}
            onChange={(e) => setField("endpoint_url", e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-gray-600">Temperature</span>
          <input
            type="number"
            min="0"
            max="2"
            step="0.1"
            className="border rounded px-2 py-1"
            value={effective.temperature ?? 0}
            onChange={(e) => setField("temperature", parseFloat(e.target.value) || 0)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-gray-600">Top P</span>
          <input
            type="number"
            min="0"
            max="1"
            step="0.1"
            className="border rounded px-2 py-1"
            value={effective.top_p ?? 0.8}
            onChange={(e) => setField("top_p", parseFloat(e.target.value) || 0.8)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-gray-600">Max Tokens</span>
          <input
            type="number"
            min="1"
            max="4096"
            className="border rounded px-2 py-1"
            value={effective.max_tokens ?? 512}
            onChange={(e) => setField("max_tokens", parseInt(e.target.value, 10) || 512)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-gray-600">Timeout Seconds</span>
          <input
            type="number"
            min="1"
            max="120"
            className="border rounded px-2 py-1"
            value={effective.timeout_seconds ?? 20}
            onChange={(e) => setField("timeout_seconds", parseInt(e.target.value, 10) || 20)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-gray-600">JSON Parse Strategy</span>
          <input
            className="border rounded px-2 py-1"
            value={effective.json_parse_strategy ?? "strict_json_then_extract"}
            onChange={(e) => setField("json_parse_strategy", e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-gray-600">Planner Version</span>
          <input
            className="border rounded px-2 py-1"
            value={effective.planner_version ?? "llm_query_planner_v2"}
            onChange={(e) => setField("planner_version", e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-gray-600">Fallback Mode</span>
          <input
            className="border rounded px-2 py-1"
            value={effective.fallback_mode ?? "rule_fallback"}
            onChange={(e) => setField("fallback_mode", e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs md:col-span-2">
          <span className="text-gray-600">System Prompt（可选）</span>
          <textarea
            rows={4}
            className="border rounded px-2 py-1"
            value={effective.system_prompt ?? ""}
            onChange={(e) => setField("system_prompt", e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs md:col-span-2">
          <span className="text-gray-600">User Prompt Template（可选）</span>
          <textarea
            rows={5}
            className="border rounded px-2 py-1"
            value={effective.prompt_template ?? ""}
            onChange={(e) => setField("prompt_template", e.target.value)}
          />
        </label>
      </section>}

      {effective.enabled && updateMutation.isError && (
        <p className="text-xs text-red-500 flex items-center gap-1">
          <AlertCircle className="w-3 h-3" />
          保存失败，请重试
        </p>
      )}

      {effective.enabled && <section className="space-y-2 border-t border-gray-200 pt-4">
        <h4 className="text-sm font-semibold text-gray-700">测试 Query</h4>
        <div className="flex gap-2">
          <input
            className="flex-1 border rounded px-2 py-1 text-sm"
            placeholder="输入测试 query，例如：张三在海边的合照"
            value={testQuery}
            onChange={(e) => setTestQuery(e.target.value)}
          />
          <button
            className="flex items-center gap-1 text-xs text-white bg-emerald-600 rounded px-2 py-1 hover:bg-emerald-700 disabled:opacity-50"
            onClick={() => testMutation.mutate(testQuery.trim())}
            disabled={testMutation.isPending || !testQuery.trim()}
          >
            {testMutation.isPending ? (
              <Loader2 className="w-3 h-3 animate-spin" />
            ) : (
              <Play className="w-3 h-3" />
            )}
            测试
          </button>
        </div>
        {testMutation.isError && (
          <p className="text-xs text-red-500 flex items-center gap-1">
            <AlertCircle className="w-3 h-3" />
            测试失败，请检查 endpoint/model 配置
          </p>
        )}
        {testResult && (
          <ConfigTestResult
            title="Planner 测试结果"
            success={!usedFallback}
            latencyMs={latencyMs}
            model={modelName}
            errorMessage={usedFallback && plannerError ? plannerError : null}
            warningMessage={usedFallback ? `已触发 fallback${fallbackReason ? `：${fallbackReason}` : ""}` : null}
            copyPayload={{
              query: testResult.query,
              provider: effectiveProvider,
              endpoint_url: effectiveEndpointUrl,
              model_name: effectiveModelName,
              planner_version: effective.planner_version,
              fallback_mode: effective.fallback_mode,
            }}
            summary={[
              { label: "Used Fallback", value: String(usedFallback) },
              { label: "Fallback Reason", value: fallbackReason || "—" },
              { label: "Parse Strategy", value: effective.json_parse_strategy ?? "—" },
            ]}
            requestPayload={{
              query: testResult.query,
              provider: effectiveProvider,
              endpoint_url: effectiveEndpointUrl,
              model_name: effectiveModelName,
              planner_version: effective.planner_version,
              fallback_mode: effective.fallback_mode,
            }}
            rawOutput={rawOutput}
            parsedOutput={testResult.parsed_query_plan}
          />
        )}
      </section>}
    </div>
  );
}
