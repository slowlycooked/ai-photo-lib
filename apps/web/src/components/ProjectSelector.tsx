import { useRef, useState } from "react";
import { ChevronDown, FolderOpen, Check, Bot, Lock } from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useProjectContext } from "@/contexts/ProjectContext";
import { AI_MODELS_SECTION } from "@/lib/settingsPaths";

export function ProjectSelector({ collapsed = false }: { collapsed?: boolean }) {
  const { projects, currentProject, setCurrentProjectId, isLoading } =
    useProjectContext();
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const location = useLocation();
  const navigate = useNavigate();

  const switchProject = (projectId: number) => {
    setCurrentProjectId(projectId);
    setOpen(false);

    const projectScopedPathMatch = location.pathname.match(
      /^\/projects\/\d+\/(people(?:\/review)?|settings(?:\/.*)?)$/,
    );

    if (projectScopedPathMatch) {
      navigate(`/projects/${projectId}/${projectScopedPathMatch[1]}`, {
        replace: true,
      });
    }
  };

  if (isLoading) {
    if (collapsed) {
      return (
        <div className="flex justify-center py-1.5">
          <FolderOpen className="w-4 h-4 text-mute" aria-label="加载项目…" />
        </div>
      );
    }
    return (
      <div className="flex items-center gap-1.5 px-2 py-1 text-mute text-body-sm">
        <FolderOpen className="w-3.5 h-3.5" />
        <span className="hidden sm:block">加载项目…</span>
      </div>
    );
  }

  if (!projects.length) {
    if (collapsed) {
      return (
        <div className="flex justify-center py-1.5">
          <Lock className="w-4 h-4 text-mute" aria-label="无可访问项目" />
        </div>
      );
    }
    return (
      <div className="flex items-center gap-1.5 px-2 py-1 text-mute text-body-sm" aria-label="无可访问项目">
        <Lock className="w-3.5 h-3.5" />
        <span className="hidden sm:block">无可访问项目</span>
      </div>
    );
  }

  if (!currentProject) {
    if (collapsed) {
      return (
        <div className="flex justify-center py-1.5">
          <FolderOpen className="w-4 h-4 text-mute" aria-label="选择项目…" />
        </div>
      );
    }
    return (
      <div className="flex items-center gap-1.5 px-2 py-1 text-mute text-body-sm">
        <FolderOpen className="w-3.5 h-3.5" />
        <span className="hidden sm:block">选择项目…</span>
      </div>
    );
  }

  const dropdown = (
    <div
      className={[
        collapsed
          ? "absolute left-full ml-2 top-0 z-50 min-w-[220px] max-w-[280px]"
          : "absolute left-0 top-full mt-1 z-50 min-w-[220px] max-w-[280px]",
        "bg-canvas border border-hairline rounded-lg shadow-lg py-1",
        "overflow-hidden",
      ].join(" ")}
      role="listbox"
    >
      <div className="px-3 py-1.5 text-caption-sm text-mute font-semibold uppercase tracking-wide">
        项目
      </div>
      {projects.map((project) => (
        <button
          key={project.id}
          role="option"
          aria-selected={project.id === currentProject.id}
          onClick={() => switchProject(project.id)}
          className={[
            "w-full flex items-center gap-2.5 px-3 py-2 text-left text-body-sm",
            "hover:bg-secondary-bg transition-colors",
            project.id === currentProject.id
              ? "text-ink font-semibold"
              : "text-ink",
          ].join(" ")}
        >
          <FolderOpen className="w-3.5 h-3.5 text-primary flex-shrink-0" />
          <div className="flex-1 min-w-0">
            <p className="truncate">{project.name}</p>
            {project.description && (
              <p className="text-caption-sm text-mute truncate">
                {project.description}
              </p>
            )}
          </div>
          {project.id === currentProject.id && (
            <Check className="w-3.5 h-3.5 text-primary flex-shrink-0" />
          )}
        </button>
      ))}
      <div className="border-t border-hairline mt-1 pt-1 px-1 pb-1">
        <Link
          to={`/projects/${currentProject.id}/settings/${AI_MODELS_SECTION}`}
          onClick={() => setOpen(false)}
          className="w-full flex items-center gap-2 px-2 py-2 rounded-md text-body-sm text-primary hover:bg-secondary-bg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
        >
          <Bot className="w-3.5 h-3.5" />
          AI 模型
        </Link>
      </div>
    </div>
  );

  if (collapsed) {
    const triggerTitle = `切换项目（当前：${currentProject.name}）`;
    return (
      <div className="relative flex justify-center">
        <button
          ref={triggerRef}
          onClick={() => setOpen((v) => !v)}
          className="w-9 h-9 flex items-center justify-center rounded-md border border-hairline bg-surface-card hover:bg-secondary-bg text-ink transition-colors"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-label={triggerTitle}
          title={triggerTitle}
        >
          <FolderOpen className="w-4 h-4 text-primary" />
        </button>
        {open && (
          <>
            <div className="fixed inset-0 z-40" onClick={() => setOpen(false)} />
            {dropdown}
          </>
        )}
      </div>
    );
  }

  return (
    <div className="relative">
      <button
        ref={triggerRef}
        onClick={() => setOpen((v) => !v)}
        className={[
          "flex items-center gap-1.5 px-2.5 py-1.5 rounded-md text-body-sm transition-colors",
          "border border-hairline bg-surface-card hover:bg-secondary-bg",
          "text-ink",
        ].join(" ")}
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        <FolderOpen className="w-3.5 h-3.5 text-primary flex-shrink-0" />
        <span className="hidden sm:block max-w-[120px] truncate font-medium">
          {currentProject.name}
        </span>
        <ChevronDown
          className={`w-3.5 h-3.5 text-mute transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>

      {open && (
        <>
          {/* Backdrop */}
          <div
            className="fixed inset-0 z-40"
            onClick={() => setOpen(false)}
          />
          {dropdown}
        </>
      )}
    </div>
  );
}
