import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { AlertCircle, ClipboardList, Loader2, RefreshCw } from "lucide-react";
import { SettingsLayout } from "@/components/settings/SettingsLayout";
import { CapabilityRow } from "@/components/ai-models/CapabilityRow";
import { SystemDefaultsPanel } from "@/components/ai-models/SystemDefaultsPanel";
import { useProjectAIModels, useSystemAIModelDefaults } from "@/hooks/useAIModels";
import { buildAIModelCopyText, formatReadTime } from "@/lib/aiModelCopy";
import { copyText } from "@/lib/clipboard";

interface AIModelsPageProps {
  /** `null` shows the system defaults only (no project selected). */
  projectId: number | null;
  title: string;
  subtitle: ReactNode;
  canViewSystemDefaults: boolean;
  /** Open the admin-only 系统默认 section on arrival (`?section=system`). */
  systemSection?: boolean;
  /** Capability row to expand on arrival (`?capability=…`), e.g. from an old link. */
  focusCapability?: string | null;
  showProjectSettingsLink?: boolean;
}

const ACTION_BASE =
  "inline-flex h-10 cursor-pointer items-center gap-1.5 rounded-xl px-4 text-body-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50";
const ACTION_PRIMARY = `${ACTION_BASE} bg-primary text-white hover:opacity-90`;
const ACTION_SECONDARY = `${ACTION_BASE} border border-hairline text-ink hover:bg-secondary-bg`;

const SKELETON_KEYS = ["vision", "embedding", "query_planner", "search"];

function LoadingRows() {
  return (
    <div className="divide-y divide-hairline" role="status" aria-label="正在读取当前配置">
      <span className="sr-only">正在读取当前配置</span>
      {SKELETON_KEYS.map((key) => (
        <div key={key} aria-hidden="true" className="flex flex-wrap items-center gap-4 px-4 py-5 sm:px-5">
          <div className="h-5 w-16 animate-pulse rounded-sm bg-secondary-bg motion-reduce:animate-none" />
          <div className="h-4 flex-1 animate-pulse rounded-sm bg-secondary-bg motion-reduce:animate-none" />
          <div className="h-9 w-24 animate-pulse rounded-sm bg-secondary-bg motion-reduce:animate-none" />
        </div>
      ))}
    </div>
  );
}

/**
 * 设置 → AI 模型. One page for the models the current project runs with:
 * read-only, refreshable, and copyable as a handover for a development agent.
 */
export function AIModelsPage({
  projectId,
  title,
  subtitle,
  canViewSystemDefaults,
  systemSection = false,
  focusCapability = null,
  showProjectSettingsLink = true,
}: AIModelsPageProps) {
  const headingId = useId();
  const rowRefs = useRef(new Map<string, HTMLLIElement>());
  const focusHandled = useRef(false);
  const copyTimer = useRef<number | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>(
    () => (focusCapability ? { [focusCapability]: true } : {}),
  );
  const [systemOpen, setSystemOpen] = useState(systemSection);
  const [copyStatus, setCopyStatus] = useState<"idle" | "copied" | "failed">("idle");
  const [refreshing, setRefreshing] = useState(false);

  const isProjectMode = projectId !== null;
  const projectQuery = useProjectAIModels(projectId);
  const systemQuery = useSystemAIModelDefaults(
    canViewSystemDefaults && (!isProjectMode || systemOpen),
  );
  const snapshot = isProjectMode ? projectQuery.data : systemQuery.data;
  const capabilities = snapshot?.capabilities;
  const isReading = isProjectMode ? projectQuery.isLoading : systemQuery.isLoading;
  const readError = isProjectMode ? projectQuery.error : systemQuery.error;

  useEffect(
    () => () => {
      if (copyTimer.current != null) {
        window.clearTimeout(copyTimer.current);
      }
    },
    [],
  );

  // An old link names a capability: expand it and bring it into view once.
  useEffect(() => {
    if (!capabilities || focusHandled.current) return;
    focusHandled.current = true;
    if (!focusCapability || !capabilities.some((item) => item.capability === focusCapability)) {
      return;
    }
    const frame = window.requestAnimationFrame(() => {
      const node = rowRefs.current.get(focusCapability);
      if (node && typeof node.scrollIntoView === "function") {
        node.scrollIntoView({ block: "nearest" });
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [capabilities, focusCapability]);

  const handleRefresh = useCallback(async () => {
    setCopyStatus("idle");
    setRefreshing(true);
    try {
      if (isProjectMode) {
        await projectQuery.refetch();
      } else {
        await systemQuery.refetch();
      }
    } finally {
      setRefreshing(false);
    }
  }, [isProjectMode, projectQuery, systemQuery]);

  const handleCopy = useCallback(async () => {
    if (!capabilities) return;
    const project = isProjectMode ? projectQuery.data?.project : null;
    const scopeLine = isProjectMode
      ? `项目：#${projectId} ${project?.name ?? ""}`.trim()
      : "范围：系统默认（未选择项目）";
    const text = buildAIModelCopyText({
      title: isProjectMode ? "当前生效 AI 配置" : "系统默认 AI 配置",
      scopeLine,
      generatedAt: snapshot?.generated_at,
      snapshotVersion: snapshot?.snapshot_version,
      capabilities,
    });
    const copied = await copyText(text);
    setCopyStatus(copied ? "copied" : "failed");
    if (copyTimer.current != null) {
      window.clearTimeout(copyTimer.current);
    }
    copyTimer.current = window.setTimeout(() => setCopyStatus("idle"), 2400);
  }, [capabilities, isProjectMode, projectId, projectQuery.data, snapshot]);

  const stateText =
    copyStatus === "copied"
      ? "已复制当前配置"
      : copyStatus === "failed"
        ? "复制失败，请重试"
        : isReading
          ? "正在读取…"
          : readError
            ? "读取失败"
            : snapshot
              ? `配置已读取 · ${formatReadTime(snapshot.generated_at)}`
              : "";

  const warnings = isProjectMode ? (projectQuery.data?.warnings ?? []) : [];

  return (
    <SettingsLayout
      title={title}
      subtitle={subtitle}
      currentProjectId={projectId}
      showProjectSettingsLink={showProjectSettingsLink}
      headerAction={
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-caption-sm text-ink" role="status" aria-live="polite">
            {copyStatus === "copied" ? stateText : copyStatus === "failed" ? stateText : ""}
          </span>
          <button
            type="button"
            onClick={handleRefresh}
            disabled={refreshing || isReading}
            className={ACTION_SECONDARY}
          >
            {refreshing ? (
              <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            ) : (
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
            )}
            刷新配置
          </button>
          <button
            type="button"
            onClick={handleCopy}
            disabled={!capabilities || capabilities.length === 0 || isReading}
            className={ACTION_PRIMARY}
          >
            <ClipboardList className="h-4 w-4" aria-hidden="true" />
            复制当前配置
          </button>
        </div>
      }
    >
      <div className="space-y-5">
        <section
          aria-labelledby={headingId}
          className="overflow-hidden rounded-2xl border border-hairline bg-canvas shadow-sm"
        >
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-hairline px-4 py-3.5 sm:px-5">
            <div className="min-w-0">
              <h2 id={headingId} className="text-body-sm font-semibold text-ink">
                {isProjectMode ? "当前项目的生效配置" : "系统默认配置"}
              </h2>
              <p className="mt-0.5 text-caption-sm text-mute">如需调整，复制当前配置给开发 Agent。</p>
            </div>
            {copyStatus === "idle" && stateText ? (
              <p className="text-caption-sm text-mute" role="status">{stateText}</p>
            ) : null}
          </div>

          {warnings.length > 0 ? (
            <ul className="flex flex-col gap-1 border-b border-hairline bg-warning/5 px-4 py-2.5 text-caption-sm text-warning sm:px-5">
              {warnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ul>
          ) : null}

          {!isProjectMode ? (
            <p className="border-b border-hairline px-4 py-3 text-body-sm text-mute sm:px-5">
              未选择项目，以下为系统默认。选择项目后可查看该项目实际生效的模型与参数。
            </p>
          ) : null}

          {isProjectMode && isReading ? <LoadingRows /> : null}

          {isProjectMode && readError ? (
            <div
              className="flex flex-wrap items-center gap-3 px-4 py-8 text-body-sm text-danger sm:px-5"
              role="alert"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>
                {isProjectMode ? "当前配置读取失败" : "系统默认读取失败"}：
                {readError instanceof Error ? readError.message : "未知错误"}
              </span>
              <button type="button" onClick={handleRefresh} className={ACTION_SECONDARY}>
                重试
              </button>
            </div>
          ) : null}

          {isProjectMode && capabilities && !isReading && !readError ? (
            capabilities.length === 0 ? (
              <p className="px-4 py-8 text-center text-body-sm text-mute sm:px-5">
                暂无数据：服务端没有返回任何模型配置。
              </p>
            ) : (
              <ul className="divide-y divide-hairline" aria-label={isProjectMode ? "当前项目的模型" : "系统默认模型"}>
                {capabilities.map((capability) => (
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
                    nodeRef={(node) => {
                      if (node) {
                        rowRefs.current.set(capability.capability, node);
                      } else {
                        rowRefs.current.delete(capability.capability);
                      }
                    }}
                  />
                ))}
              </ul>
            )
          ) : null}

          {isProjectMode && snapshot && !capabilities && !isReading && !readError ? (
            <p className="px-4 py-8 text-center text-body-sm text-mute sm:px-5" role="status">
              暂无数据：当前 API 版本不返回模型快照，请升级 API 后刷新。
            </p>
          ) : null}
        </section>

        {canViewSystemDefaults ? (
          <SystemDefaultsPanel
            open={isProjectMode ? systemOpen : true}
            onToggle={() => setSystemOpen((open) => !open)}
            state={{
              data: systemQuery.data,
              isLoading: systemQuery.isLoading,
              isError: systemQuery.isError,
              error: systemQuery.error,
              isFetching: systemQuery.isFetching,
              retry: () => void systemQuery.refetch(),
            }}
          />
        ) : null}
      </div>
    </SettingsLayout>
  );
}
