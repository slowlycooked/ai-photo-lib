import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, GitBranch, Loader2, Play, RefreshCw } from "lucide-react";
import {
  api,
  type PlannerRouteCompareResponse,
  type PlannerRouteCompareResult,
  type PlannerRouteStatus,
} from "@/api";
import { useProjectContext } from "@/contexts/ProjectContext";
import { useProjects } from "@/hooks/useProjects";
import { SettingsCard } from "@/components/settings/SettingsCard";

export const PLANNER_ROUTES_QUERY_KEY = ["planner-routes"] as const;

const COMPARE_PAGE_SIZE = 12;
const DEFAULT_COMPARE_QUERY = "去年张家口滑雪";

const PRESET_LABELS: Record<string, string> = {
  full: "完整提示词",
  compact: "精简提示词",
};

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function formatSeconds(ms: unknown): string {
  return typeof ms === "number" ? `${(ms / 1000).toFixed(1)} s` : "—";
}

function asRecord(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function joinList(value: unknown): string {
  const items = Array.isArray(value) ? value.map((item) => String(item)) : [];
  return items.length > 0 ? items.join("、") : "—";
}

function compactJson(value: unknown): string {
  if (value === null || value === undefined) return "—";
  const text = JSON.stringify(value);
  if (text === "{}") return "—";
  return text.length > 160 ? `${text.slice(0, 160)}…` : text;
}

function RouteProbe({ route }: { route: PlannerRouteStatus }) {
  if (!route.profile.enabled) {
    return <span className="text-mute">已停用</span>;
  }
  if (route.reachable === false) {
    return (
      <span className="inline-flex items-center gap-1 font-medium text-danger">
        <AlertCircle className="h-3.5 w-3.5" aria-hidden="true" />
        离线
      </span>
    );
  }
  if (route.reachable === null) {
    return <span className="text-mute">未探测</span>;
  }
  if (route.model_listed === false) {
    return (
      <span className="inline-flex items-center gap-1 font-medium text-amber-600">
        <AlertCircle className="h-3.5 w-3.5" aria-hidden="true" />
        在线，但未找到模型
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 font-medium text-green-700">
      <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
      在线{route.probe_latency_ms != null ? ` · ${route.probe_latency_ms} ms` : ""}
    </span>
  );
}

function RouteOption({
  route,
  disabled,
  onSelect,
}: {
  route: PlannerRouteStatus;
  disabled: boolean;
  onSelect: (route: PlannerRouteStatus) => void;
}) {
  const isActive = route.is_active;
  const selectable = route.profile.enabled && !isActive;

  return (
    <label
      className={[
        "flex items-start gap-3 rounded-xl border px-3 py-3 transition-colors",
        isActive
          ? "border-primary/40 bg-primary/5"
          : "border-hairline bg-surface-card hover:bg-secondary-bg",
        route.profile.enabled ? "cursor-pointer" : "cursor-not-allowed opacity-60",
      ].join(" ")}
    >
      <input
        type="radio"
        name="planner-route"
        aria-label={`切换到 ${route.profile.name}`}
        checked={isActive}
        disabled={!selectable || disabled}
        onChange={() => onSelect(route)}
        className="mt-0.5 h-4 w-4 shrink-0 accent-primary"
      />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-body-sm font-semibold text-ink">{route.profile.name}</span>
          {isActive && (
            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-caption-sm font-medium text-primary">
              当前路由
            </span>
          )}
          <span className="text-caption-sm text-mute">
            {route.profile.model_name} · {PRESET_LABELS[route.prompt_preset] ?? route.prompt_preset} ·
            超时 {route.profile.timeout_seconds}s
          </span>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption-sm text-mute">
          <span className="break-all font-mono">
            {route.profile.endpoint_url || "未配置 endpoint"}
          </span>
          <RouteProbe route={route} />
        </div>
        {route.probe_detail && (
          <p className="mt-1 text-caption-sm text-amber-700">{route.probe_detail}</p>
        )}
        {isActive && route.reachable === false && (
          <p className="mt-1 text-caption-sm text-amber-700">
            当前路由离线：新搜索会自动改用基础 Planner，不会中断。
          </p>
        )}
      </div>
    </label>
  );
}

function RouteResultCard({
  result,
  response,
}: {
  result: PlannerRouteCompareResult;
  response: PlannerRouteCompareResponse;
}) {
  const planner = result.planner;
  const plan = result.plan;
  const termGroups = asRecord(plan.term_groups);
  const routeFallback = asRecord(planner.route_fallback);
  const overlap = response.overlap.find((item) => item.profile_id === result.profile_id);

  return (
    <div className="min-w-0 rounded-xl border border-hairline bg-surface-card p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-body-sm font-semibold text-ink">{result.name}</span>
        {result.is_active && (
          <span className="rounded-full bg-primary/10 px-2 py-0.5 text-caption-sm font-medium text-primary">
            当前路由
          </span>
        )}
      </div>

      {!result.ok ? (
        <p className="mt-2 flex items-start gap-1.5 text-caption-sm text-danger" role="alert">
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>运行失败：{result.error ?? "未知错误"}</span>
        </p>
      ) : (
        <>
          <p className="mt-2 text-caption-sm text-mute">
            结果 <span className="font-semibold tabular-nums text-ink">{result.total ?? 0}</span> 张
            {overlap ? (
              <>
                {" · 与其他路由重合 "}
                <span className="tabular-nums text-ink">{overlap.shared}</span>
                {" · 独有 "}
                <span className="tabular-nums text-ink">{overlap.unique}</span>
              </>
            ) : null}
          </p>
          <p className="mt-1 text-caption-sm text-mute">
            规划 {formatSeconds(planner.latency_ms)} · 搜索合计 {formatSeconds(result.search_ms)} ·{" "}
            {planner.used_fallback === true ? (
              <span className="text-amber-700">
                已回退到规则解析（{String(planner.fallback_reason ?? "")}）
              </span>
            ) : (
              <span className="text-green-700">未回退</span>
            )}
            {Object.keys(routeFallback).length > 0 && (
              <span className="text-amber-700">
                {" "}
                · 路由不可达，已改用 {String(routeFallback.to_model ?? "")}
              </span>
            )}
          </p>
          <dl className="mt-2 space-y-1 text-caption-sm">
            <div className="flex gap-2">
              <dt className="shrink-0 text-mute">意图</dt>
              <dd className="min-w-0 break-words text-ink">{String(plan.intent ?? "—")}</dd>
            </div>
            <div className="flex gap-2">
              <dt className="shrink-0 text-mute">元数据</dt>
              <dd className="min-w-0 break-all font-mono text-ink">
                {compactJson(plan.metadata_filters)}
              </dd>
            </div>
            <div className="flex gap-2">
              <dt className="shrink-0 text-mute">必含</dt>
              <dd className="min-w-0 break-words text-ink">{joinList(termGroups.must)}</dd>
            </div>
            <div className="flex gap-2">
              <dt className="shrink-0 text-mute">排除</dt>
              <dd className="min-w-0 break-words text-ink">{joinList(termGroups.negative)}</dd>
            </div>
            <div className="flex gap-2">
              <dt className="shrink-0 text-mute">语义</dt>
              <dd className="min-w-0 break-words text-ink">
                {String(plan.semantic_query_text ?? "") || "—"}
              </dd>
            </div>
          </dl>
          {result.items.length > 0 && (
            <div className="mt-3 grid grid-cols-6 gap-1.5">
              {result.items.map((item) => (
                <img
                  key={item.photo_id}
                  src={item.thumbnail_url}
                  alt={`结果照片 ${item.photo_id}`}
                  title={item.matched_tags.join("、")}
                  loading="lazy"
                  className="aspect-square w-full rounded-lg bg-secondary-bg object-cover"
                />
              ))}
            </div>
          )}
          <details className="mt-2">
            <summary className="cursor-pointer text-caption-sm text-primary hover:underline">
              计划详情
            </summary>
            <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-secondary-bg p-2 text-caption-sm text-ink">
              {JSON.stringify({ planner, plan }, null, 2)}
            </pre>
          </details>
        </>
      )}
    </div>
  );
}

function CompareResults({ response }: { response: PlannerRouteCompareResponse }) {
  const okCount = response.results.filter((result) => result.ok).length;

  return (
    <div className="space-y-3" aria-live="polite">
      {!response.planner_enabled && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-caption-sm text-amber-700">
          这个项目已关闭 LLM Planner：所有路由都按规则解析，对比结果会相同。
        </p>
      )}
      {okCount >= 2 && (
        <p className="text-caption-sm text-mute">
          「{response.query}」在 {okCount} 条路由上的第一页共同结果{" "}
          <span className="font-semibold tabular-nums text-ink">{response.common_to_all}</span> 张
          {response.same_order === true
            ? "，顺序完全一致"
            : response.same_order === false
              ? "，排序不同"
              : ""}
          。
        </p>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        {response.results.map((result) => (
          <RouteResultCard key={result.profile_id} result={result} response={response} />
        ))}
      </div>
    </div>
  );
}

function CompareSection() {
  const { currentProjectId } = useProjectContext();
  const { data: projectsData } = useProjects();
  const projects = projectsData?.items ?? [];
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(currentProjectId);
  const [query, setQuery] = useState(DEFAULT_COMPARE_QUERY);

  useEffect(() => {
    setSelectedProjectId((value) => value ?? currentProjectId);
  }, [currentProjectId]);

  const projectId =
    projects.some((project) => project.id === selectedProjectId)
      ? selectedProjectId
      : (projects[0]?.id ?? currentProjectId ?? null);

  const compare = useMutation({
    mutationFn: () =>
      api.plannerRoutes.compare({
        query: query.trim(),
        project_id: projectId as number,
        page_size: COMPARE_PAGE_SIZE,
      }),
  });

  return (
    <section className="space-y-3 border-t border-hairline pt-4" aria-label="路由对比测试">
      <div>
        <h3 className="text-body-sm font-semibold text-ink">对比测试</h3>
        <p className="mt-0.5 text-caption-sm text-mute">
          同一个查询让每条路由各跑一次真实搜索，并排比较计划与结果。路由依次运行，耗时不互相干扰。
        </p>
      </div>
      <form
        className="flex flex-col gap-2 sm:flex-row"
        onSubmit={(event) => {
          event.preventDefault();
          if (query.trim() && projectId != null) {
            compare.mutate();
          }
        }}
      >
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="输入查询，例如：去年张家口滑雪"
          aria-label="对比查询"
          className="h-10 min-w-0 flex-1 rounded-xl border border-hairline bg-surface-card px-3 text-body-sm text-ink placeholder:text-mute focus:outline-none focus:ring-2 focus:ring-primary/40"
        />
        <select
          aria-label="对比项目"
          value={projectId ?? ""}
          onChange={(event) =>
            setSelectedProjectId(event.target.value ? Number(event.target.value) : null)
          }
          className="h-10 rounded-xl border border-hairline bg-surface-card px-3 text-body-sm text-ink focus:outline-none focus:ring-2 focus:ring-primary/40"
        >
          {projects.map((project) => (
            <option key={project.id} value={project.id}>
              {project.name} (#{project.id})
            </option>
          ))}
        </select>
        <button
          type="submit"
          disabled={compare.isPending || !query.trim() || projectId == null}
          className="inline-flex h-10 shrink-0 cursor-pointer items-center gap-1.5 rounded-xl bg-primary px-4 text-body-sm font-medium text-white transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {compare.isPending ? (
            <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          ) : (
            <Play className="h-4 w-4" aria-hidden="true" />
          )}
          运行对比
        </button>
      </form>
      {compare.isError && (
        <p className="flex items-center gap-1.5 text-caption-sm text-danger" role="alert">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          对比失败：{errorMessage(compare.error)}
        </p>
      )}
      {compare.isPending && (
        <p className="text-caption-sm text-mute">
          正在让每条路由各跑一次，通常需要 10 秒左右…
        </p>
      )}
      {compare.data && <CompareResults response={compare.data} />}
    </section>
  );
}

/** System setting: which planner route searches use, with health and an A/B comparison. */
export function PlannerRoutesCard() {
  const queryClient = useQueryClient();
  const routesQuery = useQuery({
    queryKey: PLANNER_ROUTES_QUERY_KEY,
    queryFn: (context) => api.plannerRoutes.list(context.signal),
    staleTime: 15_000,
    retry: 0,
  });
  const [notice, setNotice] = useState<string | null>(null);

  const switchRoute = useMutation({
    mutationFn: (profileId: number) => api.plannerRoutes.switchActive(profileId),
    onMutate: () => setNotice(null),
    onSuccess: (next, profileId) => {
      queryClient.setQueryData(PLANNER_ROUTES_QUERY_KEY, next);
      const name =
        next.routes.find((route) => route.profile.id === profileId)?.profile.name ?? "";
      setNotice(`已切换到「${name}」，新的搜索立即生效`);
    },
  });

  const routes = routesQuery.data?.routes ?? [];

  return (
    <SettingsCard
      title="Query Planner 路由"
      description="决定搜索由哪个模型来解析。切换立即生效，无需重启；未单独配置 Planner 的项目跟随这里。"
      icon={
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
          <GitBranch className="h-4 w-4" aria-hidden="true" />
        </span>
      }
      action={
        <button
          type="button"
          onClick={() => routesQuery.refetch()}
          disabled={routesQuery.isFetching}
          className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-xl border border-hairline px-3 text-body-sm font-medium text-ink transition-colors hover:bg-secondary-bg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {routesQuery.isFetching ? (
            <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          ) : (
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
          )}
          刷新状态
        </button>
      }
    >
      <div className="space-y-3 py-4">
        {routesQuery.isLoading && (
          <p className="flex items-center gap-2 py-6 justify-center text-body-sm text-mute">
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            正在读取 Planner 路由…
          </p>
        )}
        {routesQuery.isError && (
          <p className="flex items-center gap-2 py-2 text-caption-sm text-danger" role="alert">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            无法读取 Planner 路由：{errorMessage(routesQuery.error)}
          </p>
        )}
        {!routesQuery.isLoading && !routesQuery.isError && routes.length === 0 && (
          <p className="py-4 text-center text-caption-sm text-mute">
            还没有 Query Planner 路由。在下方「系统 AI 服务」里添加能力为 query_planner 的服务。
          </p>
        )}
        <div className="grid gap-3 lg:grid-cols-2" role="radiogroup" aria-label="Query Planner 路由">
          {routes.map((route) => (
            <RouteOption
              key={route.profile.id}
              route={route}
              disabled={switchRoute.isPending}
              onSelect={(selected) => switchRoute.mutate(selected.profile.id)}
            />
          ))}
        </div>
        {switchRoute.isPending && (
          <p className="flex items-center gap-1.5 text-caption-sm text-mute">
            <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            正在切换…
          </p>
        )}
        {notice && (
          <p className="text-caption-sm text-green-700" role="status">
            {notice}
          </p>
        )}
        {switchRoute.isError && (
          <p className="flex items-center gap-1.5 text-caption-sm text-danger" role="alert">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            切换失败：{errorMessage(switchRoute.error)}
          </p>
        )}
        {routes.length > 1 && <CompareSection />}
      </div>
    </SettingsCard>
  );
}
