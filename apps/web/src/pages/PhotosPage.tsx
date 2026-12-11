import { useCallback, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FolderIcon, ImageOff, Loader2, PanelLeftClose, PanelLeftOpen, X } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { TimelineGrid } from "@/components/TimelineGrid";
import { FolderBreadcrumb } from "@/components/FolderBreadcrumb";
import { FolderTreeSidebar } from "@/components/FolderTreeSidebar";
import { TimelineRail } from "@/components/TimelineRail";
import { useProjectContext } from "@/contexts/ProjectContext";
import type { FolderScope } from "@/api";
import { api } from "@/api";
import { queryKeys } from "@/api/queryKeys";
import { useFolderBreadcrumb } from "@/hooks/useFolders";
import {
  loadGalleryPreferences,
  saveGalleryPreferences,
  type GalleryMode,
  type GalleryPreferences,
  type GalleryRowHeight,
} from "@/features/photos/galleryPreferences";

export function PhotosPage() {
  const { currentProjectId } = useProjectContext();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedFolderId = searchParams.get("folder_id") ? Number(searchParams.get("folder_id")) : null;
  const folderScope = (searchParams.get("folder_scope") ?? "subtree") as FolderScope;
  const requestedPhotoId = Number(searchParams.get("photo_id"));
  const targetPhotoId = Number.isInteger(requestedPhotoId) && requestedPhotoId > 0
    ? requestedPhotoId
    : null;

  const locationQuery = useQuery({
    queryKey: queryKeys.projectPhotoLocation(currentProjectId, targetPhotoId),
    queryFn: ({ signal }) => api.projectPhotos.locate(currentProjectId!, targetPhotoId!, 50, signal),
    enabled: currentProjectId != null && targetPhotoId != null,
  });
  const location = locationQuery.data;
  const effectiveFolderId = targetPhotoId != null && location
    ? location.folder_id
    : selectedFolderId;
  const effectiveFolderScope: FolderScope = targetPhotoId != null && location
    ? "direct"
    : folderScope;
  const breadcrumbQuery = useFolderBreadcrumb(currentProjectId, effectiveFolderId);

  const [directoryCollapsed, setDirectoryCollapsed] = useState(false);
  const [directoryDrawerOpen, setDirectoryDrawerOpen] = useState(false);
  const [preferences, setPreferences] = useState<GalleryPreferences>(() =>
    loadGalleryPreferences(currentProjectId),
  );

  // 项目切换时恢复该项目自己的浏览偏好
  useEffect(() => {
    setPreferences(loadGalleryPreferences(currentProjectId));
  }, [currentProjectId]);

  const updatePreferences = useCallback(
    (patch: Partial<GalleryPreferences>) => {
      setPreferences((previous) => {
        const next = { ...previous, ...patch };
        saveGalleryPreferences(currentProjectId, next);
        return next;
      });
    },
    [currentProjectId],
  );

  const handleModeChange = useCallback((mode: GalleryMode) => updatePreferences({ mode }), [updatePreferences]);
  const handleRowHeightChange = useCallback(
    (rowHeight: GalleryRowHeight) => updatePreferences({ rowHeight }),
    [updatePreferences],
  );
  const handleImmersiveChange = useCallback(
    (immersive: boolean) => updatePreferences({ immersive }),
    [updatePreferences],
  );
  const [visibleMonthKey, setVisibleMonthKey] = useState<string | null>(null);
  const [monthFilter, setMonthFilter] = useState<{ key: string; from: string; to: string } | null>(null);

  const handleMonthFilterChange = useCallback(
    (key: string | null, from: string | null, to: string | null) => {
      setMonthFilter(key && from && to ? { key, from, to } : null);
    },
    [],
  );

  const handleSelectFolder = (folderId: number, scope: FolderScope) => {
    setSearchParams({
      folder_id: folderId.toString(),
      folder_scope: scope,
    });
  };

  const handleClearFolder = () => {
    setSearchParams({});
  };

  const handleClearTarget = () => {
    const next = new URLSearchParams();
    if (location?.folder_id != null) {
      next.set("folder_id", String(location.folder_id));
      next.set("folder_scope", "direct");
    }
    setSearchParams(next);
  };

  const handleDrawerSelectFolder = (folderId: number, scope: FolderScope) => {
    handleSelectFolder(folderId, scope);
    setDirectoryDrawerOpen(false);
  };

  const directoryPanel = (collapsed: boolean, onToggleCollapsed?: (value: boolean) => void) => (
    <FolderTreeSidebar
      projectId={currentProjectId}
      selectedFolderId={effectiveFolderId}
      folderScope={effectiveFolderScope}
      onSelectFolder={handleSelectFolder}
      onClearFolder={handleClearFolder}
      isCollapsed={collapsed}
      onToggleCollapsed={onToggleCollapsed}
    />
  );

  return (
    <div className="flex h-full min-h-0 w-full">
      {/* 目录面板：>=1600px 常驻，可折叠 */}
      <aside
        className={[
          "hidden flex-shrink-0 flex-col border-r border-hairline pt-3 2xl:flex",
          preferences.immersive ? "invisible w-0 overflow-hidden" : directoryCollapsed ? "w-12 items-center px-1" : "w-[216px] px-2",
        ].join(" ")}
        aria-label="目录"
      >
        {!preferences.immersive && (
          <>
            <button
              type="button"
              onClick={() => setDirectoryCollapsed(!directoryCollapsed)}
              className="mb-2 flex h-8 w-8 items-center justify-center self-end rounded-md text-mute hover:text-ink hover:bg-secondary-bg"
              aria-label={directoryCollapsed ? "展开目录" : "折叠目录"}
              title={directoryCollapsed ? "展开目录" : "折叠目录"}
            >
              {directoryCollapsed ? <PanelLeftOpen className="h-4 w-4" strokeWidth={1.5} /> : <PanelLeftClose className="h-4 w-4" strokeWidth={1.5} />}
            </button>
            <div className="min-h-0 flex-1 overflow-y-auto">
              {directoryPanel(directoryCollapsed, setDirectoryCollapsed)}
            </div>
          </>
        )}
      </aside>

      {/* 中央照片工作区 */}
      <section className="flex min-w-0 flex-1 flex-col">
        {!preferences.immersive && (
          <div className="flex items-center gap-2 px-4 pt-3 2xl:hidden">
            <button
              type="button"
              onClick={() => setDirectoryDrawerOpen(true)}
              className="inline-flex h-9 items-center gap-2 rounded-md border border-hairline bg-canvas px-3 text-btn-sm font-medium text-ink hover:bg-surface-card"
              aria-haspopup="dialog"
              aria-expanded={directoryDrawerOpen}
            >
              <FolderIcon className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
              目录
            </button>
            {effectiveFolderId != null && (
              <button
                type="button"
                onClick={handleClearFolder}
                className="text-caption-sm text-mute hover:text-ink"
              >
                清除目录筛选
              </button>
            )}
          </div>
        )}

        {effectiveFolderId != null && breadcrumbQuery.data?.items?.length ? (
          !preferences.immersive && (
            <div className="px-4 pt-3">
              <FolderBreadcrumb
                items={breadcrumbQuery.data.items}
                onSelectFolder={(folderId) => handleSelectFolder(folderId, "subtree")}
              />
            </div>
          )
        ) : null}

        <TimelineGrid
          projectId={currentProjectId}
          folderId={effectiveFolderId}
          folderScope={effectiveFolderScope}
          initialPage={location?.page}
          targetPhotoId={targetPhotoId}
          targetAvailable={location?.is_browsable}
          targetFolderPath={location?.folder_path}
          onClearTarget={handleClearTarget}
          mode={preferences.mode}
          rowHeight={preferences.rowHeight}
          immersive={preferences.immersive}
          monthKey={monthFilter?.key ?? null}
          monthFrom={monthFilter?.from ?? null}
          monthTo={monthFilter?.to ?? null}
          onMonthFilterChange={handleMonthFilterChange}
          onModeChange={handleModeChange}
          onRowHeightChange={handleRowHeightChange}
          onImmersiveChange={handleImmersiveChange}
          onVisibleMonthChange={setVisibleMonthKey}
        />
      </section>

      {/* 时间轴：>=1600px 常驻 */}
      {!preferences.immersive && (
        <div className="hidden flex-shrink-0 border-l border-hairline 2xl:block">
          <TimelineRail
            projectId={currentProjectId}
            folderId={effectiveFolderId}
            folderScope={effectiveFolderScope}
            activeKey={visibleMonthKey}
            onSelect={(key, from, to) => setMonthFilter({ key, from, to })}
          />
        </div>
      )}

      {/* 目录抽屉：<1600px 按需 */}
      {directoryDrawerOpen && (
        <>
          <div
            className="fixed inset-0 z-40 bg-black/20 2xl:hidden"
            onClick={() => setDirectoryDrawerOpen(false)}
            aria-hidden="true"
          />
          <aside
            className="fixed inset-y-0 left-0 z-50 w-[min(80vw,300px)] overflow-y-auto bg-surface-soft p-3 shadow-lg 2xl:hidden"
            role="dialog"
            aria-modal="true"
            aria-label="目录"
          >
            <div className="mb-2 flex items-center justify-between">
              <span className="text-body-sm font-semibold text-ink">目录</span>
              <button
                type="button"
                onClick={() => setDirectoryDrawerOpen(false)}
                className="flex h-8 w-8 items-center justify-center rounded-md text-mute hover:text-ink hover:bg-secondary-bg"
                aria-label="关闭目录"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {directoryPanel(false, undefined)}
          </aside>
        </>
      )}

      {/* 深链定位加载态 */}
      {targetPhotoId != null && locationQuery.isLoading && (
        <div className="pointer-events-none fixed inset-x-0 top-16 z-30 flex justify-center">
          <span className="flex items-center gap-2 rounded-md border border-hairline bg-canvas px-3 py-1.5 text-body-sm text-mute shadow-sm">
            <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" />
            正在定位照片在图库中的位置…
          </span>
        </div>
      )}
      {targetPhotoId != null && locationQuery.isError && (
        <div className="pointer-events-none fixed inset-x-0 top-16 z-30 flex justify-center">
          <span className="flex items-center gap-2 rounded-md border border-hairline bg-canvas px-3 py-1.5 text-body-sm text-mute shadow-sm">
            <ImageOff className="h-4 w-4" />
            无法定位这张照片，它可能已从图库中移除
          </span>
        </div>
      )}
    </div>
  );
}
