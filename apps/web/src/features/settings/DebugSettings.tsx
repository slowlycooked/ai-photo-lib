import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, AlertTriangle, Loader2, Save } from "lucide-react";
import {
  type DebugMatrix,
  type DebugMode,
  type DebugPresetMode,
  type DebugSettingsResponse,
  type DebugSettingsUpdate,
  type LogLevel,
} from "@/api";
import { api } from "@/api";
import { queryKeys } from "@/api/queryKeys";
import { configureFrontendLogger } from "@/lib/logger";
import { SettingsCard } from "@/components/settings/SettingsCard";

const MODE_OPTIONS: Array<{ value: DebugMode; label: string }> = [
  { value: "OFF", label: "OFF" },
  { value: "BASIC", label: "BASIC" },
  { value: "DEBUG", label: "DEBUG" },
  { value: "TRACE", label: "TRACE" },
  { value: "CUSTOM", label: "CUSTOM" },
];

const LOG_LEVEL_OPTIONS: LogLevel[] = ["OFF", "ERROR", "WARNING", "INFO", "DEBUG", "TRACE"];

const MATRIX_FIELD_LABELS: Array<{ key: keyof DebugMatrix; label: string }> = [
  { key: "frontendLogLevel", label: "Frontend" },
  { key: "backendLogLevel", label: "Backend" },
  { key: "aiLogLevel", label: "AI" },
  { key: "searchLogLevel", label: "Search" },
  { key: "sqlLogLevel", label: "SQL" },
  { key: "taskLogLevel", label: "Task" },
];

const FALLBACK_PRESETS: Record<DebugPresetMode, DebugMatrix> = {
  OFF: {
    frontendLogLevel: "OFF",
    backendLogLevel: "OFF",
    aiLogLevel: "OFF",
    searchLogLevel: "OFF",
    sqlLogLevel: "OFF",
    taskLogLevel: "OFF",
  },
  BASIC: {
    frontendLogLevel: "INFO",
    backendLogLevel: "INFO",
    aiLogLevel: "INFO",
    searchLogLevel: "INFO",
    sqlLogLevel: "WARNING",
    taskLogLevel: "INFO",
  },
  DEBUG: {
    frontendLogLevel: "DEBUG",
    backendLogLevel: "DEBUG",
    aiLogLevel: "DEBUG",
    searchLogLevel: "DEBUG",
    sqlLogLevel: "DEBUG",
    taskLogLevel: "DEBUG",
  },
  TRACE: {
    frontendLogLevel: "TRACE",
    backendLogLevel: "TRACE",
    aiLogLevel: "TRACE",
    searchLogLevel: "TRACE",
    sqlLogLevel: "TRACE",
    taskLogLevel: "TRACE",
  },
};

const FALLBACK_DEBUG_SETTINGS: DebugSettingsResponse = {
  debugMode: "BASIC",
  debugMatrix: FALLBACK_PRESETS.BASIC,
  presets: FALLBACK_PRESETS,
  updatedAt: null,
};

function cloneMatrix(matrix: DebugMatrix): DebugMatrix {
  return { ...matrix };
}

export function DebugLogSettingsCard() {
  const queryClient = useQueryClient();
  const {
    data,
    isLoading,
    error,
  } = useQuery({
    queryKey: queryKeys.settingsDebug(),
    queryFn: api.settings.getDebug,
    staleTime: 15_000,
    retry: 0,
  });

  const [form, setForm] = useState<DebugSettingsUpdate>({
    debugMode: FALLBACK_DEBUG_SETTINGS.debugMode,
    debugMatrix: cloneMatrix(FALLBACK_DEBUG_SETTINGS.debugMatrix),
  });
  const [successMessage, setSuccessMessage] = useState<string>("");

  useEffect(() => {
    if (!data) return;
    setForm({
      debugMode: data.debugMode,
      debugMatrix: cloneMatrix(data.debugMatrix),
    });
  }, [data]);

  const presets = data?.presets ?? FALLBACK_DEBUG_SETTINGS.presets;
  const loadErrorMessage = error instanceof Error ? error.message : "";

  const saveMutation = useMutation({
    mutationFn: (payload: DebugSettingsUpdate) => api.settings.updateDebug(payload),
    onSuccess: (saved) => {
      queryClient.setQueryData(queryKeys.settingsDebug(), saved);
      configureFrontendLogger(saved.debugMatrix);
      setForm({
        debugMode: saved.debugMode,
        debugMatrix: cloneMatrix(saved.debugMatrix),
      });
      setSuccessMessage("已保存并应用到运行时");
      setTimeout(() => setSuccessMessage(""), 1800);
    },
  });

  function applyMode(nextMode: DebugMode) {
    if (nextMode === "CUSTOM") {
      setForm((prev) => ({ ...prev, debugMode: "CUSTOM" }));
      return;
    }
    setForm({
      debugMode: nextMode,
      debugMatrix: cloneMatrix(presets[nextMode]),
    });
  }

  function updateMatrix(field: keyof DebugMatrix, value: LogLevel) {
    setForm((prev) => ({
      debugMode: "CUSTOM",
      debugMatrix: {
        ...prev.debugMatrix,
        [field]: value,
      },
    }));
  }

  if (isLoading && !data) {
    return (
      <SettingsCard title="Debug 与日志">
        <div className="flex items-center gap-2 text-mute py-6 justify-center">
          <Loader2 className="w-4 h-4 animate-spin" />
          <span className="text-body-sm">加载 Debug 配置中…</span>
        </div>
      </SettingsCard>
    );
  }

  return (
    <SettingsCard
      title="Debug 与日志"
      action={
        <button
          onClick={() => saveMutation.mutate(form)}
          disabled={saveMutation.isPending}
          className="flex items-center gap-1.5 px-2.5 py-1 text-body-sm rounded-md border border-hairline text-ink hover:bg-secondary-bg disabled:opacity-50 transition-colors"
        >
          {saveMutation.isPending ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <Save className="w-3.5 h-3.5" />
          )}
          保存配置
        </button>
      }
    >
      <div className="py-4 space-y-4">
        {loadErrorMessage && (
          <div className="flex items-start gap-2 rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-warning">
            <AlertCircle className="mt-0.5 h-4 w-4 flex-shrink-0" />
            <p className="text-caption-sm">加载失败：{loadErrorMessage}。页面已回退到 BASIC 预设，避免白屏。</p>
          </div>
        )}

        <div className="space-y-2">
          <p className="text-caption-sm text-mute">Debug Mode</p>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            {MODE_OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                onClick={() => applyMode(option.value)}
                className={`rounded-md border px-3 py-2 text-body-sm transition-colors ${
                  form.debugMode === option.value
                    ? "border-primary bg-primary/10 text-link"
                    : "border-hairline text-ink hover:bg-secondary-bg"
                }`}
              >
                {option.label}
              </button>
            ))}
          </div>
        </div>

        <div className="overflow-x-auto rounded-md border border-hairline">
          <table className="min-w-full border-collapse">
            <thead className="bg-secondary-bg">
              <tr>
                <th className="px-3 py-2 text-left text-caption-sm font-medium text-mute">Logger</th>
                <th className="px-3 py-2 text-left text-caption-sm font-medium text-mute">Level</th>
              </tr>
            </thead>
            <tbody>
              {MATRIX_FIELD_LABELS.map((field) => (
                <tr key={field.key} className="border-t border-hairline">
                  <td className="px-3 py-2 text-body-sm text-ink">{field.label}</td>
                  <td className="px-3 py-2">
                    <select
                      value={form.debugMatrix[field.key]}
                      onChange={(e) => updateMatrix(field.key, e.target.value as LogLevel)}
                      className="w-full rounded-md border border-hairline bg-surface-card px-3 py-1.5 text-body-sm text-ink"
                    >
                      {LOG_LEVEL_OPTIONS.map((option) => (
                        <option key={option} value={option}>{option}</option>
                      ))}
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {form.debugMode === "TRACE" && (
          <p className="text-caption-sm text-warning bg-warning/10 border border-warning/30 rounded-md px-3 py-2">
            <span className="inline-flex items-center gap-1.5">
              <AlertTriangle className="h-4 w-4" />
              TRACE 模式可能产生大量日志，并可能包含 AI 输入输出内容。
            </span>
          </p>
        )}

        <div className="flex items-center justify-between gap-3 text-caption-sm text-mute">
          <span>当前模式：{form.debugMode}</span>
          <span>上次应用：{data?.updatedAt ? new Date(data.updatedAt).toLocaleString() : "未保存"}</span>
        </div>

        {successMessage && (
          <p className="text-caption-sm text-success">{successMessage}</p>
        )}
        {saveMutation.isError && (
          <p className="text-caption-sm text-danger">
            保存失败：{(saveMutation.error as Error)?.message ?? "未知错误"}
          </p>
        )}
      </div>
    </SettingsCard>
  );
}
