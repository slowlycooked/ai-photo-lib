import { useId, useState } from "react";
import { AlertCircle, ChevronDown, Loader2, RefreshCw } from "lucide-react";
import type { AIModelDefaults, AICapabilitySnapshot } from "@/api";
import { CapabilityRow } from "./CapabilityRow";

/** Result of the system-defaults query, passed in so the page can refresh and copy it. */
export interface SystemDefaultsState {
  data: AIModelDefaults | undefined;
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  isFetching: boolean;
  retry: () => void;
}

interface SystemDefaultsPanelProps {
  open: boolean;
  onToggle: () => void;
  state: SystemDefaultsState;
}

function AIServiceTable({ services }: { services: AIModelDefaults["ai_services"] }) {
  return (
    <div className="overflow-x-auto rounded-md border border-hairline">
      <table className="w-full min-w-[560px] border-collapse text-left">
        <caption className="sr-only">系统 AI 服务</caption>
        <thead className="bg-secondary-bg text-caption-sm font-medium text-mute">
          <tr>
            <th scope="col" className="px-3 py-2">名称</th>
            <th scope="col" className="px-3 py-2">能力</th>
            <th scope="col" className="px-3 py-2">模型 ID</th>
            <th scope="col" className="px-3 py-2">超时</th>
            <th scope="col" className="px-3 py-2">状态</th>
            <th scope="col" className="px-3 py-2">API Key</th>
          </tr>
        </thead>
        <tbody className="text-body-sm">
          {services.map((service) => (
            <tr key={service.id} className="border-t border-hairline align-top">
              <th scope="row" className="whitespace-nowrap px-3 py-2 font-medium text-ink">
                {service.name}
              </th>
              <td className="whitespace-nowrap px-3 py-2 text-mute">{service.capability_label}</td>
              <td className="min-w-[160px] px-3 py-2 font-mono [overflow-wrap:anywhere]">
                {service.model_id}
              </td>
              <td className="whitespace-nowrap px-3 py-2 tabular-nums">
                {service.timeout_seconds} 秒
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-mute">
                {service.enabled ? "已启用" : "已停用"}
                {service.is_default ? <span className="ml-1.5 text-accent">默认</span> : null}
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-mute">
                {service.has_api_key ? "已配置（不显示）" : "未配置"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * What an unconfigured project inherits: the system planner route, the global
 * default models and the system AI services. Admin only and read-only.
 */
export function SystemDefaultsPanel({ open, onToggle, state }: SystemDefaultsPanelProps) {
  const panelId = useId();
  const titleId = useId();
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const { data, isLoading, isError, error, isFetching, retry } = state;

  return (
    <section className="overflow-hidden rounded-2xl border border-hairline bg-canvas shadow-sm">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        aria-controls={panelId}
        className="flex w-full cursor-pointer items-center justify-between gap-4 px-4 py-4 text-left transition-colors hover:bg-surface-card focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus-outer sm:px-5"
      >
        <div className="min-w-0">
          <h2 id={titleId} className="text-body-md font-semibold text-ink">系统默认</h2>
          <p className="mt-0.5 text-caption-sm text-mute">
            全局默认路由，以及未单独配置的项目继承的模型。
          </p>
        </div>
        <ChevronDown
          className={`h-4 w-4 shrink-0 text-mute transition-transform motion-reduce:transition-none ${open ? "rotate-180" : ""}`}
          aria-hidden="true"
        />
      </button>

      {open ? (
        <div id={panelId} role="region" aria-labelledby={titleId} className="border-t border-hairline">
          {isLoading ? (
            <p className="flex items-center gap-2 px-4 py-8 text-body-sm text-mute sm:px-5" role="status">
              <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
              正在读取系统默认…
            </p>
          ) : null}

          {isError ? (
            <div className="flex flex-wrap items-center gap-3 px-4 py-6 text-body-sm text-danger sm:px-5" role="alert">
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>系统默认读取失败：{error instanceof Error ? error.message : "未知错误"}</span>
              <button
                type="button"
                onClick={retry}
                className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-sm border border-hairline px-3 text-caption-md font-medium text-ink transition-colors hover:bg-secondary-bg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
              >
                重试
              </button>
            </div>
          ) : null}

          {data ? (
            <div className="space-y-4 px-4 py-4 sm:px-5">
              <p className="text-body-sm text-ink">
                <span className="text-mute">系统默认路由：</span>
                <span className="font-medium">
                  {data.planner_route ? data.planner_route.name : "未设置"}
                </span>
                {isFetching ? (
                  <span className="ml-2 inline-flex items-center gap-1 text-caption-sm text-mute" role="status">
                    <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                    刷新中
                  </span>
                ) : null}
              </p>

              <ul className="divide-y divide-hairline rounded-md border border-hairline">
                {data.capabilities.map((capability: AICapabilitySnapshot) => (
                  <CapabilityRow
                    key={capability.capability}
                    capability={capability}
                    expanded={Boolean(expanded[capability.capability])}
                    onToggle={() =>
                      setExpanded((current) => ({
                        ...current,
                        [capability.capability]: !current[capability.capability],
                      }))
                    }
                  />
                ))}
              </ul>

              {data.ai_services.length > 0 ? (
                <div className="space-y-2">
                  <h3 className="text-body-sm font-semibold text-ink">系统 AI 服务</h3>
                  <AIServiceTable services={data.ai_services} />
                </div>
              ) : (
                <p className="text-body-sm text-mute">还没有登记系统 AI 服务。</p>
              )}

              <p className="flex items-start gap-1.5 text-caption-sm text-mute">
                <RefreshCw className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>如需调整系统默认，复制当前配置给开发 Agent。</span>
              </p>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
