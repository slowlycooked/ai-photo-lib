import { useEffect } from "react";
import { Navigate, useLocation, useParams } from "react-router-dom";
import { PageShell } from "@/app/PageShell";
import { useProjectContext } from "@/contexts/ProjectContext";
import { useAuth } from "@/contexts/AuthContext";
import { AIModelsPage } from "@/pages/AIModelsPage";
import { AI_MODELS_SECTION, legacyAIModelsRedirect } from "@/lib/settingsPaths";

/**
 * Project settings. The AI model overview is the only page: old links to the
 * Vision / Embedding / Planner / search-tuning pages open the matching
 * capability of the same project.
 */
export function ProjectAISettingsPage() {
  const { projectId } = useParams();
  const location = useLocation();
  const auth = useAuth();
  const { currentProjectId, currentProject, setCurrentProjectId } = useProjectContext();

  const routeProjectId = projectId ? Number(projectId) : NaN;
  const normalizedRouteProjectId = Number.isFinite(routeProjectId)
    ? routeProjectId
    : null;
  const normalizedCurrentProjectId =
    currentProjectId !== null && Number.isFinite(currentProjectId)
      ? currentProjectId
      : null;

  // Keep project context aligned with route id when route is explicit.
  useEffect(() => {
    if (normalizedRouteProjectId === null) return;
    if (normalizedCurrentProjectId === normalizedRouteProjectId) return;
    setCurrentProjectId(normalizedRouteProjectId);
  }, [normalizedCurrentProjectId, normalizedRouteProjectId, setCurrentProjectId]);

  const selectedProjectId =
    normalizedRouteProjectId ?? normalizedCurrentProjectId;

  const section = location.pathname.split("/")[4] ?? "";

  if (selectedProjectId == null) {
    return (
      <PageShell className="max-w-5xl mx-auto px-4 sm:px-6 py-6">
        <div className="bg-canvas border border-hairline rounded-md px-5 py-4 text-body-sm text-mute">
          请先选择一个项目，再进入 AI 模型页。
        </div>
      </PageShell>
    );
  }

  const redirect = legacyAIModelsRedirect(section, selectedProjectId, location.search);
  if (redirect) {
    return <Navigate to={redirect} replace />;
  }

  const search = new URLSearchParams(location.search);
  const systemSection = search.get("section") === "system";
  const focusCapability = search.get("capability");

  return (
    <AIModelsPage
      // A different project starts with empty rows, not the previous project's.
      key={selectedProjectId}
      projectId={selectedProjectId}
      title="项目设置"
      subtitle={`项目：${currentProject?.id === selectedProjectId ? currentProject.name : `#${selectedProjectId}`}`}
      canViewSystemDefaults={auth.session?.role === "admin"}
      systemSection={systemSection}
      focusCapability={focusCapability}
      showProjectSettingsLink={false}
    />
  );
}
