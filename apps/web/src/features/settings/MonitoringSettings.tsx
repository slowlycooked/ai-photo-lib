import { useQuery } from "@tanstack/react-query";
import { Activity, AlertCircle, Loader2 } from "lucide-react";
import { api } from "@/api";
import { SettingsCard } from "@/components/settings/SettingsCard";

export function SystemHealthCard() {
  const { data, isLoading, isError, error, refetch, isFetching, dataUpdatedAt } = useQuery({
    queryKey: ["system-health"],
    queryFn: api.settings.health,
    staleTime: 15_000,
    retry: 0,
  });

  const statusClass = {
    ok: "text-success",
    warn: "text-warning",
    fail: "text-danger",
  } as const;

  return (
    <SettingsCard
      title="运行状态"
      action={
        <div className="flex items-center gap-2">
          {dataUpdatedAt ? (
            <span className="text-caption-sm text-mute">
              最近检查 {new Date(dataUpdatedAt).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })}
            </span>
          ) : null}
          <button
            type="button"
            onClick={() => refetch()}
            disabled={isFetching}
            className="flex items-center gap-1.5 px-2.5 py-1 text-body-sm rounded-md border border-hairline text-ink hover:bg-secondary-bg disabled:opacity-50 transition-colors"
          >
            {isFetching ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Activity className="w-3.5 h-3.5" />}
            检查
          </button>
        </div>
      }
    >
      {isLoading && (
        <div className="flex items-center gap-2 text-mute py-6 justify-center">
          <Loader2 className="w-4 h-4 animate-spin" />
          <span className="text-body-sm">检查中…</span>
        </div>
      )}
      {isError && (
        <div className="flex items-center gap-2 text-danger py-6 justify-center">
          <AlertCircle className="w-4 h-4" />
          <span className="text-body-sm">{error instanceof Error ? error.message : "健康检查失败"}</span>
        </div>
      )}
      {data && (
        <div className="py-3 space-y-2">
          <div className="flex items-center justify-between gap-3 border-b border-hairline pb-3">
            <span className="text-body-sm text-mute">整体状态</span>
            <span className={`text-body-sm font-semibold ${statusClass[data.status]}`}>
              {data.status.toUpperCase()} · v{data.version}
            </span>
          </div>
          {data.checks.map((check) => (
            <div key={check.name} className="flex items-start justify-between gap-4 py-2 border-b border-hairline last:border-0">
              <span className="text-body-sm text-ink">{check.name}</span>
              <span className={`text-caption-sm text-right break-all ${statusClass[check.status]}`}>
                {check.status.toUpperCase()}
                {check.message ? ` · ${check.message}` : ""}
              </span>
            </div>
          ))}
        </div>
      )}
    </SettingsCard>
  );
}
