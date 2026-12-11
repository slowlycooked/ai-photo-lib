import { useEffect, useId, useMemo, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Loader2,
  AlertCircle,
  Save,
  FolderOpen,
  Plus,
  Pencil,
  Trash2,
  Check,
  X,
  Star,
  AlertTriangle,
  Activity,
  ChevronDown,
  CheckCircle2,
  Cpu,
  Gauge,
  RotateCcw,
  Server,
} from "lucide-react";
import {
  api,
  type DebugMatrix,
  type DebugMode,
  type DebugPresetMode,
  type DebugSettingsResponse,
  type DebugSettingsUpdate,
  type LogLevel,
  type Project,
  type SystemRole,
} from "@/api";
import { queryKeys } from "@/api/queryKeys";
import {
  useProjects,
  useCreateProject,
  useUpdateProject,
  useDeleteProject,
} from "@/hooks/useProjects";
import { useProjectContext } from "@/contexts/ProjectContext";
import { useAuth } from "@/contexts/AuthContext";
import { configureFrontendLogger } from "@/lib/logger";
import { SettingsLayout } from "@/components/settings/SettingsLayout";
import { SettingsCard } from "@/components/settings/SettingsCard";
import { AIModelsPage } from "@/pages/AIModelsPage";
import { AI_MODELS_SECTION, legacyAIModelsRedirect } from "@/lib/settingsPaths";
import { DebugLogSettingsCard } from "@/features/settings/DebugSettings";
import { SystemHealthCard } from "@/features/settings/MonitoringSettings";
import {
  GeneralRuntimeOverview,
  LibraryManagementCard,
  TechnicalPaths,
} from "@/features/settings/GeneralSettings";
import { ProjectReadinessCard } from "@/features/settings/MonitoringSettings";
import {
  ProjectMembersCard,
  UsersManagementCard,
} from "@/features/settings/UsersSettings";

// 兼容既有测试导入：组件本体已迁移到 features/settings/
export { GeneralRuntimeOverview, LibraryForm, TechnicalPaths } from "@/features/settings/GeneralSettings";
export { compactLibraryPath, prepareLibrarySubmitPath } from "@/features/settings/GeneralSettings";
export { DebugLogSettingsCard } from "@/features/settings/DebugSettings";
export { SystemHealthCard } from "@/features/settings/MonitoringSettings";

// ─── Path helpers ────────────────────────────────────────────────────────────
export function SettingsPage() {
  const location = useLocation();
  const { currentProjectId } = useProjectContext();
  const { data, isLoading, isError } = useQuery({
    queryKey: queryKeys.settings(),
    queryFn: api.settings.get,
    staleTime: 60_000,
  });

  const section = location.pathname.split("/")[2] ?? "";
  const activeSection = section === "" ? "general" : section;
  const knownSections = new Set(["general", AI_MODELS_SECTION, "users", "monitoring", "debug"]);

  if (section === "") {
    return <Navigate to="/settings/general" replace />;
  }

  // Old AI settings links (the project pages and /settings/ai-services) open
  // the matching part of the AI model overview.
  if (activeSection !== AI_MODELS_SECTION) {
    const redirect = legacyAIModelsRedirect(activeSection, currentProjectId, location.search);
    if (redirect) {
      return <Navigate to={redirect} replace />;
    }
  }

  if (!knownSections.has(activeSection)) {
    return <Navigate to="/settings/general" replace />;
  }

  const sectionDescriptions: Record<string, string> = {
    general: "图片库与后台任务的全局配置",
    [AI_MODELS_SECTION]: "当前项目实际使用的模型与参数（只读）",
    users: "管理系统用户、角色与项目成员",
    monitoring: "查看服务健康状态与项目就绪情况",
    debug: "调整日志级别并诊断运行问题",
  };

  // With a project selected the overview shows that project. An admin without
  // a project sees the system defaults directly on the same page.
  if (activeSection === AI_MODELS_SECTION) {
    if (currentProjectId != null) {
      const query = new URLSearchParams(location.search).toString();
      return (
        <Navigate
          to={`/projects/${currentProjectId}/settings/${AI_MODELS_SECTION}${query ? `?${query}` : ""}`}
          replace
        />
      );
    }
    return (
      <AIModelsPage
        projectId={null}
        title="系统设置"
        subtitle="系统默认的 AI 模型与路由（只读）"
        canViewSystemDefaults
      />
    );
  }

  return (
    <SettingsLayout
      title="系统设置"
      subtitle={sectionDescriptions[activeSection]}
      currentProjectId={currentProjectId}
    >
      {activeSection === "general" && (
        <div
          className="grid min-w-0 items-start gap-5 xl:grid-cols-[minmax(0,1.35fr)_minmax(320px,0.65fr)]"
        >
          <div className="min-w-0">
            <LibraryManagementCard />
          </div>

          <div className="min-w-0 space-y-5 xl:sticky xl:top-20">
            {isLoading && (
              <div
                className="space-y-3 rounded-xl border border-hairline bg-canvas p-5 shadow-sm"
                aria-label="正在加载运行参数"
              >
                <div className="h-20 animate-pulse rounded-lg bg-secondary-bg motion-reduce:animate-none" />
                <div className="h-20 animate-pulse rounded-lg bg-secondary-bg motion-reduce:animate-none" />
              </div>
            )}

            {isError && (
              <div
                className="flex items-start gap-3 rounded-xl border border-danger/20 bg-danger/5 p-4 text-danger"
                role="alert"
              >
                <AlertCircle className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
                <div>
                  <p className="text-body-sm font-semibold">运行参数加载失败</p>
                  <p className="mt-0.5 text-caption-sm">请检查 API 服务后刷新页面。</p>
                </div>
              </div>
            )}

            {data && (
              <GeneralRuntimeOverview
                maxRetries={data.ai_max_retries}
                concurrency={data.ai_worker_concurrency}
              />
            )}

            {data && (
              <TechnicalPaths
                hostPath={data.host_photo_library_path}
                containerPath={data.photo_library_path}
              />
            )}
          </div>
        </div>
      )}

      {activeSection === "monitoring" && (
        <>
          <SystemHealthCard />
          {currentProjectId != null && <ProjectReadinessCard projectId={currentProjectId} />}
          <SettingsCard title="日志入口">
            <div className="py-3 flex items-center justify-between gap-3">
              <p className="text-body-sm text-mute">需要查看详细日志级别和实时 debug 配置，请进入 Debug 页。</p>
              <Link
                to="/settings/debug"
                className="px-3 py-1.5 text-body-sm rounded-md border border-hairline text-ink hover:bg-secondary-bg transition-colors"
              >
                打开 Debug / 日志
              </Link>
            </div>
          </SettingsCard>
        </>
      )}

      {activeSection === "users" && (
        <>
          <UsersManagementCard />
          <ProjectMembersCard projectId={currentProjectId} />
        </>
      )}

      {activeSection === "debug" && <DebugLogSettingsCard />}
    </SettingsLayout>
  );
}
